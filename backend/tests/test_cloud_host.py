"""Offline checks. Never access the real Keychain or network."""
import asyncio
import json
from contextlib import closing
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from lgk import app, cloud_host as host, db, jobs


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(jobs, "_executing", set())
    monkeypatch.setattr(jobs, "_claims_in_progress", 0)
    monkeypatch.setattr(jobs, "_writers", 0)
    monkeypatch.setattr(jobs, "_update_pause_until", 0)
    monkeypatch.setattr(host, "active", None)
    monkeypatch.setattr(host, "signed_in", None)
    store = {}

    class Vault:
        def set_password(self, service, key, value):
            store[key] = value

        def get_password(self, service, key):
            return store.get(key)

        def delete_password(self, service, key):
            store.pop(key, None)

    monkeypatch.setattr(host, "vault", Vault)
    account, library = str(uuid4()), str(uuid4())
    calls = []

    def offline(req):
        assert str(req.url).startswith("https://sparkeeps.com/v1/")
        calls.append(req.url.path)
        if req.url.path.endswith("/me"):
            return httpx.Response(200, json=dict(accountId=account, libraryIds=[library]))
        if req.url.path.endswith("/login"):
            return httpx.Response(200, json=dict(token="synthetic"))
        return httpx.Response(204, headers={"x-local-code": "123456"})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request",
                        lambda self, request: offline(request))
    db.initialize()
    c = TestClient(app.app)
    c.post("/api/v1/session", json={"password": "synthetic"}).raise_for_status()
    yield c, store, calls
    if host.signed_in:
        host.logout()


def test_login_is_separate_from_sync(desktop, monkeypatch):
    c, store, calls = desktop
    monkeypatch.setenv("LGK_CLOUD_LOCAL_PORT", "1")
    monkeypatch.setenv("LGK_CLOUD_TEST_INBOX", "1")
    email = "test@example.invalid"
    path = "/api/v1/cloud/"
    assert c.post(path+"code", json=dict(email=email)).json() == {"accepted": True}
    login = c.post(path+"login", json=dict(email=email, password="synthetic")).json()
    assert "token" not in login and not host.active and not host.signed_in.path.exists()
    assert not json.loads(next(iter(store.values())))["enabled"]
    assert calls == ["/v1/auth/code", "/v1/auth/login", "/v1/me"]
    stale = host.scope()
    c.headers["X-SparKeeps-Profile"] = stale
    c.post(path+"enable", json=dict(accountId=login["accountId"], confirm=True)).raise_for_status()
    assert host.active.path.exists()
    assert c.post("/api/v1/ideas", json=dict(text="stale")).status_code == 409
    c.headers["X-SparKeeps-Profile"] = host.scope()
    assert c.get(path+"session").json()["pending"] == 0
    assert c.post(path+"logout", json={}).json() == dict(revoked=True, cleared=True)
    assert calls[-1] == "/v1/auth/logout" and not store and not host.marker().exists()


def test_job_ownership_and_restart(desktop):
    host.login(host.Login(email="test@example.invalid", password="synthetic"))
    host.enable(host.Enable(accountId=host.signed_in.account, confirm=True))
    profile = host.active

    async def exercise():
        token = host.current.set(profile)
        try:
            assert db.profile_data().is_dir() and db.profile_data() != db.DATA
            assert profile.account in db.credential_key("youtube")
            for kind in ("submit", "process", "local"):
                await asyncio.to_thread(jobs.submit, kind, {"id": db.uid()})
                assert (await asyncio.to_thread(jobs.claim, [kind]))["state"] == "running"
            await asyncio.to_thread(jobs.reset_interrupted)
            assert db.one("SELECT count(*) n FROM jobs WHERE state='queued'")["n"] == 3
            host.logout()
            with pytest.raises(HTTPException):
                await asyncio.to_thread(jobs.submit, "local", {})
        finally:
            host.current.reset(token)

    asyncio.run(exercise())
    assert not db.rows("SELECT * FROM jobs")
    with closing(profile.open()) as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 3


def test_restart_across_profiles_and_logout(desktop, monkeypatch):
    c, _, _ = desktop
    monkeypatch.setattr(jobs, "_claimed_paths", set())
    path = "/api/v1/desktop/"

    def prepare():
        response = c.post(path + "prepare-restart", headers={"X-SparKeeps-Profile": host.scope()})
        response.raise_for_status()
        return response.json()

    jobs.submit("local", {})
    assert jobs.claim(["local"])
    host.login(host.Login(email="test@example.invalid", password="synthetic"))
    host.enable(host.Enable(accountId=host.signed_in.account, confirm=True))
    first = host.active
    assert not prepare()["ready"]
    token = host.current.set(first)
    try:
        jobs.submit("local", {})
        assert jobs.claim(["local"])
    finally:
        host.current.reset(token)
    assert not prepare()["ready"]  # both pools running
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='done'")
    assert not prepare()["ready"]  # only cloud running
    host.logout()
    assert not prepare()["ready"]
    second = host.Profile(str(uuid4()), str(uuid4()), None, "other@example.invalid")
    second.initialize()
    monkeypatch.setattr(host, "active", second)
    monkeypatch.setattr(host, "signed_in", second)
    assert not prepare()["ready"]
    with closing(first.open()) as conn, conn:
        conn.execute("UPDATE jobs SET state='done'")
    reservation = prepare()
    assert reservation["ready"]
    jobs.submit("local", {})
    assert not jobs.claim(["local"])
    token = host.current.set(second)
    try:
        jobs.submit("local", {})
        assert not jobs.claim(["local"])
    finally:
        host.current.reset(token)
    assert not jobs.cancel_desktop_restart("stale")
    assert not jobs.claim(["local"])
    response = c.post(path + "cancel-restart", params={"ticket": reservation["ticket"]},
                      headers={"X-SparKeeps-Profile": host.scope()})
    assert response.json()["cancelled"]
    assert jobs.claim(["local"])
    host.active = host.signed_in = None


def test_restart_during_claim_and_expiry(desktop, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    entered, release = Event(), Event()
    original = jobs._claim

    def delayed(kinds):
        entered.set()
        assert release.wait(5)
        return original(kinds)

    monkeypatch.setattr(jobs, "_claim", delayed)
    jobs.submit("local", {})
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(jobs.claim, ["local"])
        assert entered.wait(5)
        try:
            assert not jobs.prepare_desktop_restart()
        finally:
            release.set()
        assert future.result()
    assert not jobs.prepare_desktop_restart()
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='done'")
    ticket = jobs.reserve_desktop_restart()
    assert ticket
    jobs.submit("local", {})
    assert not jobs.claim(["local"])
    jobs._update_pause_until = 0
    assert jobs.claim(["local"])
    assert jobs.cancel_desktop_restart(ticket)


@pytest.mark.parametrize("switch", [False, True])
def test_profile_pool_drains_before_restart(desktop, monkeypatch, switch):
    """Real worker pool, delayed fake paid reply, live thread and subprocess."""
    from threading import Event
    import sys
    from lgk import delivery_guard, speech, web_delivery

    client, _, _ = desktop
    host.login(host.Login(email="test@example.invalid", password="synthetic"))
    host.enable(host.Enable(accountId=host.signed_in.account, confirm=True))
    first = host.active
    release, started = Event(), Event()
    calls = []
    monkeypatch.setattr(web_delivery, "authorize_job", lambda *args: None)
    monkeypatch.setattr(app, "schedule", lambda: None)

    def prepare():
        return client.post("/api/v1/desktop/prepare-restart",
                           headers={"X-SparKeeps-Profile": host.scope()}).json()

    async def exercise():
        thread_finished = asyncio.Event()
        external_done = asyncio.Event()
        reply = asyncio.Event()
        exited = asyncio.Event()

        def blocking():
            started.set()
            assert release.wait(10)
            with pytest.raises(HTTPException):
                jobs.submit("local", {"late": True})

        async def paid():
            calls.append("once")
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c", "import sys; sys.stdin.buffer.read()",
                stdin=asyncio.subprocess.PIPE)
            try:
                await asyncio.to_thread(blocking)
                thread_finished.set()
                await external_done.wait()
            finally:
                proc.stdin.close()
                await proc.wait()
                exited.set()
            await reply.wait()
            return "late-result"

        async def handler(jid, payload):
            with db.connect(write=True) as conn:
                conn.execute("INSERT INTO web_delivery(id,epoch,lease,url,phase) VALUES('d','e','l','synthetic','new')")
                conn.execute("INSERT INTO delivery_jobs VALUES(?, 'd')", (jid,))
            return await delivery_guard.model(jid, "paid", paid)

        monkeypatch.setattr(speech, "local", handler)
        token = host.current.set(first)
        try:
            jid = jobs.submit("local", {})
        finally:
            host.current.reset(token)
        local_id = jobs.submit("local", {})
        assert jobs.claim(["local"])["id"] == local_id
        pool = asyncio.create_task(app.profile_workers())
        try:
            assert await asyncio.to_thread(started.wait, 5)
            assert not prepare()["ready"]
            host.logout()
            if switch:
                other = host.Profile(str(uuid4()), str(uuid4()), None, "other@example.invalid")
                other.initialize()
                host.active = host.signed_in = other
            await asyncio.sleep(.65)
            assert not prepare()["ready"] and not exited.is_set()
            with db.connect(write=True) as conn:
                conn.execute("UPDATE jobs SET state='done' WHERE id=?", (local_id,))
            assert not prepare()["ready"]
            release.set()
            await asyncio.wait_for(thread_finished.wait(), 3)
            assert not prepare()["ready"]
            external_done.set()
            await asyncio.wait_for(exited.wait(), 3)
            assert not prepare()["ready"]
            reply.set()
            for _ in range(100):
                reservation = prepare()
                if reservation["ready"]:
                    break
                await asyncio.sleep(.03)
            assert reservation["ready"]
            assert calls == ["once"]
            with closing(first.open()) as conn:
                assert tuple(conn.execute("SELECT state,error_code,result FROM jobs WHERE id=?", (jid,)).fetchone()) == (
                    "waiting", "MODEL_CONFIRM", None)
                assert conn.execute("SELECT count(*) FROM delivery_calls WHERE job=? AND result IS NULL",
                                    (jid,)).fetchone()[0] == 1
            assert len(db.rows("SELECT id FROM jobs")) == 1
            jobs.submit("local", {})
            assert not jobs.claim(["local"])
            if switch:
                with closing(other.open()) as conn:
                    assert not conn.execute("SELECT id FROM jobs").fetchall()
                token = host.current.set(other)
                try:
                    jobs.submit("local", {})
                    assert not jobs.claim(["local"])
                finally:
                    host.current.reset(token)
            assert jobs.cancel_desktop_restart(reservation["ticket"])
        finally:
            release.set()
            external_done.set()
            reply.set()
            host.active = host.signed_in = None
            pool.cancel()
            await asyncio.gather(pool, return_exceptions=True)

    asyncio.run(exercise())
