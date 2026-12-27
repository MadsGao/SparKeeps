import asyncio

import pytest

from lgk import db, douyin_sync as sync, jobs, library, platforms


def test_favorites(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    user = {"logged_in": True, "open_id": "first"}
    pages = []
    calls = []

    async def call(*args):
        if args[:2] == ("auth", "status"):
            return user
        assert args[:2] == ("user", "favorites")
        calls.append(args)
        return pages.pop(0)()

    async def resolve(url):
        return platforms.Content("douyin", url.split("/")[-1], url, "样本", "作者", "video")

    cues = [{"start": 12.5, "end": 15, "text": "时间轴样本"}]

    async def captions(content):
        return cues

    monkeypatch.setattr(sync.cli, "call", call)
    monkeypatch.setattr(platforms, "get_content", resolve)
    monkeypatch.setattr(platforms, "subtitles", captions)

    def page(*ids):
        return {"VideoList": [{"VideoId": key} for key in ids], "HasMore": False}

    async def check():
        await sync.change("enable", await sync.identity())
        baseline = sync.plan()["since"]
        assert not calls

        async def repeat():
            sync.save({**sync.plan(), "attempt": 0})
            await sync.change("sync")

        pages.extend([lambda: {**page("123"), "HasMore": True, "Cursor": int(baseline*1e6)+1},
                      lambda: page("123", "456")])
        await asyncio.sleep(.01)
        await repeat()
        assert int(calls[0][-3]) == int(baseline*1e6)
        assert len(db.rows("SELECT * FROM submissions")) == 2
        job = db.one("SELECT id FROM jobs WHERE kind='submit'")
        result = await library.resolve_job(job["id"], {})
        cid = result["content_id"]
        await library.process(result["job_id"], {"id": cid})
        assert library.full_text(cid)["segments"] == cues
        pages.extend([lambda: page("123"), lambda: page()])
        await repeat()
        await repeat()
        assert len(db.rows("SELECT * FROM submissions")) == 2
        await sync.change("pause")
        mark = sync.plan()["since"]
        with pytest.raises(jobs.JobError):
            await repeat()
        await sync.change("enable", await sync.identity())
        assert sync.plan()["since"] == mark
        pages.append(lambda: {**page("789"), "HasMore": True, "Cursor": calls[-1][-1]})
        with pytest.raises(jobs.JobError):
            await repeat()
        assert sync.plan()["since"] == mark

        def switch():
            user["open_id"] = "second"
            return page("789")

        pages.append(switch)
        with pytest.raises(jobs.JobError):
            await repeat()
        assert not sync.plan()["enabled"]
        assert len(db.rows("SELECT * FROM submissions")) == 2
        with pytest.raises(jobs.JobError):
            await sync.change("enable", await sync.identity())
        await sync.change("disconnect")
        await sync.change("enable", await sync.identity())
        assert sync.plan()["since"] > mark
        old_root = db.DATA

        def switch_library():
            monkeypatch.setattr(db, "DATA", old_root / "another")
            return page("789")

        pages.append(switch_library)
        with pytest.raises(jobs.JobError):
            await repeat()
        assert not db.DATA.exists()
        monkeypatch.setattr(db, "DATA", old_root)
        assert len(db.rows("SELECT * FROM submissions")) == 2
        user.update(token_expired=True, logged_in=False)
        pages.append(lambda: page("123"))
        await repeat()
        assert sync.plan()["enabled"]
        assert len(db.rows("SELECT * FROM submissions")) == 2

    asyncio.run(check())


def test_restart_after_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    reads = []

    async def call(*args):
        if args[:2] == ("auth", "status"):
            return {"logged_in": True, "open_id": "restart"}
        reads.append(args[-3])
        return {"VideoList": [{"VideoId": "123"}, {"VideoId": "456"}], "HasMore": False}

    monkeypatch.setattr(sync.cli, "call", call)
    original = library.save_link

    def interrupted(conn, payload):
        original(conn, payload)
        raise RuntimeError("interrupted")

    async def check():
        await sync.change("enable", await sync.identity())
        await asyncio.sleep(.01)
        with monkeypatch.context() as patch:
            patch.setattr(library, "save_link", interrupted)
            with pytest.raises(jobs.JobError):
                await sync.change("sync")
        assert not db.rows("SELECT * FROM submissions")
        assert not db.rows("SELECT * FROM jobs WHERE kind='submit'")
        sync.save({**sync.plan(), "attempt": 0})
        stop = asyncio.Event()
        task = asyncio.create_task(sync.watch(stop))
        try:
            async with asyncio.timeout(3):
                while not sync.plan().get("last"):
                    await asyncio.sleep(.02)
        finally:
            stop.set()
            await task
        assert len(reads) == 2 and reads[0] == reads[1]
        assert len(db.rows("SELECT * FROM submissions")) == 2

    asyncio.run(check())


def test_nested_page_mismatch_is_atomic(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    attempts = []
    mismatch = True

    async def call(*args):
        if args[:2] == ("auth", "status"):
            return {"logged_in": True, "open_id": "same"}
        low, high = int(args[-3]), int(args[-1])
        if high > low + 2:
            attempts.append(low)
            return {"data": {"ItemIds": [123], "Items": [], "Cursor": low + 1, "HasMore": True}}
        assert high == low + 2
        # Details from the previous page cannot authenticate this page's ID.
        return {"data": {"ItemIds": [456], "HasMore": False,
                         "Items": [{"ItemInfo": {"BaseInfo": {"Id": 123 if mismatch else 456}}}]}}

    monkeypatch.setattr(sync.cli, "call", call)

    async def check():
        nonlocal mismatch
        await sync.change("enable", await sync.identity())
        mark = sync.plan()["since"]
        await asyncio.sleep(.01)
        with pytest.raises(jobs.JobError):
            await sync.change("sync")
        assert sync.plan()["since"] == mark
        assert not db.rows("SELECT * FROM submissions")
        mismatch = False
        sync.save({**sync.plan(), "attempt": 0})
        await sync.change("sync")
        assert attempts == [int(mark * 1e6)] * 2
        assert sync.plan()["added"] == 2
        assert len(db.rows("SELECT * FROM submissions")) == 2

    asyncio.run(check())


def test_renewal_lifecycle(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    clock = SimpleNamespace(now=100000)
    clock.time = lambda: clock.now
    monkeypatch.setattr(sync, "time", clock)
    monkeypatch.setattr(sync.cli, "executable", lambda: "test-cli")
    user = dict(open_id="first", logged_in=False, token_expired=True, credential_status="expired",
                missing_scopes=["user_info"], reauthorization_required=True)
    outcomes, reads = [], []

    async def launch(path, *args, **kwargs):
        async def reply():
            if args[:2] == ("auth", "status"):
                result = user
            elif args[:2] == ("auth", "login"):
                result = {"status": "success"}
            else:
                assert args[:2] == ("user", "favorites")
                reads.append(int(args[-3]))
                code = outcomes.pop(0)
                if code:
                    return json.dumps({"ok": False, "error": {"code": code}}).encode(), b""
                user.update(logged_in=True, token_expired=False, credential_status="valid")
                result = {"ItemIds": [123], "HasMore": False}
            return json.dumps({"ok": True, "data": result}).encode(), b""
        return SimpleNamespace(returncode=0, communicate=reply)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)

    class Ticks:
        def __init__(self, *times):
            self.times = iter(times)
            self.done = False

        def is_set(self):
            return self.done

        async def wait(self):
            clock.now = next(self.times, None)
            self.done = clock.now is None

    async def check():
        initial = await sync.status()
        assert initial["connected"] and not reads
        await sync.change("enable", initial["binding"])
        assert sync.plan()["since"] == 100000 and not reads
        outcomes.extend([None, "AUTH_REFRESH_FAILED", None])
        clock.now = 100010
        await sync.watch(Ticks(100020, 101810))
        assert reads == [100000000000, 100010000000]
        assert sync.plan()["enabled"] and not sync.plan()["needs_auth"]
        assert "续期" in sync.plan()["error"] and sync.plan()["since"] == 100010
        clock.now = 101900
        await sync.watch(Ticks(103610))
        assert reads[-2:] == [100010000000] * 2
        assert not sync.plan()["error"] and sync.plan()["added"] == 0
        assert len(db.rows("SELECT * FROM submissions")) == 1
        clock.now = 103680
        outcomes.append("AUTH_REQUIRED")
        with pytest.raises(jobs.JobError, match="重新扫码"):
            await sync.change("sync")
        state = await sync.status()
        assert state["needs_auth"] and not state["connected"] and not state["enabled"]
        assert sync.plan()["since"] == 103610
        await sync.cli.auth("complete")
        assert (await sync.status())["connected"] and not sync.plan()["enabled"]
        await sync.change("enable", initial["binding"])
        assert sync.plan()["since"] == 103610
        await sync.change("pause")
        await sync.cli.auth("complete")
        clock.now = 110000
        await sync.watch(Ticks())
        assert not sync.plan()["enabled"] and len(reads) == 4

    asyncio.run(check())


@pytest.mark.parametrize("fields,allowed", [
    ({"credential_status": "expired", "logged_in": False}, True),
    ({"expires_at": "2000-01-01T00:00:00Z"}, True),
    ({"logged_in": False, "expires_at": "2000-01-01T00:00:00Z"}, True),
    ({"reauthorization_required": True, "missing_scopes": ["unrelated"]}, True),
    ({"reauthorization_reason": "scope_metadata_missing"}, False),
    ({"reauthorization_reason": "token_missing"}, False),
    ({"credential_status": "missing"}, False),
    ({"missing_scopes": ["user.video.engagement.records"]}, False),
    ({"open_id": None}, False),
])
def test_status_does_not_refresh(monkeypatch, fields, allowed):
    async def call(*args):
        assert args == ("auth", "status")
        return {"logged_in": True, "open_id": "sample", **fields}

    monkeypatch.setattr(sync.cli, "call", call)
    monkeypatch.setattr(sync.cli, "executable", lambda: "test-cli")
    monkeypatch.setattr(sync, "plan", lambda: {})
    view = asyncio.run(sync.status())
    assert view["connected"] == allowed
    assert view["needs_auth"] != allowed


@pytest.mark.parametrize("interrupt", ["pause", "account"])
def test_renewal_interrupted_between_pages(monkeypatch, tmp_path, interrupt):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    user = {"open_id": "a", "token_expired": True, "logged_in": False}
    calls = []

    async def call(*args):
        if args[:2] == ("auth", "status"):
            return user
        calls.append(args)
        if interrupt == "pause":
            await sync.change("pause")
        else:
            user["open_id"] = "b"
        return {"ItemIds": [321], "HasMore": True, "Cursor": int(args[-3]) + 1}

    monkeypatch.setattr(sync.cli, "call", call)

    async def check():
        await sync.change("enable", await sync.identity())
        before = sync.plan()["since"]
        await asyncio.sleep(.01)
        with pytest.raises(jobs.JobError):
            await sync.change("sync")
        assert not sync.plan()["enabled"]
        assert sync.plan()["since"] == before
        assert len(calls) == 1 and not db.rows("SELECT * FROM submissions")

    asyncio.run(check())


def test_status_failure_is_retryable(monkeypatch):
    async def call(*args):
        raise TimeoutError()

    monkeypatch.setattr(sync.cli, "call", call)
    monkeypatch.setattr(sync.cli, "executable", lambda: "fixture")
    monkeypatch.setattr(sync, "plan", lambda: {"enabled": True})
    view = asyncio.run(sync.status())
    assert view["enabled"] and not view["connected"] and not view["needs_auth"]
