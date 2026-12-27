import json
import os
from pathlib import Path
import subprocess

import pytest
from fastapi.testclient import TestClient
from lgk import agents, cli_bridge, cloud_host, db, library, platforms
from lgk.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(cloud_host,"active",None)
    monkeypatch.setattr(cloud_host,"signed_in",None)
    monkeypatch.setattr(cli_bridge,"_pending",{})
    monkeypatch.setenv("HOME",str(tmp_path))
    with db.connect() as c:
        db.migrate(c)
        for token, scopes in [("lgk_read",["read"]),("lgk_all",sorted(set(cli_bridge.SCOPES.values())))]:
            c.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES(?,?,?,?,1)",
                      (token[4:],"test",agents.digest(token),db.pack(scopes)))
        c.commit()
    # No lifespan, job workers, keychain or listening port.
    return TestClient(app)


def call(client, command, token="lgk_all", status=200, **kw):
    r=client.post("/cli/v1/run",json=dict(command=command,**kw),headers={"Authorization":"Bearer "+token})
    assert r.status_code==status,(command,r.text)
    assert token not in r.text
    return r.json().get("data")


def apply(client, cmd, **kw):
    preview=call(client,cmd,**kw)
    return call(client,cmd,confirm=preview["confirm"],**kw)


def test_history(client):
    platforms.record_account("douyin","owner","ok","one")
    with db.connect(write=True) as c:
        c.execute("INSERT INTO settings VALUES(?,?)",("metrics:douyin:one:7",db.pack(dict(identity="one",fans=0,captured_at=1))))
        for n,t in [(10,2),(7,3),(None,4),(-1,5)]:
            db.set_value(c,"metrics:douyin:one:7",dict(identity="one",fans=n,captured_at=t))
    args=dict(platform="douyin",account="one")
    row=call(client,"stats followers",history=True,limit=2,**args)["items"][0]
    assert (row["followers"],row["captured_at"],row["growth"],row["history_next"])==(7,3,-3,2)
    assert row["history"][1]["growth"]==10
    call(client,"stats followers",token="lgk_read",status=403,refresh=True,**args)
    call(client,"stats followers",status=422,refresh=True,platform="douyin",account="two")
    job=apply(client,"stats followers",refresh=True,**args)["job_id"]
    assert call(client,"tasks",id=job)["items"][0]["state"]=="queued"
    with db.connect(write=True) as c:
        c.execute("UPDATE jobs SET state='failed' WHERE id=?",(job,))
    assert call(client,"stats followers",**args)["items"][0]["followers"]==7
    platforms.record_account("douyin","owner","ok","two")
    assert call(client,"stats followers",**args)["items"]==[]
    assert call(client,"stats followers",platform="douyin")["items"][0]["followers"] is None


def test_x(client):
    with db.connect(write=True) as c:
        for uid,count in (("a",9),("b",None)):
            db.set_value(c,"x-profile",dict(identity="name",user_id=uid,fans=count,captured_at=123))
    x=call(client,"stats followers",platform="x")["items"][0]
    assert x["account"]=="b" and x["followers"] is None


def test_access(client,tmp_path,monkeypatch):
    assert client.get("/api/v1/cli/status").status_code==401
    assert client.post("/cli/v1/run",json={"command":"ping"}).status_code==401
    assert client.post("/cli/v1/run",json={"command":"ping"},headers={"origin":"http://testserver","Authorization":"Bearer lgk_all"}).status_code==403
    call(client,"ping",token="lgk_wrong",status=401)
    call(client,"delete",status=400)
    for command in cli_bridge.MUTATIONS-{"refresh"}:
        call(client,command,token="lgk_read",status=403,text="private")
    assert "private" not in db.pack(db.rows("SELECT * FROM agent_calls"))
    with db.connect(write=True) as c:
        c.execute("UPDATE agents SET revoked=1 WHERE id='read'")
    call(client,"ping",token="lgk_read",status=401)
    from types import SimpleNamespace
    profile=SimpleNamespace(path=tmp_path/"other.db")
    monkeypatch.setattr(cloud_host,"active",profile)
    token=cloud_host.current.set(profile)
    try:
        with db.connect() as c:
            db.migrate(c)
    finally:
        cloud_host.current.reset(token)
    call(client,"ping",status=401)


def test_content(client):
    with db.connect(write=True) as c:
        ids=[library.insert_content(c,platforms.Content("douyin",str(i),"https://www.douyin.com/video/"+str(i),"标题","作者","text"))[0] for i in (1,2)]
    key=call(client,"favorite",ids=ids)["confirm"]
    assert not library.get(ids[0])["favorite"]
    call(client,"favorite",ids=ids[::-1],confirm=key,status=409)
    apply(client,"favorite",ids=ids)
    assert library.get(ids[1])["favorite"]
    cid=ids[0]
    idea=apply(client,"idea",id=cid,text="我的观点",tags=["A"])["id"]
    apply(client,"comment",id=idea,text="笔记")
    apply(client,"set-tags",id=idea,tags=["B"])
    apply(client,"highlight",id=cid,text="标注",quote="引用")
    assert call(client,"notes",id=cid)["items"][0]["text"]=="笔记"
    assert call(client,"ideas",id=cid)["items"][0]["tags"]==["B"]
    assert call(client,"highlights",id=cid)["items"][0]["quote"]=="引用"
    assert call(client,"search",query="观点")["items"]
    analysis=apply(client,"analysis",id=cid,text="分析",suggest=True)
    assert call(client,"approval",id=analysis["approval_id"])["state"]=="pending"
    for cmd in ("content","transcript","summary"):
        assert call(client,cmd,id=cid)["title"]=="标题"
    for cmd in ("tags","saved","works","creators","tasks"):
        assert len(call(client,cmd,limit=1)["items"])<=1
    assert call(client,"tags",limit=1)["next_offset"]==1
    assert call(client,"overview")
    assert apply(client,"process",ids=ids)["items"][0]["job_id"]


def test_confirm(client,monkeypatch):
    args=dict(text="test")
    key=call(client,"tag",**args)["confirm"]
    call(client,"tag",confirm=key,**args)
    call(client,"tag",confirm=key,status=409,**args)
    key=call(client,"tag",**args)["confirm"]
    monkeypatch.setitem(cli_bridge._pending,key,(0,None))
    call(client,"tag",confirm=key,status=409,**args)


def test_install(client,tmp_path):
    root=Path(__file__).resolve().parents[2]
    subprocess.run([root/"cli/install.sh"],check=True)
    assert cli_bridge.status()["installed"] and cli_bridge.status()["skill_installed"]
    assert subprocess.run([root/"cli/install.sh"]).returncode!=0
    r=subprocess.run([tmp_path/".local/bin/sparkeeps","stats","followers"],input="",text=True,capture_output=True,
                     env={"HOME":str(tmp_path),"PATH":os.environ["PATH"]})
    assert json.loads(r.stdout)["error"]=="TOKEN_FD_REQUIRED"


@pytest.mark.parametrize("case",["before","during","missing","mismatch","failed","empty",
                                 "profile_before","profile_during","revoked","normal"])
def test_bound_refresh(client,case,monkeypatch):
    import asyncio
    from lgk import metrics,jobs
    platforms.record_account("douyin","owner","ok","old")
    key="metrics:douyin:old:7"
    with db.connect(write=True) as c:
        db.set_value(c,key,dict(identity="old",fans=75,captured_at=100))
    job=apply(client,"stats followers",refresh=True,platform="douyin",account="old")["job_id"]
    payload=json.loads(db.one("SELECT payload FROM jobs WHERE id=?",(job,))["payload"])
    initial=db.setting(key)
    calls=[]
    async def read(*args,**kw):
        calls.append(1)
        if case=="during":
            platforms.record_account("douyin","owner","ok","new")
        if case=="profile_during":
            monkeypatch.setattr(cloud_host,"active",object())
        if case=="failed":
            raise jobs.JobError("METRICS_UNAVAILABLE","offline")
        return {"identity":{"mismatch":"new","missing":None}.get(case,"old"),
                "fans":None if case=="empty" else 78}
    monkeypatch.setattr(metrics,"browser_metrics",read)
    if case=="before":
        platforms.record_account("douyin","owner","ok","new")
    if case=="profile_before":
        monkeypatch.setattr(cloud_host,"active",object())
    if case=="revoked":
        with db.connect(write=True) as c:
            c.execute("UPDATE agents SET revoked=1")
    if case=="normal":
        asyncio.run(metrics.refresh(job,payload))
        result=call(client,"stats followers",platform="douyin")["items"][0]
        assert result["followers"]==78 and result["growth"]==3
    else:
        with pytest.raises(jobs.JobError):
            asyncio.run(metrics.refresh(job,payload))
    assert len(calls)==(0 if case in ("before","profile_before","revoked") else 1)
    assert db.setting(key)==initial and db.setting("metrics:douyin:new:7") is None
    rows=db.rows("SELECT account,followers FROM cli_followers ORDER BY captured")
    assert [r["followers"] for r in rows]==([75,78] if case=="normal" else [75])
    assert {r["account"] for r in rows}=={"old"}


def test_cli_transport(client,monkeypatch,tmp_path,capsys):
    import http.client, io, runpy, sys
    subprocess.run([Path(__file__).resolve().parents[2]/"cli/install.sh"],check=True)
    class Local:
        def __init__(self,host,port,timeout):
            assert (host,port)==("127.0.0.1",19661)
        def request(self,method,path,data,headers):
            assert method=="POST" and path=="/cli/v1/run"
            self.r=client.post(path,content=data,headers=headers)
        def getresponse(self):
            return io.BytesIO(self.r.content)
        def close(self):
            pass
    monkeypatch.setattr(http.client,"HTTPConnection",Local)
    fd,w=os.pipe()
    os.write(w,b"lgk_read\n")
    os.close(w)
    with os.fdopen(fd,"rb"):
        monkeypatch.setattr(sys,"argv",["sparkeeps","stats","followers","--platform","x","--port","19661","--token-fd",str(fd)])
        with pytest.raises(SystemExit) as exc:
            runpy.run_path(str(tmp_path/".local/bin/sparkeeps"),run_name="__main__")
        assert exc.value.code==0
    output=capsys.readouterr().out
    assert "lgk_read" not in output and json.loads(output)["data"]["items"][0]["platform"]=="x"


def test_submit_and_document(client):
    result=apply(client,"submit",text="https://www.douyin.com/video/123456789")
    receipt=call(client,"receipt",id=result["job_id"])
    assert receipt["state"]=="queued"
    with db.connect(write=True) as c:
        cid=library.insert_content(c,platforms.Content("douyin","abc","https://www.douyin.com/video/123","标题","作者","text",body="原稿文字"))[0]
    assert apply(client,"document",id=cid,text="overview")["job_id"]
    from lgk import work_ai
    version=work_ai.version_of(*work_ai.current_source(cid))
    with db.connect(write=True) as c:
        c.execute("INSERT INTO analyses VALUES(?,?,?,?,?,?,?,?)",
                  ("test",cid,"model",None,"model",db.pack(dict(version=version,summary="摘要",points=[])),"full",1))
    assert call(client,"summary",id=cid)["overview"]["summary"]=="摘要"


@pytest.mark.parametrize("platform",sorted(platforms.NAMES))
def test_platform_samples(client,monkeypatch,platform):
    import asyncio
    from lgk import metrics
    if platform=="x":
        monkeypatch.setattr(platforms,"x_api_token",lambda:"fake")
        with db.connect(write=True) as c:
            db.set_value(c,"x-profile",dict(identity="owner",user_id="123",fans=19,captured_at=1))
    else:
        platforms.record_account(platform,"owner","ok","123")
        with db.connect(write=True) as c:
            for days,stamp in [(7,1),(30,2)]:
                db.set_value(c,f"metrics:{platform}:123:{days}",dict(identity="123",fans=17+stamp,captured_at=stamp))
    async def collect(*args,**kw):
        return dict(identity="owner" if platform=="x" else "123", user_id="123", fans=20)
    for name in ("youtube_metrics","browser_metrics","x_profile"):
        monkeypatch.setattr(metrics,name,collect)
    args=dict(platform=platform,account="123")
    job=apply(client,"stats followers",refresh=True,**args)["job_id"]
    payload=json.loads(db.one("SELECT payload FROM jobs WHERE id=?",(job,))["payload"])
    asyncio.run(metrics.refresh(job,payload))
    row=call(client,"stats followers",history=True,**args)["items"][0]
    assert row["followers"]==20 and row["growth"]==1 and row["captured_at"]>2
    assert row["history"][1]["followers"]==19
