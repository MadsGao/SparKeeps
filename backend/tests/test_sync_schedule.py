from contextlib import closing
from datetime import datetime, timedelta
from threading import Event, Thread
from uuid import uuid4

import httpx
import pytest

from cloud.desktop_sync import schedule
from cloud.desktop_sync.tests.test_sync import Server
from lgk import api, cloud_host as host, db, jobs, web_delivery


class Transport(Server):
    offline = False
    summary = {"lightSyncSupported": True}
    deliveries_supported = True

    def me(self, **kwargs):
        self.calls.append("me")
        if self.offline:
            raise httpx.ConnectError("offline")
        return super().me()

    def request(self, method, path, **kwargs):
        if path == "light" and method == "GET":
            self.calls.append("light pull")
            return dict(epoch=self.epoch,changes=[],next=kwargs["params"]["after"],hasMore=False)
        if path == "light" and method == "POST":
            self.calls.append("light write")
            return {"revision": str(int(kwargs["json"]["base"])+1)}
        self.calls.append(kwargs["json"]["action"])
        assert method == "POST" and path == "deliveries"
        return {}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    cloud = Transport()
    profile = host.Profile(cloud.account, cloud.lib, cloud, "fixture@example.invalid")
    monkeypatch.setattr(host, "active", profile)
    monkeypatch.setattr(host, "signed_in", profile)
    stamp = [datetime(2026, 12, 25, 17, 59).timestamp()]
    monkeypatch.setattr(schedule, "now", lambda: stamp[0])
    profile.initialize()
    token = host.current.set(profile)
    try:
        yield profile, cloud, stamp
    finally:
        host.current.reset(token)


def read(profile):
    with closing(profile.open()) as conn:
        return schedule.describe(conn)


def configure(profile, enabled, at=None):
    with closing(profile.open()) as conn:
        schedule.configure(conn, enabled, at)


def test_daily_count_and_manual_web_read(lab):
    p, cloud, stamp = lab
    next_sync = read(p)["nextSync"]
    assert datetime.fromtimestamp(next_sync/1000).strftime("%H:%M") == "18:00"
    cid = api.idea(api.Idea(text="first"))["id"]
    for i in range(12):
        api.update_idea(cid, api.IdeaUpdate(text=f"local revision {i}"))
        host.scheduled_step(p)
    assert cloud.calls == []
    assert db.one("SELECT text FROM ideas WHERE id=?", (cid,))["text"] == "local revision 11"
    assert not cloud.state
    stamp[0] = next_sync/1000
    host.scheduled_step(p)
    assert [obj["body"]["text"] for obj in cloud.state.values()] == ["local revision 11"]
    cloud.calls.clear()
    for _ in range(30):
        host.scheduled_step(p)
    assert cloud.calls == []
    stamp[0] = read(p)["nextSync"]/1000
    host.scheduled_step(p)
    print("No-change scheduled round:", cloud.calls)
    assert cloud.calls == ["me", "pull", "light pull", "list", "me"]
    configure(p, False, "16:42")
    stamp[0] += 86400*2
    api.update_idea(cid, api.IdeaUpdate(text="before leaving"))
    cloud.calls.clear()
    host.scheduled_step(p)
    assert not cloud.calls and read(p)["nextSync"] is None
    manual = next(route.endpoint for route in host.router.routes if route.path.endswith("/cloud/sync"))
    result = manual()
    assert result["progress"]["status"] == "completed", result
    assert [obj["body"]["text"] for obj in cloud.state.values()] == ["before leaving"]
    assert read(p)["nextSync"] is None


def test_custom_time_and_restart_with_missed_days(lab, monkeypatch):
    p, cloud, stamp = lab
    configure(p, True, "20:47")
    first = read(p)["nextSync"]/1000
    api.idea(api.Idea(text="kept on disk"))
    host.sync()
    assert read(p)["nextSync"] == first*1000
    replacement = host.Profile(p.account, p.library, cloud, p.email)
    replacement.initialize()
    monkeypatch.setattr(host, "active", replacement)
    assert read(replacement)["syncTime"] == "20:47"
    stamp[0] = first + 3*86400 + 60
    token = host.current.set(replacement)
    try:
        cloud.calls.clear()
        host.scheduled_step(replacement)
        host.scheduled_step(replacement)
        assert cloud.calls.count("pull") == 1
        assert datetime.fromtimestamp(read(replacement)["nextSync"]/1000).strftime("%H:%M") == "20:47"
        host.scheduled_step(p)
        assert cloud.calls.count("pull") == 1
    finally:
        host.current.reset(token)


def test_first_enable_and_legacy_off_migration(lab):
    p, cloud, stamp = lab
    with closing(p.open()) as conn, conn:
        conn.execute("DROP TABLE sync_schedule")
        conn.execute("UPDATE profile_options SET automatic=0")
    p.initialize()
    host.scheduled_step(p)
    assert not cloud.calls and read(p)["nextSync"] is None
    other = Transport()
    fresh = host.Profile(other.account, other.lib, other, p.email)
    fresh.initialize(initial=True)
    assert read(fresh)["catchup"]
    with closing(fresh.open()) as conn:
        assert schedule.claim(conn) == "sync"
        schedule.finished(conn, None, scheduled=True)
        assert schedule.claim(conn) is None


def test_offline_retry_and_resume(lab):
    p, cloud, stamp = lab
    api.idea(api.Idea(text="edited offline"))
    stamp[0] = read(p)["nextSync"]/1000
    cloud.offline = True
    for delay in (*schedule.RETRY_DELAYS, 900):
        with pytest.raises(Exception, match="连接中断"):
            host.scheduled_step(p)
        assert read(p)["syncFailure"] == "offline"
        assert read(p)["syncRetry"] == (stamp[0]+delay)*1000
        host.scheduled_step(p)
        stamp[0] += delay
    assert cloud.calls == ["me"]*4
    cloud.offline = False
    host.scheduled_step(p)
    host.scheduled_step(p)
    assert len(cloud.state) == 1 and cloud.calls.count("pull") == 1
    assert not read(p)["catchup"] and not p.offline


def test_manual_gate_and_update_pause(lab):
    p, cloud, stamp = lab
    started, release = Event(), Event()
    me = cloud.me
    def wait_for_network():
        started.set()
        assert release.wait(3)
        return me()
    cloud.me = wait_for_network
    errors = []
    def worker():
        token = host.current.set(p)
        try:
            host.sync()
        except Exception as error:
            errors.append(error)
        finally:
            host.current.reset(token)
    t = Thread(target=worker)
    t.start()
    try:
        assert started.wait(2)
        with pytest.raises(Exception, match="同步正在进行"):
            host.sync()
        host.scheduled_step(p)
    finally:
        release.set()
        t.join(3)
    assert not errors and cloud.calls.count("pull") == 1
    stamp[0] = read(p)["nextSync"]/1000
    ticket = jobs.reserve_desktop_restart()
    assert ticket
    try:
        host.scheduled_step(p)
        assert cloud.calls.count("pull") == 1
    finally:
        jobs.cancel_desktop_restart(ticket)
    host.scheduled_step(p)
    assert cloud.calls.count("pull") == 2


def test_delivery_claim_leaves_unrelated_changes_for_normal_sync(lab):
    p, cloud, _ = lab
    host.sync()
    with closing(p.open()) as conn:
        client = host.Desktop(conn, p.account, p.library)
        cursor = client.cursor
        identity, unrelated = str(uuid4()), str(uuid4())
        url = "https://www.douyin.com/video/7234567890123456789"
        cloud.state[identity] = dict(id=identity,lib=cloud.lib,kind="item",seq="1",rev="1",
                                   body=dict(title="claim",text="",url=url,favorite=True))
        cloud.state[unrelated] = dict(id=unrelated,lib=cloud.lib,kind="card",seq="2",rev="1",
                                    body=dict(text="unrelated"))
        source = web_delivery.delivery_source(client, p, identity, url)
        assert source and source["id"] == identity
        client.load()
        assert client.cursor == cursor and unrelated not in client.ids


def test_cancelled_worker_releases_claim_before_update(lab, monkeypatch):
    import asyncio

    started, release = Event(), Event()
    claim = jobs._claim
    job_id = jobs.submit("local", {})

    def hold_after_claim(kinds):
        row = claim(kinds)
        started.set()
        assert release.wait(5)
        return row

    monkeypatch.setattr(jobs, "_claim", hold_after_claim)

    async def exercise():
        async def should_not_run(*_):
            pytest.fail("cancelled worker executed a job")

        task = asyncio.create_task(jobs.work({"local": should_not_run}))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            assert not jobs.reserve_desktop_restart()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert db.one("SELECT state,attempts FROM jobs WHERE id=?", (job_id,)) == {
        "state": "queued", "attempts": 0,
    }
    ticket = jobs.reserve_desktop_restart()
    assert ticket, jobs._reason
    assert jobs.cancel_desktop_restart(ticket)
