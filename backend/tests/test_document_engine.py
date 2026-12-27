"""Synthetic desktop accounts only. No provider, keychain, server or live login."""
import asyncio
import json
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from lgk import agents, api, cloud_host, db, jobs, library, llm, metrics, model_cli, platforms, work_ai
from lgk.app import app
from lgk.cli_followers import followers


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(cloud_host, "active", None)
    monkeypatch.setattr(cloud_host, "capture", lambda conn: None)
    monkeypatch.setattr(agents, "store_token", lambda *args: None)
    db.initialize()


def test_opt_in_and_dedupe():
    def add(key):
        with db.connect(write=True) as conn:
            cid, _ = library.insert_content(conn, platforms.Content("x", key, "", "", "", "video"))
        library.store_transcript(cid, "mock", None, [{"start":0,"end":1,"text":"Morning ferry"}])
        return cid

    old = add("old")
    assert not any(api.auto_documents().values())
    api.set_auto_documents(api.AutoDocuments(edited=True, overview=True, translation=True))
    new = add("new")
    with db.connect(write=True) as conn:
        for cid in (old, new, new):
            work_ai.enqueue_automatic(conn, cid)
    rows = db.rows("SELECT id,payload FROM jobs WHERE kind='work_document'")
    assert sorted(json.loads(r["payload"])["task"] for r in rows) == ["edited","overview","translation"]
    for row in rows:
        payload = json.loads(row["payload"])
        assert payload["id"] == new
        assert api.generate_work_document(new, api.WorkDocument(task=payload["task"]))["job_id"] == row["id"]
    api.set_auto_documents(api.AutoDocuments(edited=False, overview=False, translation=False))
    assert asyncio.run(work_ai.generate(row["id"], payload))["skipped"]


def test_detect_is_not_connect(monkeypatch):
    monkeypatch.setattr(model_cli, "binary", lambda name: "/mock")
    assert not any(x["ready"] for x in model_cli.engines())
    async def success(*args):
        return "mock", "ok"
    monkeypatch.setattr(model_cli, "codex", success)
    assert asyncio.run(api.test_engine("codex", api.EngineTest()))["ready"]
    async def fail(*args):
        raise jobs.JobError("CLI_MISSING", "offline")
    monkeypatch.setattr(model_cli, "codex", fail)
    monkeypatch.setattr(llm, "request", lambda *a: pytest.fail("unexpected API"))
    api.set_model_route("analysis", api.ModelRoute(source="codex"))
    with pytest.raises(jobs.JobError, match="offline"):
        asyncio.run(llm.complete("analysis", "", ""))
    assert not any(x["ready"] for x in model_cli.engines())


def test_cli_boundaries(monkeypatch):
    client = TestClient(app)
    status, run = "/api/v1/cli/status", "/cli/v1/run"
    assert client.get(status).status_code == 401
    secret, expiry = "ab"*32, str(int(time.time())+300)
    with db.connect(write=True) as conn:
        db.set_value(conn,"auth",{"secret":secret})
    client.cookies.set(api.SESSION, expiry+"."+api.signature(secret,expiry))
    assert client.get(status).status_code == 200
    assert client.post(run,json={"command":"tasks"}).status_code == 401
    legacy = agents.issue("legacy",["submit","read"])
    headers = {"Authorization":"Bearer "+legacy["token"]}
    def call(**data):
        return client.post(run,json=data,headers=headers).status_code
    assert call(command="tasks") == 200
    assert call(command="stats followers",refresh=True) == 403
    assert call(command="process",id="1") == 403
    assert call(command="favorite",id="1") == 403
    assert json.loads(agents.find(legacy["token"])["scopes"]) == ["submit","read"]
    profile = cloud_host.Profile(str(uuid4()),str(uuid4()),None,"demo@example.invalid",offline=True)
    profile.initialize()
    monkeypatch.setattr(cloud_host,"active",profile)
    assert call(command="tasks") == 401


def test_failed_refresh(monkeypatch):
    with db.connect(write=True) as conn:
        for owner, fans, stamp in [("a",10,1),("b",12,2),("a",14,3)]:
            db.set_value(conn,"x-profile",dict(identity=owner,user_id=owner,fans=fans,captured_at=stamp))
    previous = db.setting("x-profile")
    monkeypatch.setattr(platforms,"x_api_token",lambda:"mock")
    async def fail(*args):
        raise jobs.JobError("OFFLINE","offline")
    monkeypatch.setattr(metrics,"x_profile",fail)
    with pytest.raises(jobs.JobError):
        asyncio.run(metrics.refresh("mock",{"platform":"x"}))
    assert db.setting("x-profile") == previous
    assert [p["followers"] for p in followers("x",history=True)[0]["history"]] == [14,10]


def test_cli_refresh_rechecks_binding(monkeypatch):
    from lgk import cli_followers
    agent = agents.issue("refresh", ["read","cli_refresh"])
    def switch(owner):
        with db.connect(write=True) as conn:
            db.set_value(conn,"x-profile",dict(identity=owner,user_id=owner,fans=10,captured_at=1))
    switch("a")
    jid = cli_followers.enqueue_refresh("x", "a", agent["id"])
    payload = json.loads(db.one("SELECT payload FROM jobs WHERE id=?", (jid,))["payload"])
    monkeypatch.setattr(platforms,"x_api_token",lambda:"mock")
    async def change_during_fetch(*args):
        switch("b")
        return dict(identity="a",user_id="a",fans=55)
    monkeypatch.setattr(metrics,"x_profile",change_during_fetch)
    for data in (payload, payload, {k:v for k,v in payload.items() if k!="cli_account"}):
        with pytest.raises(jobs.JobError) as error:
            asyncio.run(metrics.refresh(jid,data))
        assert error.value.code == "ACCOUNT_CHANGED"
    assert db.setting("x-profile")["user_id"] == "b"
    assert not db.one("SELECT 1 FROM cli_followers WHERE followers=55")


def test_ordinary_metrics_refresh(monkeypatch):
    async def regular(platform, days):
        assert (platform, days) == ("douyin",7)
        return dict(identity="one",name="demo",posts=1,metric="views",value=42,period_start="2026-01-01",
                    period_end="2026-01-07",coverage="complete",fans=17)
    monkeypatch.setattr(metrics,"browser_metrics",regular)
    payload = {"platform":"douyin","days":7}
    jid = jobs.submit("metrics",payload)
    assert asyncio.run(metrics.refresh(jid,payload))["identity"] == "one"
    assert db.setting("metrics:douyin:one:7")["value"] == 42
    assert followers("douyin")[0]["followers"] == 17


def test_real_queue_document_purposes_and_protection(monkeypatch):
    api.set_auto_documents(api.AutoDocuments(edited=True, overview=True, translation=True))
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("x","1","","","","video"))
    library.store_transcript(cid, "mock", None, [{"start":0,"end":1,"text":"Morning ferry"}])
    asyncio.run(library.process("mock", {"id":cid}))
    calls = []
    async def streamed(purpose, instruction, data, update):
        calls.append(purpose)
        if purpose == "analysis":
            return "mock", db.pack({"summary":"渡轮","points":[dict(index=0,text="早班",quote="Morning")]})
        return "mock", db.pack({"paragraphs":[dict(first=0,last=0,text="Morning ferry")]})
    async def plain(purpose, instruction, data):
        calls.append(purpose)
        return "mock", db.pack({"segments":[dict(index=0,text="早班渡轮")]})
    monkeypatch.setattr(llm,"complete_stream",streamed)
    monkeypatch.setattr(llm,"complete",plain)
    while row := jobs.claim(["work_document"]):
        asyncio.run(jobs._execute({"work_document":work_ai.generate},row))
        assert db.one("SELECT state FROM jobs WHERE id=?", (row["id"],))["state"] == "done"
    assert sorted(calls) == ["analysis","polish","polish"]
    full = library.full(cid)
    assert full["work_ai"]["documents"]["translation"][0]["text"] == "早班渡轮"
    assert not full["polished"]
    with db.connect(write=True) as conn:
        library.save_idea(conn,cid,"note","早班",dict(fragments=[dict(source="translation:0",text="早班")]))
        conn.execute("INSERT INTO work_ai_documents VALUES(?,?,'edited_zh','[]','mock')",
                     (cid,full["work_ai"]["version"]))
    for task in ("translation","edited"):
        jid = api.generate_work_document(cid,api.WorkDocument(task=task,refresh=True))["job_id"]
        payload = json.loads(db.one("SELECT payload FROM jobs WHERE id=?", (jid,))["payload"])
        with pytest.raises(jobs.JobError) as error:
            asyncio.run(work_ai.generate(jid,payload))
        assert error.value.code == "DOCUMENT_PROTECTED"
    assert len(calls) == 3
    assert db.one("SELECT text FROM ideas WHERE content_id=?", (cid,))["text"] == "note"


def test_install_route_rejects_valid_agent_even_with_session(tmp_path, monkeypatch):
    from lgk import cli_bridge
    from lgk.app import application
    url = "http://127.0.0.1:19661"
    endpoint = "/api/v1/cli/install"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LGK_DESKTOP_BUILD", "fixture")
    monkeypatch.setattr(cloud_host, "signed_in", None)
    client = TestClient(application, base_url=url, client=("127.0.0.1", 43000))
    client.headers["Origin"] = url
    secret, expiry = "ac"*32, str(int(time.time())+300)
    with db.connect(write=True) as conn:
        db.set_value(conn, "auth", {"secret":secret})
    client.cookies.set(api.SESSION, expiry+"."+api.signature(secret,expiry))
    issued = client.post("/api/v1/agents", json={"name":"agent","scopes":sorted(set(cli_bridge.SCOPES.values()))})
    assert issued.status_code == 200
    bearer = {"Authorization":"Bearer "+issued.json()["token"]}
    assert agents.find(issued.json()["token"])
    assert client.post(endpoint, json={"target":"cli"}, headers=bearer).status_code == 403
    assert client.post(endpoint, json={"target":"skill"}, headers={"Origin":"https://example.invalid"}).status_code == 403
    assert client.get(endpoint).status_code == 405
    client.cookies.clear()
    assert client.post(endpoint, json={"target":"cli"}, headers=bearer).status_code == 401
    assert not (tmp_path/".local/bin/sparkeeps").exists()
    assert not (tmp_path/".agents/skills/sparkeeps/SKILL.md").exists()
