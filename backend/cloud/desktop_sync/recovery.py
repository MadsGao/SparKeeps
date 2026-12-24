"""One-session consent to restore legacy flags from an explicitly selected database."""
from contextlib import closing
import hashlib, secrets, sqlite3, time, re, json
from uuid import uuid5, UUID
from fastapi import HTTPException
import httpx
from .core import encode, Rejected
from .import_local import source_rows
from .repair_state import legacy_preview


def identity(path):
    st=path.stat()
    if path.is_symlink() or st.st_nlink!=1:
        raise ValueError("unsafe source")
    return [st.st_dev,st.st_ino]


def inspect(host,p,path,db):
    me=p.api.me()
    scope=(p.account,p.library,me["epoch"])
    if me["accountId"]!=p.account or p.library not in me["libraryIds"]:
        raise ValueError("different account")
    with closing(sqlite3.connect(":memory:")) as copy:
        db.backup(copy)
        copy.row_factory=sqlite3.Row
        c=host.Desktop(copy,p.account,p.library)
        source=source_rows(path)
        report=legacy_preview(c,source,scope)
        # Check actual server membership, even when the saved cursor is stale.
        cursor="0"
        remote={}
        while True:
            page=p.api.pull(epoch=scope[2],after=cursor,limit=100)
            if page["epoch"]!=scope[2]:raise ValueError("epoch")
            for change in page["changes"]:
                if change["lib"]==p.library:remote[change["id"]]=change
            if not page["hasMore"]:break
            if int(page["next"])<=int(cursor):raise ValueError("cursor")
            cursor=page["next"]
        plan=[]
        for src in source[0]:
            candidate=str(uuid5(UUID(p.library),"stage5-import:"+p.account+":post:"+src["id"]))
            if src["saved"] and candidate not in c.ids:report["review"].append(candidate)
        feeds={row["id"] for row in source[0] if row.get("creator_id")}
        for x in report["changes"]:
            uid=x["id"]
            r=c.rows[c.ids[uid]]
            actual=remote.get(uid,{})
            if (actual.get("kind")=="item" and actual.get("rev")==x["revision"]
                and actual.get("body")==r["base"] and r["key"]=="post:"+uid
                and copy.execute("SELECT 1 FROM contents WHERE id=? AND title=? AND body=?",(uid,r["base"].get("title",""),r["base"]["text"])).fetchone()
                and not copy.execute("SELECT 1 FROM light_docs WHERE k=? AND (pending IS NOT NULL OR conflict)",("meta:"+uid,)).fetchone()):
                if x["originalId"] in feeds:
                    x["proposed"]["feedId"]=str(uuid5(UUID(p.library),"stage5-import:"+p.account+":feed:"+x["originalId"]))
                x["title"]=r["base"].get("title")
                plan.append(x)
            else:report["review"].append(uid)
        return dict(scope=scope,titles={r["id"]:(r["local"] or r["base"] or {}).get("title") for r in c.rows.values() if r["kind"]=="item"},source=identity(path),changes=plan,review=report["review"],
                    protected=report["protected"],reviewHash=report["reviewHash"],
                    fingerprint=hashlib.sha256(encode([source,c.rows]).encode()).hexdigest())


def install(host,data):
    path=data/"library.sqlite3"

    def run(body=None):
        p=host.require_profile()
        approved=getattr(p,"restore_plan",None)
        p.restore_plan=None
        if body is not None and (not approved or approved[0]!=body.get("token")
            or body.get("accountId")!=p.account or body.get("source")!="original-library"
            or body.get("confirm") is not True or approved[1]<time.monotonic()):
            raise HTTPException(409,"请重新选择原库并确认账号")
        with closing(p.open()) as db:
            plan=inspect(host,p,path,db)
            if body is None:
                token=secrets.token_urlsafe(32)
                p.restore_plan=token,time.monotonic()+300,plan
                return dict(plan,token=token,receiptVerified=False)
            if plan!=approved[2] or not plan["changes"]:raise ValueError("changed")
            folder=data/"recovery"
            folder.mkdir(mode=0o700,exist_ok=True)
            backup=folder/(secrets.token_hex(16)+".sqlite3")
            with closing(sqlite3.connect(backup)) as saved:
                backup.chmod(0o600)
                db.backup(saved)
            with db:
                db.execute("BEGIN IMMEDIATE")
                c=host.Desktop.attach(db,p.account,p.library)
                source=source_rows(path)
                digest=hashlib.sha256(encode([source,c.rows]).encode()).hexdigest()
                if digest!=plan["fingerprint"] or identity(path)!=plan["source"] or c.epoch!=plan["scope"][2]:
                    raise ValueError("snapshot changed")
                for change in plan["changes"]:
                    r=c.rows[c.ids[change["id"]]]
                    if not db.execute("SELECT 1 FROM contents WHERE id=? AND favorite=1 AND ignored=0 AND read_at IS NULL AND bookmark_explicit=0",(r["key"][5:],)).fetchone():
                        raise ValueError("projection changed")
                    r["local"]=dict(r["base"],**change["proposed"])
                    c.project(r)
                    c.put(r)
                db.execute("CREATE TABLE IF NOT EXISTS restore_undo(backup TEXT,key TEXT,staged TEXT,PRIMARY KEY(backup,key))")
                db.executemany("INSERT INTO restore_undo VALUES(?,?,?)",[(backup.name,c.ids[x["id"]],encode(c.rows[c.ids[x["id"]]])) for x in plan["changes"]])
            host.dirty.set()
            return dict(staged=len(plan["changes"]),backup=backup.name)

    def checked(*args):
        with host.lock:
            try:return run(*args)
            except (httpx.HTTPError,Rejected,ValueError,KeyError,OSError,sqlite3.Error):
                raise HTTPException(409,"原库或云端版本已变化，请重新核对") from None

    @host.router.get("/restore/preview")
    def preview():return checked()

    @host.router.post("/restore")
    def restore(body:dict):return checked(body)

    @host.router.post("/restore/undo")
    def undo(body:dict):
        # Fail closed after any outbound flight. Never restore a whole live profile.
        with host.lock:
            p=host.require_profile()
            name=body.get("backup","")
            if body.get("accountId")!=p.account or body.get("confirm") is not True or not re.fullmatch("[a-f0-9]{32}\\.sqlite3",name):
                raise HTTPException(409,"请核对备份和账户")
            with closing(p.open()) as db,db:
                db.execute("BEGIN IMMEDIATE")
                c=host.Desktop.attach(db,p.account,p.library)
                saved=data/"recovery"/name
                if not saved.is_file() or saved.is_symlink():raise HTTPException(409,"备份不可用")
                with closing(sqlite3.connect(saved.as_uri()+"?mode=ro",uri=True)) as prior:
                    if tuple(prior.execute("SELECT account,lib,epoch FROM sync_owner").fetchone())!=(p.account,p.library,c.epoch):
                        raise HTTPException(409,"备份范围变化")
                    batch=list(db.execute("SELECT key,staged FROM restore_undo WHERE backup=?",(name,)))
                    if not batch:raise HTTPException(409,"无可撤销批次")
                    for key,staged in batch:
                        if encode(c.rows.get(key))!=staged:raise HTTPException(409,"已发送或版本变化")
                        r=json.loads(prior.execute("SELECT data FROM sync_objects WHERE key=?",(key,)).fetchone()[0])
                        cid=key[5:]
                        old=prior.execute("SELECT favorite,ignored,read_at,cloud_monitor FROM contents WHERE id=?",(cid,)).fetchone()
                        db.execute("UPDATE contents SET favorite=?,ignored=?,read_at=?,cloud_monitor=? WHERE id=?",(*old,cid))
                        if not prior.execute("SELECT 1 FROM sources WHERE id=?",("sync:"+r["id"],)).fetchone():
                            db.execute("DELETE FROM sources WHERE id=? AND content_id=?",("sync:"+r["id"],cid))
                        c.put(r)
                    db.execute("DELETE FROM restore_undo WHERE backup=?",(name,))
                    return {"undone":len(batch)}
