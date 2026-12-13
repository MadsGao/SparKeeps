import asyncio
import time

import httpx
import pytest

from lgk import api, db, jobs, library, platforms, video_downloads as videos


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(videos, "low_space", lambda: False)
    monkeypatch.setattr(platforms, "usable_track", lambda *_: True)
    monkeypatch.setattr(platforms.shutil, "which", lambda name: name)
    db.initialize()
    yield
    for transfer in list(videos._transfers.values()):
        transfer.close()


def setting(key, value):
    with db.connect(write=True) as conn:
        db.set_value(conn, key, value)


def card(favorite=False):
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content(
            "youtube", db.uid(), "https://example.invalid", "样片", "测试", "video"))
        if favorite:
            library.mark(conn, cid, True)
    return cid


def complete(manual=False):
    cid = card()
    with db.connect(write=True) as conn:
        jid = videos.enqueue(conn, cid, manual)
    assert jobs.claim(["video"])["id"] == jid
    path = db.DATA / "sample.mp4"
    path.write_bytes(b"sample")
    videos.publish(jid, cid, path)
    return cid, videos.cached(library.get(cid))


def test_empty_and_no_backfill():
    assert api.downloads() == [] and api.cache()["days"] == 3
    old = card(True)
    setting("auto_download", True)
    with db.connect(write=True) as conn:
        library.mark(conn, old, True)
    videos.schedule()
    assert api.downloads() == []
    ids = [card(True) for _ in range(55)]
    assert len(api.downloads()) == 55
    job = api.video_status(ids[-1])["job_id"]
    assert api.video(ids[-1])["job_id"] == jobs.claim(["video"])["id"] == job
    assert api.cancel_video(ids[-1])["state"] == "cancelled"
    assert api.video(ids[-1])["job_id"] != job


def test_disk_pause_and_recovery(monkeypatch):
    setting("auto_download", True)
    ids = [card(True), card(True)]
    monkeypatch.setattr(videos, "low_space", lambda: True)
    videos.schedule()
    assert all(v["error_code"] == "DISK_FULL" for v in api.downloads())
    assert jobs.claim(["video"]) is None
    assert api.video(ids[0])["manual"]
    assert jobs.claim(["video"])["dedupe"] == "video:"+ids[0]
    monkeypatch.setattr(videos, "low_space", lambda: False)
    videos.schedule()
    assert jobs.claim(["video"])["dedupe"] == "video:"+ids[1]


@pytest.mark.parametrize("manual,clear,days,removed", [
    (False, True, 3, True), (False, False, 3, False), (True, True, 3, False),
    (False, True, 0, False), (True, True, 1, True)])
def test_retention(manual, clear, days, removed):
    cid, path = complete(manual)
    setting("clear_read_videos", clear)
    api.save_cache(api.Cache(days=days))
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET read_at=?,reading=? WHERE id=?", (time.time(), '{"position":34}', cid))
    cover = path.with_name("cover.jpg")
    cover.write_bytes(b"cover")
    library.store_transcript(cid, "platform", None, [{"text": "文稿", "start": 1, "end": 2}])
    videos.cleanup(time.time() + 86390)
    assert path.exists()
    videos.cleanup(time.time() + 86410)
    assert path.exists() != removed
    assert cover.read_bytes() == b"cover"
    assert library.full_text(cid)["segments"][0]["text"] == "文稿"
    assert library.get(cid)["reading"] == '{"position":34}'


def test_borrow_and_last_watch(monkeypatch):
    cid, path = complete()
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 2 * videos.DAY)
    videos.watched(cid, finished=True)
    videos.cleanup(now + 3 * videos.DAY - 1)
    assert path.exists()

    async def run():
        async with videos.borrow(library.get(cid)) as borrowed:
            videos.cleanup(now + 6 * videos.DAY)
            assert borrowed == path and path.exists()
    asyncio.run(run())
    videos.cleanup(now + 3 * videos.DAY + 1)
    assert not path.exists() and api.video_status(cid)["state"] == "idle"


def test_read_clock_legacy_never_and_note_survives():
    cid, path = complete()
    now = time.time()
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET read_at=? WHERE id=?", (now - videos.DAY - 1, cid))
        library.save_idea(conn, cid, "笔记", anchor={"start": 7})
    videos.watched(cid)
    setting("cache_days", 0)
    videos.cleanup(now)
    assert path.exists()
    setting("video_cache_days", 15)
    videos.cleanup(now)
    assert not path.exists()
    assert db.one("SELECT text,json_extract(anchor,'$.start') pos FROM ideas WHERE content_id=?", (cid,)) == {
        "text": "笔记", "pos": 7}


def test_cache_usage_real_sizes_and_protection(monkeypatch):
    assert api.video_cache() == {"bytes": 0, "clearable_bytes": 0, "cleared_bytes": 0}
    cid, path = complete()
    _, manual = complete(True)
    other, auto = complete()
    videos.watched(other, active=True)
    setting("video_cache_days", 0)
    assert api.clear_video_cache() == {"bytes": 18, "clearable_bytes": 0, "cleared_bytes": 0}
    setting("video_cache_days", 3)
    with videos.lease(cid):
        assert api.clear_video_cache()["cleared_bytes"] == 0
    assert api.video_cache()["clearable_bytes"] == 6
    assert api.clear_video_cache() == {"bytes": 12, "clearable_bytes": 0, "cleared_bytes": 6}
    assert not path.exists() and manual.exists() and auto.exists()
    assert api.clear_video_cache()["cleared_bytes"] == 0


@pytest.mark.parametrize("case", ["parent", "symlink", "replace", "wrong_name", "hardlink"])
def test_never_delete_unowned(case):
    cid, path = complete()
    other = db.DATA / "original.mp4"
    other.write_bytes(b"original")
    if case == "parent":
        path.parent.rename(db.DATA / "old")
        path.parent.symlink_to(db.DATA)
        other = other.rename(db.DATA / "video.mp4")
    elif case == "symlink":
        path.unlink()
        path.symlink_to(other)
    elif case == "replace":
        other = other.replace(path)
    elif case == "hardlink":
        other.unlink()
        other.hardlink_to(path)
    else:
        with db.connect(write=True) as conn:
            conn.execute("UPDATE contents SET media=? WHERE id=?", (str(other), cid))
    videos.cleanup(time.time() + 99 * videos.DAY)
    assert other.is_file() and path.exists()
    assert library.get(cid)["media"]


async def until(condition):
    async with asyncio.timeout(6):
        while not condition():
            await asyncio.sleep(.02)


def test_workers_cancel_priority_failure_borrow_and_dedupe(monkeypatch):
    setting("auto_download", True)
    ids = [card(True) for _ in range(5)]
    manual = card()
    started = []
    active = set()

    async def fake(jid, content, folder, audio_only):
        cid = content["id"]
        started.append(cid)
        active.add(cid)
        assert len(active) <= 3
        try:
            if cid in ids[:3]:
                await gate.wait()
            if cid == ids[3]:
                raise jobs.JobError("DENIED", "failed")
            path = folder / "video.mp4"
            path.write_bytes(b"sample")
            return path
        finally:
            active.remove(cid)
    monkeypatch.setattr(platforms, "prepare_media", fake)

    async def borrower():
        async with videos.borrow(library.get(ids[1])) as path:
            assert path.read_bytes() == b"sample"

    async def run():
        workers = [asyncio.create_task(jobs.work({"video": library.video})) for _ in range(3)]
        try:
            await until(lambda: len(active) == 3)
            wait = asyncio.create_task(borrower())
            jid = api.video_status(ids[1])["job_id"]
            assert api.video(ids[1])["job_id"] == jid
            api.video(manual)
            await asyncio.sleep(.4)
            assert len(started) == 3
            api.cancel_video(ids[0])
            await until(lambda: manual in started)
            assert started[3] == manual
            gate.set()
            await wait
            await until(lambda: api.video_status(ids[4])["state"] == "done")
            assert api.video_status(ids[3])["state"] == "failed"
            assert api.video_status(ids[1])["manual"] and started.count(ids[1]) == 1
            assert not videos.target(ids[0]).exists()
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
    gate = asyncio.Event()
    asyncio.run(run())


def test_range_resume_prioritizes_manual(monkeypatch):
    setting("auto_download", True)
    ids = [card(True) for _ in range(3)]
    manual = card()
    requests = []
    chunk = b"x" * 65536
    real_client = httpx.AsyncClient

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield chunk
            await asyncio.sleep(4)
            yield chunk

    def respond(request):
        requests.append(request.headers["range"])
        if len(requests) == 1:
            return httpx.Response(206, headers={"content-type": "video/mp4", "etag": '"v1"',
                "content-range": "bytes 0-131071/131072"}, stream=Body())
        assert request.headers["if-range"] == '"v1"'
        return httpx.Response(206, headers={"content-type": "video/mp4", "etag": '"v1"',
            "content-range": "bytes 65536-131071/131072"}, content=b"z"*65536)

    async def fake(jid, content, folder, audio_only):
        if content["id"] == ids[0]:
            return await platforms.download_video("https://example.invalid/a", "https://example.invalid", folder)
        if content["id"] != manual:
            await asyncio.sleep(5)
        path = folder / "video.mp4"
        path.write_bytes(b"sample")
        return path

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))
    monkeypatch.setattr(platforms, "prepare_media", fake)

    async def run():
        workers = [asyncio.create_task(jobs.work({"video": library.video})) for _ in range(3)]
        try:
            await until(lambda: api.video_status(ids[0])["progress"] == 50)
            api.video(manual)
            await until(lambda: api.video_status(ids[0])["state"] == "done")
            assert api.video_status(manual)["state"] == "done"
            assert requests == ["bytes=0-", "bytes=65536-"]
            assert videos.target(ids[0]).read_bytes() == chunk + b"z"*65536
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
    asyncio.run(run())


def test_deleted_video_disk_api_and_note():
    from pathlib import Path
    import shutil
    from lgk.app import app

    cid = card()
    with db.connect(write=True) as conn:
        jid = videos.enqueue(conn, cid, False)
        library.save_idea(conn, cid, "保留笔记")
    assert jobs.claim(["video"])["id"] == jid
    sample = db.DATA / "sample.mp4"
    shutil.copy(Path(videos.__file__).parent / "assets/asr-check.mp4", sample)
    size = sample.stat().st_size
    videos.publish(jid, cid, sample)
    path = videos.target(cid)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1/api/v1/") as client:
            await client.post("session", json={"password": "isolated-only"})
            url = "contents/" + cid
            assert (await client.get("videos/cache")).json()["clearable_bytes"] == size
            assert (await client.delete(url)).status_code == 200
            assert not path.exists()
            assert (await client.get(url + "/media")).status_code == 404
            assert (await client.delete(url)).status_code == 404
            assert (await client.post("videos/cache/clear")).json() == dict(bytes=0, clearable_bytes=0, cleared_bytes=0)
    asyncio.run(run())
    assert db.one("SELECT text,content_id FROM ideas") == {"text": "保留笔记", "content_id": None}
    assert not db.rows("SELECT * FROM retired_video_cache")


def test_retirement_atomic_and_recovers_after_restart(monkeypatch):
    cid, path = complete()
    with pytest.raises(RuntimeError):
        with db.connect(write=True) as conn:
            api._delete_material(conn, cid)
            assert conn.execute("SELECT 1 FROM retired_video_cache").fetchone()
            assert path.exists()
            raise RuntimeError("rollback")
    assert path.exists() and library.get(cid) and not db.rows("SELECT * FROM retired_video_cache")
    with db.connect(write=True) as conn:
        api._delete_material(conn, cid)  # Simulate interruption immediately after commit.
    db.initialize()
    assert api.video_cache() == dict(bytes=6, clearable_bytes=6, cleared_bytes=0)
    with monkeypatch.context() as tmp:
        tmp.setattr(videos, "unlink_owned", lambda *_: (_ for _ in ()).throw(PermissionError()))
        assert not videos.reclaim_removed()
    assert path.exists()
    assert api.clear_video_cache() == dict(bytes=0, clearable_bytes=0, cleared_bytes=6)
    assert videos.reclaim_removed() == 0 and not path.exists()
    assert not db.rows("SELECT * FROM retired_video_cache")


def test_deleting_during_playback_and_transcription(monkeypatch):
    cid, path = complete()
    with db.connect(write=True) as conn:
        jid = library.enqueue_content(conn, "process", cid)
    assert jobs.claim(["process"])["id"] == jid

    async def run():
        async with videos.borrow(library.get(cid)) as borrowed:
            assert borrowed == path
            with videos.lease(cid):
                api.delete_article(cid)
                assert api.clear_video_cache() == dict(bytes=6, clearable_bytes=0, cleared_bytes=0)
            assert videos.cleanup(time.time()+60*videos.DAY) == 0 and path.exists()
        assert not path.exists()
    asyncio.run(run())
    jobs.reset_interrupted()
    assert api.job_detail(jid)["error_code"] == "REMOVED" and not jobs.claim(["process"])
    cid, path = complete()
    videos.watched(cid, active=True)
    api.delete_article(cid)
    assert path.exists() and api.video_cache()["clearable_bytes"] == 0
    monkeypatch.setitem(videos._playing, cid, time.monotonic() - 1)
    assert videos.cleanup(time.time()) == 6 and not path.exists()


def test_concurrent_deleter_and_publication(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    cid = card()
    jid = api.video(cid)["job_id"]
    assert jobs.claim(["video"])["id"] == jid
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET payload=json_set(payload,'$.manual',0) WHERE id=?", (jid,))
    original = videos.publish
    path = videos.target(cid)

    async def prepare(*args):
        sample = videos.current.get().folder / "sample.mp4"
        sample.write_bytes(b"sample")
        return sample

    def publish(*args):
        original(*args)
        with ThreadPoolExecutor() as pool:
            pool.submit(api.delete_article, cid).result(timeout=5)
            assert all(n == 0 for n in pool.map(videos.reclaim_removed, [cid]*3))
        assert path.read_bytes() == b"sample"

    monkeypatch.setattr(platforms, "prepare_video", prepare)
    monkeypatch.setattr(videos, "publish", publish)
    asyncio.run(library.video(jid, {"id": cid}))
    assert not path.exists() and not db.one("SELECT * FROM contents WHERE id=?", (cid,))
    with pytest.raises(jobs.JobError, match="REMOVED"):
        original(jid, cid, path)


@pytest.mark.parametrize("manual", [False, True])
def test_retired_manual_policy(manual):
    cid, path = complete()
    setting("video_cache_days", 0)
    if manual:
        api.video(cid)  # Promoted downloads follow the same policy as manual ones.
    api.delete_article(cid)
    assert path.exists() == manual
    assert api.clear_video_cache()["bytes"] == (6 if manual else 0)
    assert not videos.cleanup(time.time()+60*videos.DAY)
    setting("video_cache_days", 3)
    assert not api.clear_video_cache()["cleared_bytes"]
    assert videos.cleanup(time.time()+4*videos.DAY) == (6 if manual else 0)
    assert not path.exists()


@pytest.mark.parametrize("case", ["parent", "root", "symlink", "hardlink", "replacement", "rewrite", "unproven", "missing"])
def test_retirement_never_adopts_another_file(case):
    import os
    cid, path = complete()
    other = db.DATA / "other"
    other.write_bytes(b"secret")
    unrelated = videos.target("unrelated")
    unrelated.parent.mkdir()
    unrelated.write_bytes(b"stray")
    if case == "unproven":
        with db.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET payload=json_remove(payload,'$.identity')")
    with videos.lease(cid):
        api.delete_article(cid)
        if case in ("parent", "root"):
            directory = path.parent if case == "parent" else path.parent.parent
            directory.rename(db.DATA / "moved")
            directory.symlink_to(db.DATA / "moved")
        elif case == "symlink":
            path.unlink()
            path.symlink_to(other)
        elif case == "hardlink":
            (db.DATA / "second").hardlink_to(path)
        elif case == "replacement":
            other.replace(path)
        elif case == "rewrite":
            old = path.stat()
            path.write_bytes(b"secret")
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        elif case == "missing":
            path.unlink()
    assert not videos.cleanup(time.time()+60*videos.DAY)
    assert api.clear_video_cache()["cleared_bytes"] == 0
    assert unrelated.read_bytes() == b"stray"
    if case == "missing":
        assert not db.rows("SELECT * FROM retired_video_cache")
    else:
        assert path.read_bytes() == (b"secret" if case in ("replacement", "symlink", "rewrite") else b"sample")


def test_subscription_deletion_and_two_simultaneous_cleaners():
    from concurrent.futures import ThreadPoolExecutor
    cid, path = complete()
    with db.connect(write=True) as conn:
        conn.execute("""INSERT INTO creators(id,platform,external_id,url,name,next_check)
                     VALUES ('author','youtube','sample','https://example.invalid','作者',1)""")
        conn.execute("UPDATE contents SET creator_id='author',subscription_verified=1 WHERE id=?", (cid,))
    videos.watched(cid, active=True)
    api.delete_subscription_post(cid)
    assert db.one("SELECT * FROM deleted_subscription_posts") and path.exists()
    videos._playing.pop(cid)
    with ThreadPoolExecutor() as pool:
        assert sum(pool.map(videos.reclaim_removed, [cid, cid])) == 6
    assert not path.exists() and not db.rows("SELECT * FROM retired_video_cache")


def test_file_replaced_after_retirement_check(monkeypatch):
    cid, path = complete()
    original = videos.unlink_owned

    def swap(path, info):
        other = db.DATA / "personal.mp4"
        other.write_bytes(b"secret")
        other.replace(path)
        return original(path, info)

    monkeypatch.setattr(videos, "unlink_owned", swap)
    api.delete_article(cid)
    assert path.read_bytes() == b"secret"
    assert not videos.reclaim_removed()
