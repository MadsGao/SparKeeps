"""Explicit stage-five merge. Read only the preview snapshot, never a supplied path."""

from contextlib import closing
import hashlib
import json
import re
import secrets
import sqlite3
from uuid import UUID, uuid5

import httpx
from fastapi import HTTPException

from .core import Rejected, encode, mapping, safe


# Same membership and earliest save as desktop library.list_contents(view="saved").
# Keep the aggregate selector separate so collection audits never select text.
SAVED_ROWS = """
    SELECT id, ((favorite=1 AND creator_id IS NULL AND NOT EXISTS(
        SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor')) OR EXISTS(
        SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share')) AS saved,
        EXISTS(SELECT 1 FROM ideas WHERE content_id=contents.id AND deleted IS NULL) AS linked,
        coalesce((SELECT min(stamp) FROM (
            SELECT created AS stamp FROM sources WHERE content_id=contents.id AND kind='share'
            UNION ALL SELECT favorited_at WHERE favorite=1)),discovered) AS recent
    FROM contents
"""


class FullSnapshot(tuple):
    """Only produced after exhausting all three queries in a single read transaction."""


def source_rows(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise HTTPException(409, "没有可用的本机快照")
    uri = path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        # No settings, media, filesystem paths, account tables or raw transcripts.
        sources = [
            dict(r)
            for r in db.execute(f"""
          WITH scope AS ({SAVED_ROWS})
          SELECT c.id,c.title,c.platform,c.article IS NOT NULL AS article,c.creator_id,c.favorite,c.read_at,c.ignored,
                 EXISTS(SELECT 1 FROM sources WHERE content_id=c.id AND kind='share') AS shared,
                 EXISTS(SELECT 1 FROM sources WHERE content_id=c.id AND kind='monitor') AS monitored,s.saved,s.recent,
                 CASE WHEN s.saved THEN coalesce(nullif(c.body,''),c.description,'') ELSE '' END AS text
          FROM contents c JOIN scope s ON c.id=s.id
          WHERE s.saved OR s.linked ORDER BY c.id""")
        ]
        ideas = [
            dict(r)
            for r in db.execute("""
          SELECT id,content_id,kind,text,quote,tags,created,anchor,
                 (analysis_id IS NOT NULL OR work_turn_id IS NOT NULL) AS adopted
          FROM ideas WHERE deleted IS NULL ORDER BY created DESC,id""")
        ]
        replies = [
            dict(r)
            for r in db.execute("""
          SELECT id,idea_id,text,created FROM idea_comments ORDER BY id""")
        ]
        return FullSnapshot((sources,ideas,replies))


def eligible(body):
    return safe(body) and not re.search(
        r"(?i)-----BEGIN .*PRIVATE KEY|(?:access[_-]?token|passwd|sessionid|auth|密码|密钥)\s*[:=：]|\\u0000",
        encode(body),
    )


def plan(profile, client, source, me):
    sources, ideas, replies = source
    counts = dict(items=0, cards=0, highlights=0, comments=0, links=0, already=0, excluded=0, sources=0)
    entries = {}
    known = {}
    namespace = UUID(profile.library)

    def identity(key):
        return str(uuid5(namespace, "stage5-import:" + profile.account + ":" + key))

    def add(key, category, body, recent, parent=None, target=None, **metadata):
        uid = identity(key)
        old = client.ids.get(uid)
        if old:
            row = client.rows[old]
            counts["already"] += 1
            if row["local"] is not None and not row["error"] and not row["remote"]:
                known[key] = old
            return
        if (
            not eligible(body)
            or any(ref and ref not in known for ref in (parent, target))
            or not eligible(metadata)
        ):
            counts["excluded"] += 1
            return
        counts[category] += 1
        local_key = key.split(":", 1)[0] + ":" + uid
        known[key] = local_key
        entries[local_key] = dict(
            id=uid, local=body, recent=recent, parent=known.get(parent), target=known.get(target), **metadata
        )

    quotes = {}
    for idea in ideas:
        quote = idea["quote"]
        if quote and eligible(quote) and eligible(idea["text"]):
            quotes.setdefault(idea["content_id"], {})[quote] = True
    for item in sources:
        key = "post:" + item["id"]
        from lgk.capture_topics import fields
        item = fields(dict(item, description=item["text"]))
        text = item["description"] or ""
        # Never send sensitive body text just to preserve the saved row.
        if not eligible(text):
            text = ""
        # Uncollected source material is limited to title and selected excerpts.
        snippets = [q for q in quotes.get(item["id"], {}) if q not in text]
        text = "\n".join(filter(None, [text, *snippets]))
        title = (item["title"] or "").strip()
        if not title or not eligible(title):
            title = "未命名收藏" if item["saved"] else "关联来源"
        body = dict(title=title, text=text)
        if item["saved"]:
            body.update(favorite=bool(item["favorite"]),readAt=item["read_at"],ignored=bool(item["ignored"]),
                        origins=(["share"] if item["shared"] else []) + (["monitor"] if item["monitored"] else []))
            if item.get("creator_id"):
                body["feedId"]=identity("feed:"+item["id"])
        if not item["saved"]:
            body["sourceOnly"] = True
            body["title"] = " ".join(title.split())[:160] if "data:" not in title.lower() else "关联来源"
            if "data:" in text.lower():
                text = ""
            # Only the annotation carries an oversized excerpt; do not truncate
            # or copy the whole work into the source record.
            text = body["text"] = text[:4096]
        if text:
            body["segments"] = [dict(id=str(uuid5(UUID(identity(key)), "0")), text=text)]
        add(key, "items", body, item["recent"])
        if not item["saved"] and known.get(key) in entries:
            counts["sources"] += 1

    for idea in ideas:
        name, cid, quote = idea["id"], idea["content_id"], idea["quote"]
        parent = "post:" + cid if cid else None
        recent = idea["created"]
        if idea["kind"] == "highlight":
            if not quote or not eligible(quote) or parent not in known:
                counts["excluded"] += 1
                continue
            local = known[parent]
            text = (entries.get(local) or client.rows[local])["local"]["text"]
            anchor = mapping.anchor(idea["anchor"])
            if not eligible(anchor):
                anchor = {}
            match = mapping.relocate(quote, {"description": text})
            if match:
                anchor["offset"] = match["offset"]
            anchor.setdefault("layer", "author")
            payload = "SKH1:" + json.dumps(
                dict(quote=quote, anchor=anchor), ensure_ascii=False, separators=(",", ":")
            )
            add("comment:" + name, "highlights", dict(text=payload), recent, parent)
        elif parent and not (quote or idea["adopted"]):
            add("comment:" + name, "comments", dict(text=idea["text"]), recent, parent)
        else:
            card = "card:" + name
            if parent and (parent not in known or not eligible(quote)):
                counts["excluded"] += 2
                continue
            add(
                card,
                "cards",
                dict(text=idea["text"], tags=json.loads(idea["tags"])),
                recent,
                import_source=known.get(parent),
            )
            if parent:
                source_row = entries.get(known[parent])
                if source_row and known.get(card) in entries:
                    source_row["recent"] = max(source_row["recent"], recent)
                add("link:" + name, "links", {}, recent, parent, card, quote=quote, import_link=True)
    for reply in replies:
        add(
            "reply:" + reply["id"],
            "comments",
            dict(text=reply["text"]),
            reply["created"],
            "card:" + reply["idea_id"],
        )
    limit = me["limit"]
    summary = dict(
        **counts,
        billable=counts["items"] - counts["sources"] + counts["cards"],
        sourceOnlySupported=me.get("sourceOnlySupported") is True,
        accountId=profile.account,
        used=me["used"],
        limit=limit,
        available=None if limit is None else max(0, int(limit) - int(me["used"])),
    )
    digest = hashlib.sha256(
        encode([profile.account, profile.library, me["epoch"], source]).encode()
    ).hexdigest()
    return summary, digest, entries


def stage(client, entries):
    with client.db:
        client.db.execute("BEGIN IMMEDIATE")
        for key, values in entries.items():
            kind = key.split(":", 1)[0]
            if kind == "reply":
                key, kind = "comment:" + values["id"], "comment"
            if kind == "post":
                kind = "item"
            row = client.new(key, kind, values["id"])
            row.update(values)
            if kind == "link" and row.get("quote"):
                parent = client.rows[row["parent"]]
                # Keep the excerpt visible in the local profile while over quota.
                client.db.execute(
                    "UPDATE ideas SET content_id=?,quote=? WHERE id=?",
                    (parent["key"][5:], row["quote"], row["target"][5:]),
                )
            else:
                client.project(row)
            client.put(row)


def install_import(host, data, execute):
    def inspect(profile, confirm=None):
        try:
            me = profile.api.me()
            if me["accountId"] != profile.account or profile.library not in me["libraryIds"]:
                raise HTTPException(409, "账号已变化")
            source = source_rows(data / "library.sqlite3")
            with closing(profile.open()) as conn:
                conn.execute("BEGIN")
                client = host.Desktop.attach(conn, profile.account, profile.library)
                summary, digest, entries = plan(profile, client, source, me)
                conn.rollback()
                if confirm is None:
                    token = secrets.token_urlsafe(24)
                    profile.import_preview = (token, digest, frozenset(entries))
                    return dict(summary, snapshot=token)
                approved = getattr(profile, "import_preview", None)
                if not approved or approved[:2] != (confirm, digest):
                    raise HTTPException(409, "请重新核对本机快照")
                if summary["sources"] and not summary["sourceOnlySupported"]:
                    raise HTTPException(409, "服务暂不支持免计关联来源，请稍后重试")
                client.pull(profile.api, me["epoch"])
                _, verified, entries = plan(profile, client, source_rows(data / "library.sqlite3"), me)
                if verified != digest or not approved[2].issuperset(entries):
                    raise HTTPException(409, "本机快照已变化")
                stage(client, entries)
                profile.import_preview = None
                return len(entries)
        except httpx.HTTPStatusError as exc:
            host.invalidate(exc)
        except (httpx.HTTPError, Rejected):
            profile.offline = True
            raise HTTPException(503, "暂时无法核对云端，请稍后再试") from None
        except (sqlite3.Error, ValueError, TypeError, KeyError):
            raise HTTPException(409, "资料或快照发生变化，请重新核对") from None

    @host.router.get("/import/preview")
    def preview():
        with host.lock:
            return inspect(host.require_profile())

    @host.router.post("/import")
    def merge(body: dict, runId: UUID | None = None):
        with host.lock:
            profile = host.require_profile()
            if (
                body.get("confirm") is not True
                or body.get("accountId") != profile.account
                or not isinstance(body.get("snapshot"), str)
            ):
                raise HTTPException(409, "请确认当前账号及导入范围")
            return execute(runId, lambda: inspect(profile, body["snapshot"]))
