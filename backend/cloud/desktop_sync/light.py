"""Independent extension cursor and durable outbox, always after primary records."""

from contextlib import closing
from datetime import date
from uuid import UUID, uuid4, uuid5
import json
import hashlib
import secrets
import sqlite3
import httpx
from fastapi import HTTPException
from . import detail
from .core import Rejected, encode, billable
from .light_source import Incomplete, collect, anchor, compact, clean, public, timestamp, media, checked


def setup(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS light_docs(
          k TEXT PRIMARY KEY, rev TEXT NOT NULL, body TEXT, pending TEXT, flight TEXT, conflict INTEGER DEFAULT 0)""")
        db.execute("CREATE TABLE IF NOT EXISTS light_cursor(epoch TEXT PRIMARY KEY, seq TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS light_alias(k TEXT PRIMARY KEY,v TEXT)")


def queue(db, k, body):
    db.execute(
        """INSERT INTO light_docs(k,rev,pending) VALUES(?,'0',?)
       ON CONFLICT(k) DO UPDATE SET pending=excluded.pending""",
        (k, encode(body)),
    )


def capture_bookmarks(client):
    db=client.db
    def identity(key):
        return str(uuid5(UUID(client.lib),"stage5-import:"+client.account+":"+key))
    for cid,fav,title,url,stamp,creator,platform,name,description,copy,article in db.execute("""
        SELECT c.id,c.favorite,c.title,c.url,c.discovered,a.id,a.platform,a.name,c.description,c.body,c.article IS NOT NULL
        FROM contents c JOIN creators a ON a.id=c.creator_id
        WHERE c.subscription_verified AND c.bookmark_explicit AND NOT c.cloud_member
        AND NOT EXISTS(SELECT 1 FROM hidden_subscription_posts WHERE content_id=c.id)"""):
        feed="feed:"+identity("feed:"+cid)
        creator_id=identity("creator:"+creator)
        row=db.execute("SELECT coalesce(pending,body),conflict FROM light_docs WHERE k=?",(feed,)).fetchone()
        if row and (row[1] or not row[0]):continue
        if not row:
            if not clean(name,160,True) or not clean(platform,64,True):continue
            if not db.execute("SELECT 1 FROM light_docs WHERE k=?",("creator:"+creator_id,)).fetchone():
                queue(db,"creator:"+creator_id,dict(name=clean(name,160,True),platform=clean(platform,64,True)))
            from lgk.capture_topics import fields
            caption = fields(dict(platform=platform,title=title,description=description,body=copy,article=article))
            body=compact(dict(title=clean(caption["title"],256,True) or "未命名订阅",
                              url=public(url),createdAt=timestamp(stamp),creatorId=creator_id))
        else:body=json.loads(row[0])
        if body.get("favorite")!=bool(fav):
            queue(db,feed,dict(body,favorite=bool(fav)))
        db.execute("INSERT OR REPLACE INTO light_alias VALUES(?,?)",(feed,"post:"+cid))
        db.execute("UPDATE contents SET bookmark_explicit=0 WHERE id=?",(cid,))


def capture_new(client, keys):
    # Only newly created account rows. Imported objects have already been
    # assigned a stable ID and are handled by the authorized history pipeline.
    for key in keys:
        row = client.rows[key]
        if not row["local"] or row["recent"] <= 0:
            continue
        name = key.split(":", 1)[1]
        body = {"createdAt": timestamp(row["recent"])}
        if row["kind"] == "item":
            item = client.db.execute(
                "SELECT platform,author,url,kind,article,published FROM contents WHERE id=?", (name,)
            ).fetchone()
            if item:
                row["native_detail"]=True
                client.put(row)
                body.update(
                    savedAt=timestamp(row["recent"]),
                    platform=clean(item[0], 64, True),
                    author=clean(item[1], 160, True),
                    url=public(item[2]),contentKind="article" if item[4] else item[3],
                    publishedAt=timestamp(item[5]),
                )
        else:
            native = client.db.execute("SELECT idea_id FROM idea_comments WHERE id=?", (name,)).fetchone()
            if native:
                highlight = client.rows.get("comment:" + native[0])
                if highlight and (highlight["local"] or {}).get("text", "").startswith("SKH1:"):
                    body["highlightId"] = highlight["id"]
            else:
                note = client.db.execute("SELECT anchor FROM ideas WHERE id=?", (name,)).fetchone()
                if note:
                    body.update(anchor(note[0]))
        if compact(body):
            queue(client.db, "meta:" + row["id"], compact(body))


def incomplete(db,status):
    problems={x["id"]:x for x in (status or {}).get("incomplete",[])}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='manuscript_errors'").fetchone():
        for rid,title,reason in db.execute("SELECT * FROM manuscript_errors"):
            problems[rid]=dict(id=rid,title=title,reason=reason)
    return list(problems.values())


def capture_manuscripts(client, *, rich=False):
    """Queue local text changes once. Remote-only metadata stays in light_docs."""
    from lgk.work_ai import source, version_of

    db = client.db
    db.execute("CREATE TABLE IF NOT EXISTS manuscript_errors(id TEXT PRIMARY KEY,title TEXT,reason TEXT)")
    db.execute("DELETE FROM manuscript_errors")
    columns = ("id", "kind", "body", "description", "video_width", "video_height",
               "transcript", "polished", "analysis")
    for values in db.execute("""
            SELECT c.id,c.kind,c.body,c.description,c.video_width,c.video_height,t.segments,p.segments,
              (SELECT body FROM analyses WHERE content_id=c.id AND agent_id IS NULL AND kind='full'
               AND json_valid(body) ORDER BY created DESC LIMIT 1)
            FROM contents c
            LEFT JOIN transcripts t ON t.content_id=c.id AND t.kind='full'
            LEFT JOIN polished p ON p.content_id=c.id
            WHERE t.segments IS NOT NULL OR p.segments IS NOT NULL
               OR (? AND (c.video_width IS NOT NULL
                   OR EXISTS(SELECT 1 FROM analyses WHERE content_id=c.id AND kind='full')
                   OR EXISTS(SELECT 1 FROM work_ai_documents WHERE content_id=c.id AND kind='edited')))""", (rich,)):
        item = dict(zip(columns, values))
        name = item["id"]
        row = client.rows.get("post:" + name)
        if not row or not billable("item", row["local"]):
            continue
        try:
            fields = media(item)
            if rich:
                kind, blocks = source(item, {"segments": json.loads(item["transcript"] or "[]")})
                edited = db.execute(
                    "SELECT body FROM work_ai_documents WHERE content_id=? AND version=? AND kind='edited'",
                    (name, version_of(kind, blocks)),
                ).fetchone()
                if structured := detail.structured(item, edited[0] if edited else None, checked=checked):
                    fields["detail"] = structured
                if size := detail.dimensions(item["video_width"], item["video_height"]):
                    fields["videoSize"] = size
            digest = hashlib.sha256(encode(fields).encode()).hexdigest()
            if not fields or row.get("manuscript_hash") == digest:
                continue
            key = "meta:" + row["id"]
            prior = db.execute(
                "SELECT coalesce(pending,body),conflict FROM light_docs WHERE k=?", (key,)
            ).fetchone()
            if prior and (prior[1] or prior[0] == "null"):
                continue
            body = json.loads(prior[0]) if prior and prior[0] else {}
            if not rich and ("detail" in body or "videoSize" in body):
                continue
            if "transcript" in fields:
                body.pop("cues", None)
            if "detail" in fields and isinstance(previous := body.get("detail"), dict):
                if previous.get("source") == fields["detail"]["source"]:
                    fields["detail"] = {**previous, **fields["detail"]}
            merged = compact({**body, **fields})
            if not prior or encode(merged) != prior[0]:
                queue(db, key, merged)
        except (Incomplete, KeyError, TypeError, ValueError) as exc:
            db.execute("INSERT OR REPLACE INTO manuscript_errors VALUES(?,?,?)",
                       (row["id"],row["local"].get("title") or "未命名作品",str(exc)))
            continue
        row["manuscript_hash"] = digest
        client.put(row)


def desktop_key(row):
    prefix, name = row["key"].split(":", 1)
    if prefix == "link":
        return "link:" + row["target"][5:] if row["target"] else None
    if prefix == "post":
        return "saved:" + name
    if prefix == "card" or (row.get("local") or {}).get("text", "").startswith("SKH1:"):
        return "ideas:" + name
    return "comment:" + name


def project(client, k, body):
    if k.startswith("feed:") and body and "favorite" in body:
        client.db.execute("""UPDATE contents SET favorite=? WHERE NOT cloud_member AND NOT bookmark_explicit
            AND id=(SELECT substr(v,6) FROM light_alias WHERE k=? AND v LIKE 'post:%')
            AND NOT EXISTS(SELECT 1 FROM light_docs WHERE k=? AND pending IS NOT NULL)""",
            (body["favorite"],k,k))
    if not body or not k.startswith("meta:"):
        return
    row = client.rows.get(client.ids.get(k[5:]))
    if not row or not row["local"]:
        return
    db = client.db
    name = row["key"].split(":", 1)[1]
    created = body.get("createdAt")
    if row["kind"] == "item":
        kind=body.get("contentKind")
        if kind in ("video","text","article","image"):
            db.execute("UPDATE contents SET kind=? WHERE id=?", ("text" if kind=="article" else kind,name))
        db.execute(
            """UPDATE contents SET discovered=coalesce(?,discovered),
              favorited_at=CASE WHEN favorite=1 THEN coalesce(favorited_at,?) ELSE favorited_at END,published=coalesce(?,published),
              author=coalesce(?,author),url=coalesce(?,url),platform=coalesce(?,platform) WHERE id=?""",
            (
                created,
                body.get("savedAt"),
                body.get("publishedAt"),
                body.get("author"),
                body.get("url"),
                body.get("platform"),
                name,
            ),
        )
    elif row["kind"] in ("card", "comment", "link"):
        if row["kind"] == "link" and row["target"]:
            name = row["target"][5:]
        if created is not None and row["kind"] != "link":
            db.execute("UPDATE ideas SET created=? WHERE id=?", (created, name))
            db.execute("UPDATE idea_comments SET created=? WHERE id=?", (created, name))
        target = client.rows.get(client.ids.get(body.get("highlightId")))
        if (
            target
            and target["local"]
            and target["parent"] == row["parent"]
            and target["local"]["text"].startswith("SKH1:")
        ):
            db.execute("UPDATE ideas SET deleted=coalesce(deleted,?) WHERE id=?", (created or 1, name))
            db.execute(
                """INSERT INTO idea_comments VALUES(?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET text=excluded.text,created=excluded.created""",
                (name, target["key"].split(":")[1], row["local"]["text"], created or row["recent"]),
            )
        elif row["kind"] == "comment" and (row["parent"] or "").startswith("post:"):
            db.execute("DELETE FROM idea_comments WHERE id=?", (name,))
            db.execute("UPDATE ideas SET deleted=NULL WHERE id=?", (name,))
        if "startMs" in body:
            prev = db.execute("SELECT anchor FROM ideas WHERE id=?", (name,)).fetchone()
            if prev:
                anchor = json.loads(prev[0] or "null") or {}
                anchor["start"] = body["startMs"] / 1000
                for field in ("layer", "offset"):
                    if field in body:
                        anchor[field] = body[field]
                if "endMs" in body:
                    anchor["end"] = body["endMs"] / 1000
                db.execute("UPDATE ideas SET anchor=? WHERE id=?", (encode(anchor), name))


def pull(client, api):
    db = client.db
    cursor = db.execute("SELECT seq FROM light_cursor WHERE epoch=?", (client.epoch,)).fetchone()
    if not cursor and db.execute("SELECT 1 FROM light_cursor").fetchone():
        with db:
            db.execute("DELETE FROM light_docs WHERE pending IS NULL")
            db.execute("UPDATE light_docs SET conflict=1,flight=NULL WHERE pending IS NOT NULL")
            db.execute("DELETE FROM light_cursor")
            db.execute("INSERT INTO light_cursor VALUES(?, '0')", (client.epoch,))
    after = cursor[0] if cursor else "0"
    while True:
        page = api.request("GET", "light", params=dict(epoch=client.epoch, after=after, limit=100))
        if page["epoch"] != client.epoch or (page["hasMore"] and int(page["next"]) <= int(after)):
            raise Rejected("reset_required")
        received = []
        with db:
            for change in page["changes"]:
                if change["lib"] != client.lib:
                    continue
                k = change["kind"] + ":" + change["id"]
                prior = db.execute("SELECT rev,pending,flight FROM light_docs WHERE k=?", (k,)).fetchone()
                if prior and int(prior[0]) >= int(change["rev"]):
                    continue
                if prior and k.startswith("creator:") and change["body"] and "paused" not in change["body"]:
                    last = db.execute("SELECT body FROM light_docs WHERE k=?", (k,)).fetchone()
                    if (json.loads(last[0] or "null") or {}).get("paused") is True:
                        change["body"]["paused"] = True
                body = encode(change["body"])
                pending = prior and prior[1]
                own = prior and prior[2] and encode(json.loads(prior[2])["body"]) == body
                keep = bool(pending and pending != body)
                conflict = keep and not own
                db.execute(
                    """INSERT OR REPLACE INTO light_docs(k,rev,body,pending,conflict)
                            VALUES(?,?,?,?,?)""",
                    (k, change["rev"], body, pending if keep else None, conflict),
                )
                if not conflict:
                    project(client, k, change["body"])
                received.append((k, change["rev"]))
            after = page["next"]
            db.execute("INSERT OR REPLACE INTO light_cursor VALUES(?,?)", (client.epoch, after))
        if client.progress:
            client.progress.committed("downloaded", client.epoch, received)
        if not page["hasMore"]:
            return


def flush(client, api):
    db = client.db
    if api.summary.get("lightSyncSupported") is True:
        pull(client, api)
        if client.native() and api.summary.get("workDetailSupported") is True:
            with db:
                capture_manuscripts(client, rich=True)
        for key, rev, raw, flight in list(
            db.execute("""SELECT k,rev,pending,flight FROM light_docs
                 WHERE pending IS NOT NULL AND NOT conflict ORDER BY k""")
        ):
            kind, identity = key.split(":", 1)
            if (
                kind == "creator"
                and "paused" in (json.loads(raw) or {})
                and api.summary.get("creatorPauseSupported") is not True
            ):
                continue
            if kind=="feed" and "favorite" in (json.loads(raw) or {}) and not api.summary.get("feedBookmarkSupported"):
                continue
            if kind == "meta":
                fields = json.loads(raw) or {}
                if ("detail" in fields or "videoSize" in fields) and api.summary.get("workDetailSupported") is not True:
                    continue
                obj = client.rows.get(client.ids.get(identity))
                if (not obj or obj["local"] is None or not obj["base"]
                        or obj["error"] or obj["remote"] or obj["flight"]):
                    continue
            if kind == "feed" and (body := json.loads(raw)):
                parent = db.execute("SELECT body,conflict FROM light_docs WHERE k=?",
                                    ("creator:" + body["creatorId"],)).fetchone()
                if not parent or not json.loads(parent[0] or "null") or parent[1]:
                    continue
            req = (
                json.loads(flight)
                if flight
                else dict(
                    lib=client.lib,
                    epoch=client.epoch,
                    id=identity,
                    kind=kind,
                    op=str(uuid4()),
                    base=rev,
                    body=json.loads(raw),
                )
            )
            if req["epoch"] != client.epoch:
                continue
            with db:
                db.execute("UPDATE light_docs SET flight=? WHERE k=?", (encode(req), key))
            try:
                ack = api.request("POST", "light", json=req)
            except Rejected as error:
                if kind == "feed" and str(error) == "creator_paused" and rev == "0":
                    # No remote feed exists. Keep the guest snapshot intact,
                    # and require explicit backfill after a later resume.
                    with db:
                        db.execute("DELETE FROM light_docs WHERE k=? AND rev='0'", (key,))
                    pull(client, api)
                    continue
                if str(error) in ("reset_required", "unavailable"):
                    raise
                with db:
                    if str(error) == "invalid_parent":
                        db.execute("UPDATE light_docs SET flight=NULL WHERE k=?", (key,))
                    else:
                        db.execute("UPDATE light_docs SET conflict=1,flight=NULL WHERE k=?", (key,))
                if str(error) == "conflict":
                    pull(client, api)
                continue
            with db:
                value = encode(req["body"])
                db.execute(
                    """UPDATE light_docs SET rev=?,body=?,flight=NULL,pending=CASE WHEN pending=? THEN NULL ELSE pending END
                           WHERE k=?""",
                    (ack["revision"], value, value, key),
                )
                project(client, key, req["body"])
            if client.progress:
                client.progress.committed("uploaded", client.epoch, [(key, ack["revision"])])
    return {
        k: "conflict" if conflict else "pending"
        for k, conflict in db.execute("SELECT k,conflict FROM light_docs WHERE pending IS NOT NULL")
    }


def view(client, profile):
    db = client.db
    info = dict(
        accountId=profile.account,
        supported=profile.api.summary.get("lightSyncSupported") is True,
        review=None,
        meta={},
        creators=[],
        feeds=[],
        pending=0,
        conflicts=0,
        reviewIds={desktop_key(r): r["id"] for r in client.rows.values() if billable(r["kind"], r["local"])},
        aliases=dict(db.execute("SELECT k,v FROM light_alias")),
    )
    for key, body, pending, conflict in db.execute("SELECT k,body,pending,conflict FROM light_docs"):
        info["pending"] += int(bool(pending))
        info["conflicts"] += int(bool(conflict))
        kind, identity = key.split(":", 1)
        obj = json.loads((body if conflict else pending or body) or "null")
        if not obj:
            continue
        if kind == "review":
            order = []
            position = 0
            for i, cloud_id in enumerate(obj["order"]):
                row = client.rows.get(client.ids.get(cloud_id))
                if row and billable(row["kind"], row["local"]):
                    order.append(desktop_key(row))
                    position += int(i < obj["position"])
            info["review"] = dict(day=obj["day"], order=order, position=position)
        elif kind == "meta":
            row = client.rows.get(client.ids.get(identity))
            if row and row["local"]:
                info["meta"][desktop_key(row)] = obj
        else:
            info[kind + "s"].append(dict(id=identity, **obj))
    from .assets import decorate

    from lgk.web_delivery import public_image

    if db.execute("SELECT 1 FROM sqlite_master WHERE name='capture_public'").fetchone():
        captured = {identity: json.loads(body) for identity, body in db.execute(
            "SELECT id,body FROM capture_public WHERE epoch=? AND json_extract(body,'$.kind')='creator'",
            (client.epoch,))}
        for creator in info["creators"]:
            public = captured.get(creator["id"])
            if public:
                creator["publicAvatar"] = public_image(public["avatar"])
                creator["publicDescription"] = public["description"]
                if creator["name"] == creator.get("url", "").rsplit("/", 1)[-1]:
                    creator["name"] = public["author"] or public["title"] or creator["name"]
                if creator["platform"] == "xiaohongshu":
                    creator["platform"] = "xhs"

    memberships={(r["local"] or {}).get("feedId"):r for r in client.rows.values()
                 if r["kind"]=="item" and (r["local"] or {}).get("feedId")}
    revisions=dict(db.execute("SELECT substr(k,6),rev FROM light_docs WHERE k LIKE 'feed:%'"))
    from lgk.capture_topics import fields
    platforms = {creator["id"]: creator.get("platform") for creator in info["creators"]}
    for feed in info["feeds"]:
        if feed.get("contentKind") != "article":
            caption = fields(dict(platform=platforms.get(feed.get("creatorId")),
                                  title=feed.get("title"), description=feed.get("summary")))
            feed["title"] = caption["title"]
            if "summary" in feed:
                feed["summary"] = caption["description"]
        feed["revision"]=revisions[feed["id"]]
        linked=memberships.get(feed["id"])
        feed["member"]=bool(linked)
        if linked:
            feed["favorite"] = linked["local"].get("favorite", False)
            if not linked["local"].get("sourceOnly") and linked["key"].startswith("post:"):
                feed["contentId"] = linked["key"].split(":", 1)[1]
    return decorate(client, profile, info)


def install(host, data, execute):
    route = next(r for r in host.router.routes if r.endpoint is host.session)
    host.router.routes.remove(route)

    @host.router.get("/session")
    def session():
        profile = host.active
        result = host.session()
        if profile and profile is host.active and result.get("accountId") == profile.account:
            with closing(profile.open()) as db:
                from .history import status
                from .history_review import display
                result["reviews"]=display(db)
                consent=status(db)
                result["history"]=json.loads(consent[1]) if consent else None
                result["incomplete"]=incomplete(db,result["history"])
                pending, issues = db.execute(
                    "SELECT count(*),coalesce(sum(conflict),0) FROM light_docs WHERE pending IS NOT NULL"
                ).fetchone()
                queued, failed, limited = db.execute(
                    "SELECT count(*),coalesce(sum(failed!=0),0),coalesce(sum(failed=2),0) "
                    "FROM asset_docs WHERE pending IS NOT NULL"
                ).fetchone()
            result["images"] = dict(pending=queued, failed=failed, limited=limited)
            result["pending"] += pending + queued
            result["issues"] += issues + failed
        return result

    @host.router.get("/light")
    def read():
        profile = host.require_profile()
        with closing(profile.open()) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            client = host.Desktop.read_snapshot(db, profile.account, profile.library)
            result = view(client, profile)
        host.require_profile()
        return result

    @host.router.post("/light/feeds/{identity}/action")
    def feed_action(identity: UUID,body: dict):
        with host.lock, closing(host.require_profile().open()) as db:
            profile=host.require_profile()
            if (body.get("accountId")!=profile.account or not profile.api.summary.get("feedBookmarkSupported")
                    or body.get("action") not in ("bookmark","add")):
                raise HTTPException(409,"请核对账户和服务版本")
            client=host.Desktop(db,profile.account,profile.library)
            key="feed:"+str(identity)
            with db:
                db.execute("BEGIN IMMEDIATE")
                doc=db.execute("SELECT rev,coalesce(pending,body),conflict FROM light_docs WHERE k=?",(key,)).fetchone()
                if not doc or doc[0]!=body.get("revision") or doc[2] or not json.loads(doc[1] or "null"):
                    raise HTTPException(409,"动态已变化")
                feed=json.loads(doc[1])
                linked=next((r for r in client.rows.values() if r["kind"]=="item" and
                             (r["local"] or {}).get("feedId")==str(identity)),None)
                if body["action"]=="bookmark":
                    if type(body.get("favorite")) is not bool:raise HTTPException(422)
                    if linked:
                        if linked["error"] or linked["remote"]:raise HTTPException(409,"请处理冲突")
                        linked["local"]=dict(linked["local"],favorite=body["favorite"])
                        client.project(linked);client.put(linked)
                    else:
                        queue(db,key,dict(feed,favorite=body["favorite"]))
                elif not linked:
                    limit=profile.api.summary.get("limit")
                    if limit is not None and int(profile.api.summary["used"])>=int(limit):
                        raise HTTPException(409,"额度已满")
                    if any((r.get("base") or {}).get("feedId")==str(identity) for r in client.rows.values()):
                        raise HTTPException(409,"请先同步删除")
                    from lgk.capture_topics import fields
                    creator_doc = db.execute(
                        "SELECT coalesce(pending,body) FROM light_docs WHERE k=?",
                        ("creator:" + feed["creatorId"],),
                    ).fetchone()
                    creator = json.loads(creator_doc[0] or "null") or {} if creator_doc else {}
                    caption = fields(dict(platform=creator.get("platform"), title=feed["title"],
                                          description=feed.get("summary"), article=feed.get("contentKind")=="article"))
                    data=dict(title=caption["title"],text="",
                              feedId=str(identity),origins=["share","monitor"],
                              favorite=feed.get("favorite",False),ignored=False,readAt=None)
                    record=client.new("post:"+str(uuid4()),"item")
                    record["local"]=data
                    client.project(record);client.put(record)
                    meta = compact(dict(url=feed.get("url"), contentKind=feed.get("contentKind"),
                                        platform=creator.get("platform"), author=feed.get("author") or creator.get("name"),
                                        publishedAt=feed.get("publishedAt")))
                    if meta:
                        project(client, "meta:" + record["id"], meta)
                        queue(db, "meta:" + record["id"], meta)
            return {"ok":True}

    @host.router.get("/light/conflicts")
    def conflicts():
        with host.lock, closing(host.require_profile().open()) as db:
            return [
                dict(
                    key=k,
                    revision=rev,
                    remote=json.loads(body or "null"),
                    local=json.loads(pending),
                    version=hashlib.sha256(encode([k, rev, body, pending]).encode()).hexdigest(),
                )
                for k, rev, body, pending in db.execute(
                    "SELECT k,rev,body,pending FROM light_docs WHERE conflict=1 AND pending IS NOT NULL"
                )
            ]

    @host.router.post("/light/resolve")
    def resolve(body: dict):
        with host.lock:
            profile = host.require_profile()
            if body.get("accountId") != profile.account or body.get("choice") not in ("local", "remote"):
                raise HTTPException(409, "请核对账号与选择")
            host.sync()
            match = next((x for x in conflicts() if x["version"] == body.get("version")), None)
            if not match or (not match["remote"] and body["choice"] != "remote"):
                raise HTTPException(409, "版本已变化，请重新核对")
            with closing(profile.open()) as db:
                client = host.Desktop(db, profile.account, profile.library)
                with db:
                    if body["choice"] == "remote":
                        db.execute("UPDATE light_docs SET pending=NULL WHERE k=?", (match["key"],))
                        project(client, match["key"], match["remote"])
                    elif match["key"].startswith("feed:") and "favorite" in match["local"]:
                        queue(db,match["key"],dict(match["remote"],favorite=match["local"]["favorite"]))
                    elif match["key"].startswith("creator:") and "paused" in match["local"]:
                        queue(db, match["key"], {**match["remote"], "paused": match["local"]["paused"]})
                    db.execute("UPDATE light_docs SET conflict=0,flight=NULL WHERE k=?", (match["key"],))
            return host.sync()

    @host.router.post("/light/review")
    def review(body: dict):
        with host.lock, closing(host.require_profile().open()) as db:
            profile = host.require_profile()
            client = host.Desktop(db, profile.account, profile.library)
            keys = {desktop_key(r): r["id"] for r in client.rows.values() if billable(r["kind"], r["local"])}
            try:
                order = [keys[k] for k in body["order"]]
                day = date.fromisoformat(body["day"]).isoformat()
                pos = body["position"]
                if len(set(order)) != len(order) or type(pos) != int or not 0 <= pos <= len(order):
                    raise ValueError
            except (KeyError, ValueError, TypeError):
                raise HTTPException(409, "回顾列表已变化，请刷新") from None
            if db.execute(
                "SELECT 1 FROM light_docs WHERE k=? AND conflict=1", ("review:" + profile.library,)
            ).fetchone():
                raise HTTPException(409, "回顾进度冲突，请先核对")
            with db:
                queue(db, "review:" + profile.library, dict(order=order, day=day, position=pos))
            return dict(ok=True)

    def plan(token=None):
        profile = host.require_profile()
        with closing(profile.open()) as db:
            client = host.Desktop(db, profile.account, profile.library)
            try:
                me = profile.api.me()
                if (
                    me["accountId"] != profile.account
                    or client.lib not in me["libraryIds"]
                    or me["epoch"] != client.epoch
                ):
                    raise HTTPException(409, "账号版本变化")
                supported = me.get("lightSyncSupported") is True
                if token is not None:
                    if not supported:
                        raise HTTPException(409, "尚不支持轻量同步")
                    client.pull(profile.api, client.epoch)
                    pull(client, profile.api)
                docs, aliases, replies = collect(client, data / "library.sqlite3")
            except (Rejected, httpx.HTTPError):
                raise HTTPException(503, "请稍后重试") from None
            except (sqlite3.Error, ValueError, KeyError, TypeError):
                raise HTTPException(409, "请重新核对本机快照") from None
            skipped = 0
            for k in list(docs):
                if k.startswith("feed:"):
                    parent = db.execute(
                        "SELECT body,pending FROM light_docs WHERE k=?", ("creator:" + docs[k]["creatorId"],)
                    ).fetchone()
                    if parent and (
                        not json.loads(parent[0] or "null")
                        or any((json.loads(raw or "null") or {}).get("paused") for raw in parent)
                    ):
                        skipped += 1
                        del docs[k]
                        continue
                old = db.execute("SELECT body,pending FROM light_docs WHERE k=?", (k,)).fetchone()
                if old:
                    existing = json.loads(old[0] or "null")
                    if existing and not old[1] and k.startswith("meta:"):
                        docs[k] = {**docs[k], **existing}
                        if docs[k] != existing:
                            continue
                    skipped += 1
                    del docs[k]
            digest = hashlib.sha256(encode([docs, aliases, replies, client.epoch]).encode()).hexdigest()
            if token is None:
                token = secrets.token_urlsafe(24)
                profile.light_plan = token, digest
                return dict(
                    accountId=profile.account,
                    snapshot=token,
                    supported=supported,
                    skipped=skipped,
                    meta=sum(k.startswith("meta:") for k in docs),
                    creators=sum(k.startswith("creator:") for k in docs),
                    feeds=sum(k.startswith("feed:") for k in docs),
                    comments=len(replies),
                )
            if getattr(profile, "light_plan", None) != (token, digest):
                raise HTTPException(409, "资料有变化，请重新核对")
            with db:
                db.execute("BEGIN IMMEDIATE")
                for rid, reply in replies.items():
                    row = client.new("comment:" + rid, "comment", rid, parent=reply["parent"])
                    row.update(local=dict(text=reply["text"]), recent=reply["created"])
                    client.project(row)
                    client.put(row)
                for k, body in docs.items():
                    queue(db, k, body)
                db.executemany("INSERT OR REPLACE INTO light_alias VALUES(?,?)", aliases.items())
            profile.light_plan = None
            return len(docs) + len(replies)

    @host.router.get("/light/preview")
    def preview():
        with host.lock:
            return plan()

    @host.router.post("/light/backfill")
    def backfill(body: dict, runId: UUID | None = None):
        with host.lock:
            profile = host.require_profile()
            if (
                body.get("accountId") != profile.account
                or body.get("confirm") is not True
                or not isinstance(body.get("snapshot"), str)
            ):
                raise HTTPException(409, "请确认当前账号和范围")
            return execute(runId, lambda: plan(body["snapshot"]))
