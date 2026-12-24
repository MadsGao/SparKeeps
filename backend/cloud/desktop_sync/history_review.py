"""An edit in the original library never resurrects an account tombstone."""
from contextlib import closing
import json,hashlib,sqlite3
from types import SimpleNamespace
from uuid import uuid4
from fastapi import HTTPException
from . import import_local
from .core import encode


def setup(db):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS history_redirect(original TEXT PRIMARY KEY,target TEXT UNIQUE)")
        db.execute("CREATE TABLE IF NOT EXISTS history_review(original TEXT PRIMARY KEY, payload TEXT)")


def redirect(db):
    return dict(db.execute("SELECT original,target FROM history_redirect"))


def display(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='history_review'").fetchone():return []
    return [json.loads(v) for v, in db.execute("SELECT payload FROM history_review ORDER BY original")]


def suspend_absent(db,source,rows):
    """Retain the disagreement and binding. A missing source is never a delete."""
    if not isinstance(source,import_local.FullSnapshot):
        return set()
    active={row["id"]:row["local"] for row in rows.values()}
    suspended=set()
    for issue in display(db):
        original=issue["original"]
        body=active.get(original)
        if body is not None and not (issue["kind"]=="item" and
                body.get("sourceOnly") and not issue["after"].get("sourceOnly")):
            continue
        suspended.add(original)
        if issue.get("unavailable"):continue
        issue.pop("round",None)
        issue.update(unavailable=True,version=str(uuid4()))
        db.execute("UPDATE history_review SET payload=? WHERE original=?",(encode(issue),original))
    return suspended


def remember(db,original,row,proposed,scope,counts):
    baseline=db.execute("SELECT body FROM history_seen WHERE k=?",("entity:"+original,)).fetchone()
    prior=json.loads(baseline[0]) if baseline else None
    if prior==proposed:
        db.execute("DELETE FROM history_review WHERE original=?",(original,))
        return
    if not row or row["local"] is not None or row["base"] is not None or row["flight"] or row["remote"] or row["error"] or row["rev"]=="0":
        # Dirty records stay in the normal conflict/outbox workflow.
        if baseline:counts["review"]+=1
        return
    result=dict(original=original,target=row["id"],rev=row["rev"],kind=row["kind"],before=prior,after=proposed)
    # Retain an observed round across retries, never reconstruct it from content.
    saved=db.execute("SELECT payload FROM history_review WHERE original=?",(original,)).fetchone()
    previous=json.loads(saved[0]) if saved else {}
    if previous.get("round") and all(previous.get(k)==v for k,v in result.items()):
        result["round"]=previous["round"]
    else:
        result["round"]=str(uuid4())
    result["version"]=hashlib.sha256(encode([scope,result]).encode()).hexdigest()
    db.execute("INSERT OR REPLACE INTO history_review VALUES(?,?)",(original,encode(result)))


def install(host,data):
    from . import history
    @host.router.post("/history/resolve")
    def decide(body:dict):
        with host.lock:
            p=host.require_profile()
            choice=body.get("choice")
            if p.account!=body.get("accountId") or choice not in ("keep","copy") or body.get("confirm") is not True:
                raise HTTPException(409,"请核对账户和选择")
            with closing(p.open()) as db:
                setup(db)
                me=p.api.me()
                scope=history.scope(p,data,me)
                bound=history.status(db)
                if not bound or bound[0]!=scope:raise HTTPException(409,"资料范围已改变")
                client=host.Desktop(db,p.account,p.library)
                client.pull(p.api,me["epoch"])
                path=data/"library.sqlite3"
                # Hold the source writer reservation through the account commit.
                # No source SQL writes. source_rows opens its own query-only reader.
                with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=1)) as guard,db:
                    try:
                        guard.execute("BEGIN IMMEDIATE")
                        db.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        raise HTTPException(409,"本机正在编辑，请稍后重新核对")
                    bound=history.status(db)
                    if not bound or bound[0]!=scope or scope!=history.scope(p,data,me):
                        raise HTTPException(409,"资料范围已改变")
                    source=import_local.source_rows(path)
                    _,_,rows=import_local.plan(p,SimpleNamespace(ids={},rows={}),source,me)
                    client.load()
                    issue=next((x for x in display(db) if x["version"]==body.get("version")),None)
                    if not issue or not issue.get("round"):raise HTTPException(409,"已处理或版本已改变")
                    original=issue["original"]
                    value=next((x for x in rows.values() if x["id"]==original),None)
                    r=client.rows.get(client.ids.get(issue["target"]))
                    baseline=db.execute("SELECT body FROM history_seen WHERE k=?",("entity:"+original,)).fetchone()
                    if (not value or value["local"]!=issue["after"] or not r or r["rev"]!=issue["rev"]
                        or r["local"] is not None or r["base"] is not None or r["remote"] or r["error"] or r["flight"]
                        or (json.loads(baseline[0]) if baseline else None)!=issue["before"]
                        or redirect(db).get(original,original)!=issue["target"]
                        or client.epoch!=me["epoch"] or scope!=history.scope(p,data,me)):
                        # Even a rejected decision observes the intervening revision.
                        # Retire the stale round before returning the conflict.
                        if value and r:
                            remember(db,original,r,value["local"],scope,{"review":0})
                        old=db.execute("SELECT payload FROM history_review WHERE original=?",(original,)).fetchone()
                        if old and json.loads(old[0])["version"]==issue["version"]:
                            issue.pop("round",None)
                            issue["version"]=str(uuid4())
                            db.execute("UPDATE history_review SET payload=? WHERE original=?",(encode(issue),original))
                        db.commit()
                        raise HTTPException(409,"请先同步并重新核对")
                    if choice=="copy":
                        if r["kind"] in ("card","item") and me["limit"] is not None and int(me["used"])>=int(me["limit"]):
                            raise HTTPException(409,"额度已满，本机修改仍保留")
                        parent=r["parent"]
                        if parent and not (client.rows.get(parent) or {}).get("local"):
                            raise HTTPException(409,"关联作品已删除，请保留本机修改")
                        new_id=str(uuid4())
                        fresh=client.new(("post" if r["kind"]=="item" else r["kind"])+":"+new_id,r["kind"],new_id,parent=parent)
                        fresh.update(local=value["local"].copy(),recent=value["recent"])
                        if r["kind"]=="item":fresh["local"].pop("feedId",None)
                        client.project(fresh)
                        client.put(fresh)
                        db.execute("INSERT OR REPLACE INTO history_redirect VALUES(?,?)",(original,new_id))
                    db.execute("INSERT OR REPLACE INTO history_seen VALUES(?,?)",("entity:"+original,encode(value["local"])))
                    db.execute("DELETE FROM history_review WHERE original=?",(original,))
                    state=json.loads(bound[1])
                    state["review"]=max(0,state.get("review",0)-1)
                    db.execute("UPDATE history_scope SET status=?",(encode(state),))
                host.dirty.set()
                return dict(saved=True,pending=choice=="copy")
