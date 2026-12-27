from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

from fastapi.testclient import TestClient

from lgk import cloud_host as host, db, library
from lgk import api
from test_sync_schedule import lab


def test_overview_saved_index_matches_collection_rules(lab):
    profile, _, _ = lab
    with db.connect(write=True) as conn:
        conn.execute("""INSERT INTO contents
            (id,platform,external_id,url,title,author,kind,discovered,favorite,cloud_member)
            VALUES ('saved','douyin','1','https://www.douyin.com/video/1','Saved','Author','video',10,1,1),
                   ('new','douyin','2','https://www.douyin.com/video/2','New','Author','video',20,0,0)""")
    snapshot = api.overview_library()
    assert [row["id"] for row in snapshot["saved"]] == [row["id"] for row in library.list_contents("saved")]
    assert [row["id"] for row in snapshot["recent"]] == ["saved"]
    assert "post_body" not in snapshot["saved"][0]


def test_sync_preflight_admits_local_write_and_captures_it(lab, monkeypatch):
    profile, cloud, _ = lab
    waiting, release = Event(), Event()
    original_me = cloud.me

    def slow_me(**options):
        if not waiting.is_set():
            waiting.set()
            assert release.wait(4)
        return original_me(**options)

    def sync():
        token = host.current.set(profile)
        try:
            return host.sync()
        finally:
            host.current.reset(token)

    monkeypatch.setattr(cloud, "me", slow_me)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(sync)
        try:
            assert waiting.wait(2)
            assert host.lock.acquire(timeout=1)
            try:
                api.idea(api.Idea(text="written during preflight"))
            finally:
                host.lock.release()
        finally:
            release.set()
        pending.result(5)
    assert any(row["body"].get("text") == "written during preflight" for row in cloud.state.values())


def test_late_delivery_claim_cannot_cross_profile_switch(lab, monkeypatch):
    profile, cloud, _ = lab
    host.sync()
    original_request = cloud.request

    def request(method, path, **options):
        if path == "deliveries" and options["json"]["action"] == "take":
            # Simulate an account changing while the claim is in flight.
            monkeypatch.setattr(host, "active", None)
            return dict(id="late", url="https://www.douyin.com/video/1", lease="lease")
        return original_request(method, path, **options)

    monkeypatch.setattr(cloud, "request", request)
    host.delivery_step(profile)
    with closing(profile.open()) as conn:
        assert conn.execute("SELECT count(*) FROM web_delivery").fetchone()[0] == 0



def test_inflight_read_with_old_scope_is_discarded(lab, monkeypatch):
    from lgk.app import app

    profile, _, _ = lab
    scope = host.scope()
    original = db.one

    def read_then_switch(sql, params=()):
        rows = original(sql, params)
        if sql != "SELECT count(*) AS count FROM creators":
            return rows
        monkeypatch.setattr(host, "active", None)
        monkeypatch.setattr(host, "signed_in", None)
        return rows

    monkeypatch.setattr(api, "session_ok", lambda _: True)
    monkeypatch.setattr(db, "one", read_then_switch)
    # This read finishes its projection just as logout moves the active scope.
    # The session middleware must suppress any stale response body.
    response = TestClient(app).get("/api/v1/overview/library",
                                  headers={"X-SparKeeps-Profile": scope})
    assert response.status_code == 409
    assert response.json()["code"] == "PROFILE_CHANGED"


def test_untitled_video_never_uses_shared_text_as_overview_caption(lab):
    with db.connect(write=True) as conn:
        conn.execute("""INSERT INTO contents
            (id,platform,external_id,url,title,author,kind,discovered,favorite,cloud_member,body)
            VALUES ('untitled','douyin','3','','','Author','video',10,1,1,'仅有转写')""")
    assert not next(row for row in library.overview_saved() if row["id"] == "untitled")["brief"]
