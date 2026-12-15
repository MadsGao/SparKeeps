import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from lgk import api, components, covers, db, jobs, library, platforms


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    with db.connect(write=True) as conn:
        conn.execute("""INSERT INTO creators(id,platform,external_id,url,name,next_check,last_success)
                     VALUES('author','douyin','qa','https://example.invalid','作者',0,1)""")
        db.set_value(conn, "auto_transcribe_monitored", True)
    pair = {k: dict(version=components.CFT_PAIR, arch="arm64", tree=components.CFT_TREE)
            for k in ("driver", "browser")}
    monkeypatch.setattr(components, "manifest", pair)
    monkeypatch.setattr(components, "ready", pair.__contains__)
    monkeypatch.setattr(platforms, "record_account", lambda *args, **kwargs: None)


def post(title="摘要"):
    return platforms.Content("douyin", "123", "https://www.douyin.com/video/123", title, "作者", "video")


def scheduled_detail(monkeypatch):
    async def feed(*args):
        return "作者", [post()], None, None
    monkeypatch.setattr(platforms, "creator_posts", feed)
    asyncio.run(library.monitor("first", {"id": "author"}))
    row = db.one("SELECT * FROM jobs WHERE kind='monitor_detail'")
    return row["id"], json.loads(row["payload"])["id"]


def test_monitor_checkpoint_survives_interrupted_completion(monkeypatch):
    job = jobs.submit("monitor", {"id": "author"})
    assert jobs.claim(["monitor"])["id"] == job
    calls = []

    async def feed(*args):
        calls.append(1)
        if len(calls) > 1:
            raise jobs.JobError("PLATFORM_DENIED", "不可覆盖已提交结果")
        return "作者", [post()], None, None

    monkeypatch.setattr(platforms, "creator_posts", feed)
    assert asyncio.run(library.monitor(job, {"id": "author"})) == {"new_count": 1}
    jobs.reset_interrupted()
    assert jobs.claim(["monitor"]) is None
    assert api.job_detail(job)["result"] == {"new_count": 1}
    assert asyncio.run(library.monitor(job, {"id": "author"})) == {"new_count": 1}
    assert calls == [1]


@pytest.mark.parametrize("error", [False, True])
def test_concurrent_monitor_preserves_first_success(monkeypatch, error):
    async def run():
        pending, release = asyncio.Event(), asyncio.Event()

        async def feed(*args):
            if not pending.is_set():
                pending.set()
                await release.wait()
                if error:
                    raise jobs.JobError("PLATFORM_DENIED", "迟到的错误")
                return "作者", [], None, None
            return "作者", [post()], None, None

        monkeypatch.setattr(platforms, "creator_posts", feed)
        late = asyncio.create_task(library.monitor("same", {"id": "author"}))
        await pending.wait()
        assert await library.monitor("same", {"id": "author"}) == {"new_count": 1}
        release.set()
        assert await late == {"new_count": 1}

    asyncio.run(run())
    assert db.rows("SELECT new_count,error FROM monitor_runs") == [{"new_count": 1, "error": None}]
    assert len(db.rows("SELECT id FROM jobs WHERE kind='monitor_detail'")) == 1


@pytest.mark.parametrize("unsubscribe", [False, True])
def test_stale_detail_does_not_wake_or_cancel_other_sources(monkeypatch, unsubscribe):
    job, cid = scheduled_detail(monkeypatch)
    manual = api.process(cid)["job_id"]
    receipt = library.submit_url(post().url, note="手动投递")
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='waiting',error_code='COMPONENT_CAPTURE'")
        # Simulate old data without going through today's pause endpoint.
        if unsubscribe:
            conn.execute("DELETE FROM creators WHERE id='author'")
        else:
            conn.execute("UPDATE creators SET paused=1")
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(components.resume_ready, [None, "capture", "driver", None]))
    assert jobs.claim(["monitor_detail"]) is None
    assert api.job_detail(job)["result"]["skipped"] == "inactive_subscription"
    assert jobs.claim(["process"])["id"] == manual
    assert jobs.claim(["submit"])["id"] == receipt
    assert library.receipt_job(receipt)["content_id"] == cid


@pytest.mark.parametrize("change", ["pause", "unsubscribe", "delete"])
def test_detail_rechecks_before_commit_and_preserves_manual_read(monkeypatch, change):
    job, cid = scheduled_detail(monkeypatch)
    assert jobs.claim(["monitor_detail"])["id"] == job
    calls = []

    async def read(url):
        calls.append(url)
        if len(calls) == 1:
            if change == "delete":
                api.delete_subscription_post(cid)
                return post("迟到")
            if change == "pause":
                api.update_creator("author", api.CreatorUpdate(paused=True))
            else:
                api.unsubscribe_creator("author")
            await api.original(cid)
            api.process(cid)
            return post("迟到")
        return post("手动打开")

    monkeypatch.setattr(platforms, "get_content", read)
    asyncio.run(library.monitor_detail(job, {"id": cid}))
    if change == "delete":
        assert not db.one("SELECT 1 FROM contents")
        assert not db.one("SELECT 1 FROM jobs WHERE kind='process'")
        assert api.job_detail(job)["error_code"] == "REMOVED"
    else:
        assert library.get(cid)["title"] == "手动打开"
        assert len(db.rows("SELECT id FROM jobs WHERE kind='process'")) == 1
        assert api.job_detail(job)["result"]["skipped"] == "inactive_subscription"


def test_pause_after_claim_prevents_read(monkeypatch):
    job, cid = scheduled_detail(monkeypatch)
    jobs.claim(["monitor_detail"])
    api.update_creator("author", api.CreatorUpdate(paused=True))
    monkeypatch.setattr(platforms, "get_content", lambda *_: pytest.fail("paused"))
    asyncio.run(library.monitor_detail(job, {"id": cid}))
    assert library.get(cid)["card_only"]
    assert not db.one("SELECT 1 FROM jobs WHERE kind='process'")


def test_delete_retires_only_related_active_jobs(monkeypatch):
    _, cid = scheduled_detail(monkeypatch)
    ids = [jobs.submit(kind, {"id": cid}) for kind in ("process", "cover", "video", "brief", "article_video")]
    unrelated = jobs.submit("metrics", {"id": cid})
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='waiting',error_code='COMPONENT_CAPTURE' WHERE kind!='metrics'")
    api.delete_subscription_post(cid)
    components.resume_ready()
    jobs.reset_interrupted()
    assert jobs.claim(["metrics"])["id"] == unrelated
    assert jobs.claim(["process", "cover", "video", "brief", "article_video", "monitor_detail"]) is None
    for job in ids:
        assert api.job_detail(job)["error_code"] == "REMOVED"
        with pytest.raises(HTTPException) as error:
            api.job_retry(job)
        assert error.value.status_code == 409


def test_late_subtitles_do_not_create_transcript_or_analysis(monkeypatch):
    _, cid = scheduled_detail(monkeypatch)
    job = api.process(cid)["job_id"]
    jobs.claim(["process"])

    async def subtitles(content):
        api.delete_subscription_post(cid)
        return [{"start": 0, "end": 1, "text": "迟到"}]

    monkeypatch.setattr(platforms, "subtitles", subtitles)
    with pytest.raises(jobs.JobError) as error:
        asyncio.run(library.process(job, {"id": cid}))
    assert error.value.code == api.job_detail(job)["error_code"] == "REMOVED"
    assert not db.one("SELECT 1 FROM transcripts")
    assert not db.one("SELECT 1 FROM jobs WHERE kind='analyze'")


def test_upgrade_retires_orphan_but_preserves_legacy_submit():
    with db.connect(write=True) as conn:
        conn.execute("DROP TRIGGER stop_content_jobs")
        conn.execute("DROP VIEW content_jobs")
        conn.execute("DROP VIEW active_monitor_cards")
        conn.execute("DELETE FROM migrations WHERE name='029_content_jobs.sql'")
        orphan = jobs.enqueue(conn, "cover", {"id": "missing"})
        legacy = jobs.enqueue(conn, "submit", {"url": post().url})
        conn.execute("UPDATE jobs SET state='waiting',error_code='COMPONENT_CAPTURE'")
    db.initialize()
    components.resume_ready()
    assert api.job_detail(orphan)["error_code"] == "REMOVED"
    assert api.job_detail(legacy)["state"] == "waiting"


@pytest.mark.parametrize("change", ["pause", "unsubscribe"])
def test_inflight_detail_cannot_write_after_subscription_change(monkeypatch, change):
    job, cid = scheduled_detail(monkeypatch)
    jobs.claim(["monitor_detail"])

    async def read(url):
        if change == "pause":
            api.update_creator("author", api.CreatorUpdate(paused=True))
            api.update_creator("author", api.CreatorUpdate(paused=False))
        else:
            api.unsubscribe_creator("author")
        return post("迟到")

    monkeypatch.setattr(platforms, "get_content", read)
    asyncio.run(library.monitor_detail(job, {"id": cid}))
    assert library.get(cid)["card_only"]
    assert not db.one("SELECT 1 FROM jobs WHERE kind='process'")


def test_deleted_video_is_not_published_from_scratch(monkeypatch):
    _, cid = scheduled_detail(monkeypatch)
    job = api.video(cid)["job_id"]
    jobs.claim(["video"])

    async def download(job_id, content, folder, audio_only):
        path = folder / "fixture.mp4"
        path.write_bytes(b"test")
        api.delete_subscription_post(cid)
        return path

    monkeypatch.setattr(platforms.shutil, "which", lambda name: name)
    monkeypatch.setattr(platforms, "prepare_media", download)
    monkeypatch.setattr(platforms, "usable_track", lambda *args: True)
    with pytest.raises(jobs.JobError) as error:
        asyncio.run(library.video(job, {"id": cid}))
    assert error.value.code == api.job_detail(job)["error_code"] == "REMOVED"
    assert not (db.DATA / "media" / cid).exists()


def test_cover_deleted_during_download_does_not_request_again(monkeypatch):
    _, cid = scheduled_detail(monkeypatch)
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET card_only=0,cover='https://p3.douyinpic.com/cover.jpeg'")
    job = jobs.submit("cover", {"id": cid})
    jobs.claim(["cover"])

    async def download(*args):
        api.delete_subscription_post(cid)
        return False

    monkeypatch.setattr(covers, "download", download)
    monkeypatch.setattr(platforms, "douyin_page", lambda *_: pytest.fail("retried"))
    asyncio.run(covers.fetch(job, {"id": cid}))
    assert api.job_detail(job)["error_code"] == "REMOVED"


def test_task_center_queue_cancel_and_history():
    first = jobs.submit("monitor", {"id": "author"}, "monitor:author")
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='done' WHERE id=?", (first,))
    assert api.recent_jobs()[0]["title"] == "作者"
    second = jobs.submit("monitor", {"id": "author", "manual": True}, "monitor:author")
    assert api.recent_jobs() == []
    row, = api.active_jobs()
    assert row["can_cancel"] and row["manual"] and "payload" not in row
    api.cancel_queued_job(second)
    assert not api.active_jobs() and not jobs.claim(["monitor"])
    third = jobs.submit("monitor", {"id": "author"}, "monitor:author")
    assert jobs.claim(["monitor"])["id"] == third
    with pytest.raises(HTTPException) as conflict:
        api.cancel_queued_job(third)
    assert conflict.value.status_code == 409
    assert api.active_jobs()[0]["state"] == "running"
