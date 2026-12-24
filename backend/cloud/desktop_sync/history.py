"""Account-bound opt-in. Existing tombstones, conflicts and local flights win."""
from contextlib import closing
import json,sqlite3
from uuid import uuid4,uuid5,UUID
from fastapi import HTTPException
from . import import_local, light, assets, history_review
from .core import encode
from .light_source import compact,Incomplete
from .recovery import identity


def scope(profile,data,me):
    if me["accountId"]!=profile.account or profile.library not in me["libraryIds"]:
        raise ValueError("account mismatch")
    return encode([profile.account,profile.library,me["epoch"],identity(data/"library.sqlite3")])


def grant(profile,data):
    value=scope(profile,data,profile.api.me())
    with closing(profile.open()) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS history_scope(singleton INTEGER PRIMARY KEY,scope TEXT,status TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS history_seen(k TEXT PRIMARY KEY,body TEXT)")
        if db.execute("SELECT 1 FROM history_scope WHERE scope<>?",(value,)).fetchone():
            db.execute("DELETE FROM history_seen")
            history_review.setup(db)
            db.execute("DELETE FROM history_review")
            db.execute("DELETE FROM history_redirect")
        db.execute("INSERT OR REPLACE INTO history_scope VALUES(1,?,?)",(value,encode({"waiting":True})))


def status(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='history_scope'").fetchone():
        return db.execute("SELECT scope,status FROM history_scope").fetchone()


def retry_legacy(profile, data, client, api, me):
    """Reopen only a proven state-only import refused by the legacy endpoint."""
    db = client.db
    consent = status(db)
    if (not consent or not client.epoch or me["epoch"] != client.epoch
            or me.get("itemStateSupported") is not True
            or not any(r.get("legacyPending") for r in client.rows.values())):
        return
    path = data / "library.sqlite3"
    authorized = scope(profile, data, me)
    if authorized != consent[0]:
        return
    from types import SimpleNamespace
    from .repair_state import FIELDS
    from .core import safe_change

    source = import_local.source_rows(path)
    if len({r["id"] for r in source[0]}) != len(source[0]):
        return
    _, _, original = import_local.plan(profile, SimpleNamespace(ids={}, rows={}), source, me)
    candidates = {}
    for key, proposed in original.items():
        row = client.rows.get(key)
        if (not key.startswith("post:") or not row or row["id"] != proposed["id"]
                or row["kind"] != "item" or not row.get("legacyPending")
                or row["error"] not in ("conflict", "upgrade_required", "invalid")
                or row.get("legacyRejection") not in (None, "upgrade_required", "invalid")
                or any(row.get(k) for k in ("flight", "delete_group", "parent", "target", "image"))
                or not row["base"] or not row["local"] or row["rev"] != "1"):
            continue
        desired = proposed["local"]
        baseline = {k: v for k, v in desired.items() if k not in (*FIELDS, "feedId")}
        stamp = desired.get("readAt")
        if stamp is not None and (type(stamp) not in (int, float) or not 0 <= stamp < 253402300800):
            continue
        if (desired.get("sourceOnly") or row["base"] != baseline or row["local"] != desired
                or not safe_change(row, desired)):
            continue
        attempt = encode([client.epoch, row["rev"], desired])
        if row.get("legacyAttempt") != attempt:
            candidates[row["id"]] = (row, attempt)
    if not candidates:
        return
    after, heads = "0", {}
    while True:
        page = api.pull(epoch=client.epoch, after=after, limit=100)
        if page["epoch"] != client.epoch:
            raise ValueError("epoch changed")
        for head in page["changes"]:
            if int(head["seq"]) <= int(after):
                raise ValueError("unordered page")
            after = head["seq"]
            if head["lib"] == client.lib and head["id"] in candidates:
                if head["id"] in heads:
                    raise ValueError("duplicate item")
                heads[head["id"]] = head
        if page["next"] != after or (page["hasMore"] and not page["changes"]):
            raise ValueError("invalid page")
        if not page["hasMore"]:
            break
    if scope(profile, data, api.me()) != authorized:
        raise ValueError("history scope changed")
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True, timeout=1)) as guard, guard, db:
        guard.execute("BEGIN IMMEDIATE")
        db.execute("BEGIN IMMEDIATE")
        if import_local.source_rows(path) != source or identity(path) != json.loads(authorized)[3]:
            raise ValueError("original library changed")
        for item_id, (row, attempt) in candidates.items():
            head = heads.get(item_id, {})
            stored = db.execute("SELECT data FROM sync_objects WHERE key=?", (row["key"],)).fetchone()
            if (not stored or json.loads(stored[0]) != row or head.get("kind") != "item"
                    or head.get("rev") != row["rev"] or head.get("body") != row["base"]
                    or any(head.get(k) for k in ("parent", "target", "image"))
                    or (row["remote"] and (row["remote"]["rev"] != row["rev"]
                         or row["remote"]["body"] != row["base"]))
                    or db.execute("SELECT 1 FROM light_docs WHERE k=? AND (pending IS NOT NULL OR flight IS NOT NULL OR conflict)",
                                  ("meta:" + item_id,)).fetchone()):
                continue
            row.update(legacyAttempt=attempt, remote=None, error=None)
            row.pop("legacyPending", None)
            row.pop("legacyRejection", None)
            client.put(row)


def delta(db,key,body,current,counts):
    old=db.execute("SELECT body FROM history_seen WHERE k=?",(key,)).fetchone()
    baseline=json.loads(old[0]) if old else {}
    merged=current.copy()
    for field,value in body.items():
        if field in baseline and baseline[field]==value:continue
        if field not in current or (old and field in baseline and baseline[field]==current[field]):
            merged[field]=value
        elif old and current.get(field)!=value:
            counts["review"]+=1
            return current
    if key.startswith("meta:"):compact(merged)
    db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?)",(key,encode(body)))
    return merged


def run(profile,client,data,previous):
    db=client.db
    consent=status(db)
    if not consent:return previous
    api=profile.api
    me=api.me()
    path=data/"library.sqlite3"
    if scope(profile,data,me)!=consent[0] or me["epoch"]!=client.epoch:
        with db:db.execute("UPDATE history_scope SET status=?", (encode({"renew":True}),))
        return previous
    if not me.get("itemStateSupported") or not me.get("lightSyncSupported") or not me.get("assetsSupported"):
        raise ValueError("server does not support history")
    source=import_local.source_rows(path)
    if scope(profile,data,me)!=consent[0]:raise ValueError("source changed")
    summary,_,entries=import_local.plan(profile,client,source,me)
    if summary["sources"] and not summary["sourceOnlySupported"]:raise ValueError("sourceOnly")
    counts=dict(review=summary["excluded"])
    if entries:
        import_local.stage(client,entries)
        client.load()
    # Original rows retain deterministic IDs. Never infer deletes from absence.
    from types import SimpleNamespace
    _,_,all_rows=import_local.plan(profile,SimpleNamespace(ids={},rows={}),source,me)
    history_review.setup(db)
    redirects=history_review.redirect(db)
    with db:
        suspended=history_review.suspend_absent(db,source,all_rows)
        for proposed in all_rows.values():
            original=proposed["id"]
            if original in suspended:continue
            r=client.rows.get(client.ids.get(redirects.get(original,original)))
            if not r or r["kind"]=="link":continue
            if not r["local"] or r["remote"] or r["error"] or r["flight"]:
                history_review.remember(db,original,r,proposed["local"],consent[0],counts)
                continue
            if r["kind"]=="item" and "favorite" not in r["local"]:
                counts["review"]+=1
                continue
            if r["base"]!=r["local"] and r["key"] not in entries:
                history_review.remember(db,original,r,proposed["local"],consent[0],counts)
                continue
            body=delta(db,"entity:"+original,proposed["local"],r["local"],counts)
            if body!=r["local"]:
                r["local"]=body
                client.project(r)
                client.put(r)
    if entries or any(r["local"]!=r["base"] for r in client.rows.values()):
        previous=client.sync(api, auxiliary=False)
    light.pull(client, api)
    assets.pull(client, api)
    problems=[]
    docs,aliases,replies=light.collect(client,path,problems=problems)
    # Account-side captures use their existing object ID and private cache.
    # Do not re-import cloud projections as if they were original source rows.
    native,_,_=light.collect(client,profile.path,native=True,problems=problems)
    for key,body in native.items():docs.setdefault(key,body)
    if scope(profile,data,me)!=consent[0]:raise ValueError("source changed")
    with db:
        for rid,reply in replies.items():
            row=client.new("comment:"+rid,"comment",rid,parent=reply["parent"])
            row.update(local=dict(text=reply["text"]),recent=reply["created"])
            client.project(row)
            client.put(row)
        for key,body in docs.items():
            if not body:continue
            old=db.execute("SELECT body,pending,flight,conflict FROM light_docs WHERE k=?",(key,)).fetchone()
            current=json.loads(old[0] or "null") if old else {}
            if old and (not current or any(old[1:])):continue
            if key.startswith("feed:"):
                parent=db.execute("SELECT body FROM light_docs WHERE k=?",("creator:"+body["creatorId"],)).fetchone()
                if parent and (json.loads(parent[0] or "null") or {}).get("paused"):continue
            try:merged=delta(db,key,body,current,counts)
            except Incomplete as exc:
                rid=key.split(":",1)[1]
                obj=client.rows.get(client.ids.get(rid)) or {}
                problems.append(dict(id=rid,title=(obj.get("local") or {}).get("title") or "未命名作品",reason=str(exc)))
                continue
            if merged!=current:light.queue(db,key,merged)
        db.executemany("INSERT OR REPLACE INTO light_alias VALUES(?,?)",aliases.items())
    if replies:
        previous=client.sync(api, auxiliary=False)
    pending={**previous, **light.flush(client,api)}
    pictures,pauses,stats=assets.collect(client,data,data,False)
    extra,_,miss=assets.collect(client,data,profile.path.with_suffix(".files"),False,native_path=profile.path)
    pictures.update(extra)
    stats["missing"]+=miss["missing"]
    if scope(profile,data,me)!=consent[0]:raise ValueError("source changed")
    # Publish existing feed entries before setting an initial pause.
    if me.get("creatorPauseSupported"):
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as src,db:
            for cid,value in src.execute("SELECT id,paused FROM creators"):
                key="creator:"+str(uuid5(UUID(client.lib),"stage5-import:"+client.account+":creator:"+cid))
                row=db.execute("SELECT body FROM light_docs WHERE k=? AND pending IS NULL AND flight IS NULL AND NOT conflict",(key,)).fetchone()
                if not row or not (now:=json.loads(row[0] or "null")):continue
                old=db.execute("SELECT body FROM history_seen WHERE k=?",("pause:"+key,)).fetchone()
                prior=json.loads(old[0]) if old else None
                if prior!=bool(value) and bool(now.get("paused"))!=bool(value):
                    if (old and bool(now.get("paused"))==prior) or (not old and "paused" not in now):
                        pauses[key]=(None,{**now,"paused":bool(value)})
                    else:
                        counts["review"]+=1
                        continue
                db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?)",("pause:"+key,encode(bool(value))))
    with db:
        db.executemany("INSERT OR IGNORE INTO asset_docs(k,rev,op,pending) VALUES(?,'0',?,?)",
                       ((k,str(uuid4()),v) for k,v in pictures.items()))
        for key,(_,body) in pauses.items():light.queue(db,key,body)
    if pauses:
        pending.update({key: "pending" for key in pauses})
    pending.update(assets.flush(client,api))
    counts["review"]+=len(history_review.display(db))
    counts["missing"]=stats["missing"]
    if problems:counts["incomplete"]=problems
    with db:db.execute("UPDATE history_scope SET status=?", (encode(counts),))
    return pending


def install(host,data):
    @host.router.post("/history")
    def approve(body:dict):
        with host.lock:
            p=host.require_profile()
            if body.get("accountId")!=p.account or body.get("confirm") is not True:
                raise HTTPException(409,"请确认此账户的历史资料范围")
            grant(p,data)
            host.dirty.set()
            return {"authorized":True}
