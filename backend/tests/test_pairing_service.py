"""Pairing contract under temporary HOME, without a listening port or Keychain."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import secrets
import shlex
import sys
import time

import pytest
from fastapi.testclient import TestClient
from lgk import agents, api, cli_pairing as service, cloud_host, db
from lgk.app import application

URL = "http://127.0.0.1:19661"
START = "/api/v1/cli/pairing"
PAIR = "/cli/v1/pair"


def local(host="127.0.0.1"):
    return TestClient(application, base_url=URL, client=(host, 38123))


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME",str(tmp_path))
    monkeypatch.setattr(db,"DATA",tmp_path/"data")
    monkeypatch.setattr(api,"SESSION","lgk_dev_19661")
    monkeypatch.setattr(cloud_host,"active",None)
    monkeypatch.setattr(cloud_host,"signed_in",None)
    monkeypatch.setattr(service,"_ticket",None)
    monkeypatch.setattr(service,"_issued",deque())
    monkeypatch.setattr(service,"_attempted",deque())
    monkeypatch.setattr(agents,"store_token",lambda *_: pytest.fail("desktop must not store token"))
    db.initialize()
    client = local()
    secret, expiry = secrets.token_hex(32), str(int(time.time()) + 1200)
    with db.connect(write=True) as conn:
        db.set_value(conn,"auth",dict(secret=secret))
    client.cookies.set(api.SESSION, expiry+"."+api.signature(secret,expiry))
    client.headers["Origin"] = URL
    return client


def start(client):
    response = client.post(START,json={})
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"pairing_id","instructions","expires_at"}
    assert "lgk_" not in data["instructions"]
    assert 0 < data["expires_at"]-time.time() <= 300
    args = shlex.split(data["instructions"].splitlines()[1])
    assert args[3:] == ["|",sys.executable,"-I","-B",str(db.ROOT/"cli/sparkeeps"),
                        "pair","--port","19661","--name","本机助手"]
    assert len(args[2]) == 43
    return data["pairing_id"], {"name":"本机助手","code":args[2]}


def test_concurrent_exchange_and_revoke(desktop):
    identity, body = start(desktop)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: local().post(PAIR,json=body), range(8)))
    assert sorted(r.status_code for r in results) == [200]+[401]*7
    success = next(r for r in results if r.status_code==200)
    assert success.headers["cache-control"] == "no-store"
    issued = success.json()
    assert set(issued)=={"agent_id","token"} and issued["agent_id"]==identity
    assert agents.read_token(identity)=={"token":None}
    token = issued["token"]
    assert set(json.loads(agents.find(token)["scopes"]))=={"read","cli_write","cli_refresh","cli_submit"}
    def call(command, **fields):
        return local().post("/cli/v1/run",json=dict(command=command,**fields),
                            headers={"Authorization":"Bearer "+token})
    assert call("ping").status_code == call("tasks").status_code == 200
    assert call("stats followers",platform="x").status_code==200
    assert call("idea",text="example").json()["data"]["confirm"]
    for command in ("process","document","analysis"):
        assert call(command).status_code == 403
    assert call("delete").status_code==400
    audit = desktop.get("/api/v1/agents")
    assert token not in audit.text and body["code"] not in audit.text
    assert {c["tool"] for c in audit.json()["calls"] if c["agent_id"]==identity} >= {"cli.pair.ok","cli.ping.ok"}
    assert desktop.delete("/api/v1/agents/"+identity).status_code == 200
    assert call("ping").status_code==401
    assert local().post(PAIR,json=body).status_code==401


def test_replacement_and_cancel(desktop):
    old, first = start(desktop)
    latest, second = start(desktop)
    assert local().post(PAIR,json=first).status_code == 401
    assert desktop.delete(START+"/"+old).is_success
    assert service._ticket.pairing_id == latest
    assert desktop.delete(START+"/"+latest).is_success
    assert local().post(PAIR,json=second).status_code == 401
    assert not db.rows("SELECT * FROM agents")


@pytest.mark.parametrize("event",["deadline","wall","logout","profile"])
def test_invalidation(desktop,monkeypatch,event):
    _, body = start(desktop)
    if event=="logout":
        assert desktop.post("/api/v1/cloud/logout",json={}).is_success
    elif event=="profile":
        monkeypatch.setattr(cloud_host,"active",object())
    else:
        service._ticket = replace(service._ticket, **{"deadline" if event=="deadline" else "expires_at":0})
    assert local().post(PAIR,json=body).status_code==401
    assert not db.rows("SELECT * FROM agents")


def test_boundaries(desktop):
    assert local().post(START,json={}).status_code==401
    for headers in ({"Origin":"https://invalid.example"},{"Sec-Fetch-Site":"cross-site"},
                    {"Authorization":"Bearer fake"},{"X-Forwarded-For":"127.0.0.1"}):
        assert desktop.post(START,json={},headers=headers).status_code==403
    assert desktop.post(START,json={"scopes":["submit"]}).status_code==422
    identity, body = start(desktop)
    assert local("192.0.2.1").post(PAIR,json=body).status_code==403
    for headers in ({"Origin":URL},{"Cookie":"test=1"},{"Authorization":"Bearer fake"},{"Sec-Fetch-Site":"same-origin"}):
        assert local().post(PAIR,json=body,headers=headers).status_code==403
    assert local().post(PAIR,json={**body,"scopes":["submit"]}).status_code==422
    assert local().post(PAIR,json=body).json()["agent_id"] == identity


def test_rate_limits(desktop):
    for _ in range(10):
        start(desktop)
    assert desktop.post(START,json={}).status_code==429
    for _ in range(20):
        assert local().post(PAIR,json=dict(code="invalid",name="test")).status_code==401
    assert local().post(PAIR,json=dict(code="invalid",name="test")).status_code==429


def test_default_writes_and_legacy_separation(desktop):
    from lgk import library, platforms
    legacy = "lgk_"+secrets.token_urlsafe(32)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES(?,?,?,?,?)",
                     ("old","legacy",agents.digest(legacy),db.pack(["read"]),time.time()))
        cid,_ = library.insert_content(conn,platforms.Content("x","123","","标题","作者","text"))
        db.set_value(conn,"x-profile",dict(user_id="123",identity="sample",fans=42,captured_at=100))
    _, body = start(desktop)
    key = local().post(PAIR,json=body).json()["token"]

    def call(command, token=key, **args):
        return local().post("/cli/v1/run",headers={"Authorization":"Bearer "+token},
                            json=dict(command=command,**args))

    def apply(command, **args):
        preview = call(command,**args).json()["data"]
        assert "confirm" in preview
        return call(command,confirm=preview["confirm"],**args).json()["data"]

    assert call("tasks",legacy).is_success
    assert call("favorite",legacy,id=cid).status_code==403
    assert call("stats followers",legacy,refresh=True,platform="x",account="123").status_code==403
    apply("favorite",id=cid)
    assert library.get(cid)["favorite"]
    idea = apply("idea",id=cid,text="note")["id"]
    apply("comment",id=idea,text="comment")
    apply("set-tags",id=idea,tags=["edited"])
    assert call("ideas",id=cid).json()["data"]["items"][0]["tags"]==["edited"]
    assert call("notes",id=cid).json()["data"]["items"][0]["text"]=="comment"
    job = apply("stats followers",refresh=True,platform="x",account="123")["job_id"]
    assert json.loads(db.one("SELECT payload FROM jobs WHERE id=?",(job,))["payload"])["cli_account"]=="123"
    assert json.loads(agents.find(legacy)["scopes"])==["read"]


def test_account_bound_agent(desktop,monkeypatch):
    profile = cloud_host.Profile(db.uid(),db.uid(),None,"demo@example.invalid",offline=True)
    profile.initialize()
    monkeypatch.setattr(cloud_host,"active",profile)
    monkeypatch.setattr(cloud_host,"signed_in",profile)
    monkeypatch.setattr(cloud_host,"capture",lambda _:None)
    desktop.headers["X-SparKeeps-Profile"]=cloud_host.scope()
    identity, body = start(desktop)
    result = local().post(PAIR,json=body).json()
    assert result["agent_id"]==identity
    assert not agents.find(result["token"])
    assert desktop.get("/api/v1/agents").json()["agents"][0]["id"]==identity
    headers = {"Authorization":"Bearer "+result["token"]}
    assert local().post("/cli/v1/run",headers=headers,json={"command":"ping"}).is_success
    monkeypatch.setattr(cloud_host,"active",None)
    assert local().post("/cli/v1/run",headers=headers,json={"command":"ping"}).status_code==401


def test_cli_submit_is_not_mcp_submit(desktop):
    from types import SimpleNamespace
    url = "https://www.douyin.com/video/372001"
    def paired():
        _, body = start(desktop)
        return local().post(PAIR,json=body).json()
    a,b = paired(),paired()
    def call(who, command="submit", **opts):
        return local().post("/cli/v1/run",headers={"Authorization":"Bearer "+who["token"]},
                            json=dict(command=command,**opts))
    def commit(who):
        key = call(who,text=url).json()["data"]["confirm"]
        response = call(who,text=url,confirm=key)
        assert response.is_success
        assert call(who,text=url,confirm=key).status_code==409
        return response.json()["data"]["job_id"]

    legacy = {}
    for name, scopes in (("old",["read","cli_write","cli_refresh"]),("explicit",["submit"])):
        token = "lgk_"+secrets.token_urlsafe(32)
        with db.connect(write=True) as conn:
            conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES(?,?,?,?,?)",
                         (name,name,agents.digest(token),db.pack(scopes),time.time()))
        legacy[name] = {"token":token}
    assert desktop.post("/api/v1/agents",json={"name":"manual","scopes":["cli_submit"]}).status_code==422
    assert call(legacy["old"],text=url).status_code==403
    assert call(legacy["old"],"receipt",id="test").status_code==403
    assert call(a,text="file:///private").status_code==422
    assert call(a,text=url,ids=["1","2"]).status_code==400
    key = call(a,text=url).json()["data"]["confirm"]
    assert call(a,text=url+"5",confirm=key).status_code==409
    assert not db.rows("SELECT id FROM contents")
    first = commit(a)
    assert first==commit(a)
    second = commit(b)
    assert first!=second and call(b,"receipt",id=first).status_code==422
    assert call(a,"receipt",id=second).status_code==422
    assert call(a,"receipt",id=first).json()["data"]["state"]=="queued"
    old_receipt = commit(legacy["explicit"])
    assert call(legacy["explicit"],"receipt",id=old_receipt).is_success
    assert len(db.rows("SELECT id FROM contents"))==len(db.rows("SELECT id FROM jobs WHERE kind='submit'"))==1
    context=SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(
        headers={"authorization":"Bearer "+a["token"]})))
    for mode in ("direct","browser"):
        with pytest.raises(ValueError,match="权限"):
            agents.submit_content(url,context,capture_mode=mode)
    with pytest.raises(ValueError,match="权限"):
        agents.get_job_status(first,context)
    pending = call(a,text=url+"2").json()["data"]["confirm"]
    assert desktop.delete("/api/v1/agents/"+a["agent_id"]).is_success
    assert call(a,text=url+"2",confirm=pending).status_code==401
    assert call(a,"receipt",id=first).status_code==401
    assert call(b,"receipt",id=second).is_success
    assert len(db.rows("SELECT id FROM contents"))==1
