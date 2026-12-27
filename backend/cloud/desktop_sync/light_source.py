"""Allowlisted projection of a confirmed, read-only preview snapshot."""

from contextlib import closing
from datetime import datetime
import json
import re
import sqlite3
from urllib.parse import urlsplit
from uuid import UUID, uuid5
from .import_local import SAVED_ROWS, eligible
from .core import encode
from . import detail


def clean(value, limit, single=False):
    if not isinstance(value, str) or not value.strip() or not eligible(value):
        return None
    if re.search(
        r"(?i)~/|data:\S+,|/(Users|home|private|tmp|var|mnt|opt|volumes|etc|root|library|applications)/",
        value,
    ):
        return None
    return (" ".join(value.split()) if single else value.strip())[:limit]


def public(value):
    try:
        u = urlsplit(value or "")
        if u.scheme != "https" or not re.fullmatch(r"(?:[A-Za-z0-9-]+\.)+[a-zA-Z]{2,63}", u.netloc):
            return None
        if u.netloc.lower().split(".")[-1] in {
            "local",
            "localhost",
            "internal",
            "lan",
            "home",
            "test",
            "invalid",
            "onion",
        }:
            return None
        if (
            re.search(
                r"(?i)/(?:auth|session|oauth|tokens?|private|credentials|users|home|tmp|var|etc|library|mnt|opt|volumes)(?:/|$)|sk-[\w-]{8,}",
                u.path,
            )
            or ".." in u.path
            or not re.fullmatch(r"(?:[/\w.@~-]|%[0-9a-fA-F]{2})*", u.path)
            or re.search(
                r"(?i)\.(mp[34]|wav|mov|m4a|webm|m3u8)$|/(token|auth|session|private|users|tmp)/", u.path
            )
        ):
            return None
        url = "https://" + u.netloc + u.path
        return url if len(url) <= 2048 else None
    except ValueError:
        return None


def timestamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError):
            return None
    if isinstance(value, (float, int)) and 0 <= value <= 253402300799:
        return int(value)


def anchor(raw):
    a = json.loads(raw or "{}")
    out = dict(layer=clean(a.get("layer"), 64, True))
    if isinstance(a.get("start"), (int, float)) and a["start"] >= 0:
        out["startMs"] = round(a["start"] * 1000)
        if isinstance(a.get("end"), (int, float)) and a["end"] >= a["start"]:
            out["endMs"] = round(a["end"] * 1000)
    offset = a.get("offset")
    if type(offset) is int and offset >= 0:
        out["offset"] = offset
    return out


class Incomplete(ValueError):
    """Do not publish any part of an incomplete manuscript revision."""


def checked(value,limit,label):
    if not value:return None
    if not isinstance(value,str):raise Incomplete(label+"格式异常")
    if not value.strip():return None
    if len(value.strip())>limit:raise Incomplete(f"{label}超过 {limit} 字")
    text=clean(value,limit)
    if text is None:raise Incomplete(label+"未通过隐私检查")
    return text


def media(row):
    out = {}
    for name in ("transcript", "polished"):
        label="原稿" if name=="transcript" else "整理稿"
        try:chunks=json.loads(row[name] or "[]")
        except (TypeError,ValueError):raise Incomplete(label+"格式异常")
        if not isinstance(chunks,list):raise Incomplete(label+"格式异常")
        texts = []
        cues = []
        for part in chunks:
            if not isinstance(part, dict):
                raise Incomplete(label+"段落格式异常")
            text = checked(part.get("text"),4096,label+"单段")
            if not text:
                continue
            texts.append(text)
            start, end = part.get("start"), part.get("end")
            if (
                name == "transcript"
                and isinstance(start, (float, int))
                and isinstance(end, (float, int))
                and 0 <= start <= end
                and (not cues or cues[-1]["startMs"] <= round(start * 1000))
            ):
                cues.append(dict(startMs=round(start * 1000), endMs=round(end * 1000), text=text))
        if texts:
            out[name] = "\n".join(texts)
            if len(out[name])>500000:raise Incomplete(label+"超过 500000 字")
        if cues:
            if len(cues)>10000:raise Incomplete("时间轴超过 10000 段")
            out["cues"] = cues
    return out


def compact(data):
    out = {k: v for k, v in data.items() if v is not None}
    if len(encode(out).encode()) > 2**21 - 4096:
        raise Incomplete("原稿、整理稿及时间轴合计超出单次同步大小限制")
    return out


def collect(client, path, *, native=False, problems=None, selection=None, rich=False):
    if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError("invalid snapshot")
    docs, aliases, replies = {}, {}, {}
    if selection is not None and not any(selection.values()):
        return docs, aliases, replies

    def uid(key):
        return str(uuid5(UUID(client.lib), "stage5-import:" + client.account + ":" + key))

    redirects=dict(client.db.execute("SELECT original,target FROM history_redirect")) if client.db.execute("SELECT 1 FROM sqlite_master WHERE name='history_redirect'").fetchone() else {}

    def find(key):
        if native:
            obj=client.rows.get(key)
            if not obj or not obj.get("native_detail"):return None
        else:
            obj = client.rows.get(client.ids.get(redirects.get(uid(key),uid(key))))
        return obj if obj and obj["local"] and not obj["error"] and not obj["remote"] else None

    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        def selected(kind, column):
            if selection is None:
                return "", ()
            keys = sorted(selection[kind])
            return " AND " + column + " IN (" + ",".join("?" for _ in keys) + ")", keys

        creator_filter, creator_keys = selected("creator", "id")
        work_filter, work_keys = selected("work", "c.id")
        idea_filter, idea_keys = selected("idea", "id")
        reply_filter, reply_keys = selected("reply", "c.id")
        for row in db.execute("SELECT id,platform,name,url FROM creators WHERE 1=1" + creator_filter + " ORDER BY id", creator_keys):
            creator = compact(
                dict(
                    platform=clean(row["platform"], 64, True),
                    name=clean(row["name"], 160, True),
                    url=public(row["url"]),
                )
            )
            if "name" in creator and "platform" in creator:
                docs["creator:" + uid("creator:" + row["id"])] = creator
        for r in db.execute(f"""WITH scope AS ({SAVED_ROWS})
            SELECT c.id,c.cloud_member,c.kind,c.article,c.favorite,c.title,c.url,c.author,c.platform,c.published,c.discovered,c.creator_id,
             c.subscription_verified,s.saved,s.recent,
             (SELECT body FROM briefs WHERE content_id=c.id) AS brief,
             c.body,c.description,c.video_width,c.video_height,
             (SELECT body FROM analyses WHERE content_id=c.id AND agent_id IS NULL AND kind='full'
               AND json_valid(body) ORDER BY created DESC LIMIT 1) AS analysis,
             (SELECT segments FROM transcripts WHERE content_id=c.id AND kind='full') AS transcript,
             (SELECT segments FROM polished WHERE content_id=c.id) AS polished
            FROM contents c JOIN scope s ON c.id=s.id WHERE (s.saved OR s.linked OR c.creator_id IS NOT NULL) {work_filter} ORDER BY c.id""", work_keys):
            from lgk.capture_topics import fields
            caption = fields(r)
            cid = r["id"]
            analysis = json.loads(r["analysis"] or "{}")
            summary = analysis.get("summary") if isinstance(analysis.get("summary"), str) else r["brief"]
            if summary and summary in (r["description"], r["body"]):
                summary = caption["description"] if summary == r["description"] else caption["body"]
            # Analysis questions belong to detail.overview. Existing metadata
            # is merged by history.delta; never infer personal tags here.
            dates = dict(contentKind="article" if r["article"] else r["kind"],createdAt=timestamp(r["discovered"]), publishedAt=timestamp(r["published"]))
            creator = uid("creator:" + str(r["creator_id"]))
            if (
                r["subscription_verified"]
                and ("creator:" + creator in docs or client.db.execute(
                    "SELECT 1 FROM light_docs WHERE k=? AND body IS NOT NULL AND body!='null'",
                    ("creator:"+creator,)).fetchone())
                and not db.execute(
                    "SELECT 1 FROM hidden_subscription_posts WHERE content_id=?", (cid,)
                ).fetchone()
            ):
                docs["feed:" + uid("feed:" + cid)] = compact(
                    dict(
                        **dates,
                        creatorId=creator,favorite=bool(r["favorite"]),
                        title=clean(caption["title"], 256, True) or "未命名订阅",
                        url=public(r["url"]),
                        summary=clean(caption["description"] if r["description"] else caption["body"], 512)
                        if not r["article"] and r["brief"] and r["brief"] in (r["description"], r["body"]) else None,
                    )
                )
            obj = find("post:" + cid)
            if obj:
                try:
                    if r["saved"] and not obj["local"].get("sourceOnly"):
                        dates.update(
                            savedAt=timestamp(r["recent"]),
                            platform=clean(r["platform"], 64, True),
                            author=clean(r["author"], 160, True),
                            url=public(r["url"]),
                            summary=checked(summary,16384,"摘要"),
                            **media(r),
                        )
                        if rich:
                            from lgk.work_ai import source, version_of
                            kind, blocks = source(dict(r), {"segments": json.loads(r["transcript"])} if r["transcript"] else None)
                            dynamic = db.execute(
                                "SELECT body FROM work_ai_documents WHERE content_id=? AND version=? AND kind='edited'",
                                (cid, version_of(kind, blocks)),
                            ).fetchone()
                            rich_body = detail.structured(r, dynamic[0] if dynamic else None, checked=checked)
                            if rich_body:
                                dates["detail"] = rich_body
                            if size := detail.dimensions(r["video_width"], r["video_height"]):
                                dates["videoSize"] = size
                        aliases["saved:" + cid] = "saved:" + obj["key"][5:]
                    docs["meta:" + obj["id"]] = compact(dates)
                except (Incomplete, KeyError, TypeError, ValueError) as exc:
                    if problems is None:raise
                    problems.append(dict(id=obj["id"],title=clean(r["title"],256,True) or "未命名作品",reason=str(exc)))
        if native:
            return docs,{},{}
        for r in db.execute("SELECT id,created,anchor FROM ideas WHERE deleted IS NULL" + idea_filter + " ORDER BY id", idea_keys):
            for prefix in ("card:", "comment:", "link:"):
                obj = find(prefix + r["id"])
                if not obj:
                    continue
                docs["meta:" + obj["id"]] = compact(
                    dict(createdAt=timestamp(r["created"]), **anchor(r["anchor"]))
                )
                if prefix == "card:":
                    aliases["ideas:" + r["id"]] = "ideas:" + obj["key"][5:]
        for r in db.execute("""SELECT c.id,c.idea_id,c.created,c.text,i.kind FROM idea_comments c
                JOIN ideas i ON i.id=c.idea_id WHERE i.deleted IS NULL""" + reply_filter + " ORDER BY c.id", reply_keys):
            rid = uid("reply:" + r["id"])
            meta = dict(createdAt=timestamp(r["created"]))
            if r["kind"] == "highlight":
                mark = find("comment:" + r["idea_id"])
                if not mark or not mark["local"]["text"].startswith("SKH1:"):
                    continue
                meta["highlightId"] = mark["id"]
                if rid not in client.ids and clean(r["text"], 30000):
                    replies[rid] = dict(
                        parent=mark["parent"], text=clean(r["text"], 30000), created=r["created"]
                    )
            if rid in replies or find("reply:" + r["id"]):
                docs["meta:" + rid] = compact(meta)
    return docs, aliases, replies
