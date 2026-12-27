"""Per-device scheduling preferences and explicit account edits."""
from contextlib import closing
from base64 import b64decode,b64encode
from uuid import UUID
import httpx,json,re
from fastapi import HTTPException
from .core import Rejected
from . import assets,history,schedule


def setup(db, *, initial=False):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS profile_options(id INTEGER PRIMARY KEY, automatic INTEGER, success INTEGER)")
        db.execute("INSERT OR IGNORE INTO profile_options VALUES(1,1,NULL)")
        schedule.setup(db, initial=initial)


def automatic(p):
    with closing(p.open()) as db:
        return bool(db.execute("SELECT automatic FROM profile_options WHERE id=1").fetchone()[0])


def finished(db,pending):
    bound=history.status(db)
    from .light import incomplete
    if incomplete(db,None) or pending or (bound and any(json.loads(bound[1]).values())):return False
    if db.execute("SELECT 1 FROM light_docs WHERE pending IS NOT NULL UNION ALL SELECT 1 FROM asset_docs WHERE pending IS NOT NULL").fetchone():return False
    with db:db.execute("UPDATE profile_options SET success=? WHERE id=1",(int(schedule.now()*1000),))
    return True


def describe(p,db,items):
    auto,last=db.execute("SELECT automatic,success FROM profile_options WHERE id=1").fetchone()
    photo=db.execute("SELECT rev,digest FROM asset_docs WHERE k=?",("accountAvatar:"+p.account,)).fetchone()
    creators={k.split(':')[1] for k, in db.execute("SELECT k FROM light_docs WHERE k LIKE 'creator:%' AND coalesce(pending,body,'null')!='null'")}
    from uuid import uuid5
    creators.update(str(uuid5(UUID(p.library),"stage5-import:"+p.account+":creator:"+cid)) for cid, in db.execute("SELECT id FROM creators"))
    return dict(**schedule.describe(db),automatic=bool(auto),lastSuccess=last,photoRev=photo[0] if photo else "0",
        digest=photo[1] if photo else None,
        legacy=any(r["kind"]=="item" and r["local"] and not r["local"].get("sourceOnly") and "favorite" not in r["local"] and r["rev"]=="1" for r in items),
        stats=[db.execute("SELECT count(*) FROM contents WHERE cloud_member").fetchone()[0],
               db.execute("SELECT count(*) FROM ideas WHERE deleted IS NULL AND kind='idea'").fetchone()[0],len(creators)])


def install(host):
    @host.router.post("/automatic")
    def switch(body:dict):
        with host.lock:
            p=host.require_profile()
            if p.account!=body.get("accountId") or type(body.get("enabled"))!=bool:raise HTTPException(409)
            at = body.get("time")
            if "time" in body and (not isinstance(at, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at)):
                raise HTTPException(422, "请输入有效的小时和分钟")
            with closing(p.open()) as db:
                schedule.configure(db, body["enabled"], at)
                return schedule.describe(db)

    @host.router.post("/profile")
    def edit(body:dict):
        with host.lock:
            p=host.require_profile()
            if p.account!=body.get("accountId"):raise HTTPException(409)
            try:
                kind=body["kind"]
                if kind=="profile":
                    payload=dict(nickname=body["nickname"].strip())
                    route="light"
                elif kind=="accountAvatar":
                    from .codec import encode_asset
                    if len(body["data"])>150000:raise ValueError()
                    clean=encode_asset(b64decode(body["data"],validate=True),kind)
                    payload=dict(explicit=True,data=b64encode(clean).decode())
                    route="assets"
                else:raise ValueError()
                me=p.api.me()
                if me["accountId"]!=p.account or me["libraryIds"][0]!=p.library:raise ValueError()
                req=dict(kind=kind,lib=p.library,id=p.account,epoch=me["epoch"],base=body["base"],
                         op=str(UUID(body["op"])),body=payload)
                result=p.api.request("POST",route,json=req)
                if route=="assets":
                    with closing(p.open()) as db:
                        client=host.Desktop(db,p.account,p.library)
                        assets.pull(client,p.api)
                p.api.me()
                return result
            except (Rejected,ValueError,KeyError,TypeError,AttributeError,httpx.HTTPError):
                raise HTTPException(409,"保存未确认，请同步后核对") from None
