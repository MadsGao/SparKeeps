import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from lgk import agents, api, components, db, jobs, library, platforms
from lgk.app import browser_login
from lgk.runtime_integrity import tree_hash


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(components, "root", tmp_path / "components")
    monkeypatch.setattr(components, "manifest", {})
    db.initialize()


def link(n):
    return f"https://www.douyin.com/video/{n}"


async def drain():
    worker = asyncio.create_task(jobs.work({"submit": library.resolve_job}))
    try:
        async with asyncio.timeout(15):
            while db.one("SELECT 1 FROM jobs WHERE kind='submit' AND (state='running' OR state='queued' AND due<=?)", (time.time(),)):
                await asyncio.sleep(.01)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


def test_100_third_waits_first_error_restart_and_installer(monkeypatch):
    ids = [library.submit_url(link(i)) for i in range(1,101)]
    assert len(library.list_contents(source="manual")) == 100
    calls = []

    async def fetch(*args):
        calls.append(args[-1])
        if args[-1] == link(3):
            raise jobs.JobError("PLATFORM_FETCH", "cookie=private")
        return b'{"title":"ok"}'

    async def missing(*args):
        raise jobs.JobError("COMPONENT_CAPTURE", "等待", wait=True)

    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        async def install(*args):
            started.set()
            await release.wait()
        jobs.submit("component", {"group":"capture"})
        installer = asyncio.create_task(jobs.work({"component":install}))
        await started.wait()
        await drain()
        assert db.one("SELECT count(*) n FROM jobs WHERE kind='submit' AND state='done'")["n"] == 99
        release.set()
        await asyncio.sleep(.01)
        installer.cancel()
        await asyncio.gather(installer, return_exceptions=True)

    monkeypatch.setattr(platforms, "ytdlp", fetch)
    monkeypatch.setattr(platforms, "douyin_page", missing)
    asyncio.run(run())
    assert calls == [link(i) for i in range(1,101)]
    status = api.job_detail(ids[2])
    assert status["state"] == "waiting" and status["saved"]
    assert status["first_error"] == "PLATFORM_FETCH" and "private" not in str(status)
    jobs.reset_interrupted()
    assert jobs.claim(["submit"]) is None
    assert api.job_detail(ids[-1])["state"] == "done"


def test_duplicate_receipts_and_late_delete(monkeypatch):
    received = api.submit(api.Submit(url=link(42)))
    cid = received["content_id"]
    assert library.submit_url(link(42)) == received["job_id"]
    other = library.submit_url(link(42), "my-agent", "保留备注")
    assert library.receipt_job(other,"my-agent")["content_id"] == cid
    assert library.receipt_job(other,"different") is None
    assert len(db.rows("SELECT * FROM sources")) == 2
    assert len(db.rows("SELECT * FROM jobs")) == 1
    async def late(url):
        api.delete_article(cid)
        return platforms.Content("douyin","42",url,"late","author","video")
    monkeypatch.setattr(platforms, "get_content", late)
    asyncio.run(drain())
    assert not db.one("SELECT 1 FROM contents")
    assert not db.one("SELECT 1 FROM sources")
    with pytest.raises(HTTPException):
        api.job_retry(received["job_id"])
    library.recover_links()
    assert not db.one("SELECT 1 FROM contents")


def test_checkpoint_preserves_ideas_favorites_and_agent_scope(monkeypatch):
    with db.connect(write=True) as c:
        for agent in ("a","b"):
            c.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES(?,?,?,?,?)",
                      (agent,agent,agents.digest(agent),db.pack(["submit"]),time.time()))
    def context(agent):
        req = SimpleNamespace(headers={"authorization":"Bearer "+agent})
        return SimpleNamespace(request_context=SimpleNamespace(request=req))
    receipt = agents.submit_content(link(5),context("a"),"note")["job_id"]
    cid = agents.get_job_status(receipt,context("a"))["content_id"]
    with pytest.raises(ValueError):
        agents.get_job_status(receipt,context("b"))
    with db.connect(write=True) as c:
        library.mark(c,cid,favorite=True)
        library.save_idea(c,cid,"我的编辑")
    async def fetch(url):
        return platforms.Content("douyin","5",url,"标题","作者","video")
    monkeypatch.setattr(platforms,"get_content",fetch)
    assert jobs.claim(["submit"])["id"] == receipt
    asyncio.run(library.resolve_job(receipt,{}))
    jobs.reset_interrupted()
    monkeypatch.setattr(platforms,"get_content",lambda _:pytest.fail("replay"))
    asyncio.run(drain())
    assert library.get(cid)["title"] == "标题" and library.get(cid)["favorite"]
    assert library.ideas(content_id=cid)[0]["text"] == "我的编辑"
    assert db.one("SELECT note FROM sources")["note"] == "note"
    assert agents.get_job_status(receipt,context("a"))["state"] == "done"


def test_upgrade_only_recovers_proven_originals(tmp_path):
    with db.connect(write=True) as c:
        c.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES('a','a','hash',?,1)", (db.pack(["submit"]),))
        for i in [*range(28), *range(6)]:
            jid = jobs.enqueue(c,"submit",dict(url=link(i),agent_id="a" if i!=27 else "unknown",note=None))
            c.execute("UPDATE jobs SET state='waiting',error_code='COMPONENT_CAPTURE' WHERE id=?", (jid,))
        c.execute("INSERT INTO deleted_subscription_posts VALUES('douyin','26',?)", (time.time(),))
        c.execute("UPDATE jobs SET created=?", (time.time(),))
    library.recover_links()
    library.recover_links()
    assert [row["url"] for row in library.list_contents()] == [link(i) for i in reversed(range(26))]
    assert len(list((tmp_path/"backups").iterdir())) == 1
    assert len(db.rows("SELECT 1 FROM sources JOIN jobs USING(id) WHERE jobs.state='waiting'")) == 26
    api.delete_article(db.one("SELECT id FROM contents LIMIT 1")["id"])
    library.recover_links()
    assert len(db.rows("SELECT 1 FROM contents")) == 25
    assert jobs.claim(["submit"]) is None


def test_versioned_reuse_requires_complete_pinned_tree(monkeypatch):
    monkeypatch.setattr(components.platform,"mac_ver",lambda:("14.0",(),"arm64"))
    manifest = {}
    for name in ("driver","browser"):
        root = components.root/name/("a"*64)
        root.mkdir(parents=True)
        (root/".complete").touch()
        (root/"binary").write_text(name)
        manifest[name] = dict(sha256="b"*64, tree=tree_hash(root), minimum="13.5", version=components.CFT_PAIR, arch="arm64")
    monkeypatch.setattr(components, "CFT_TREE", manifest["browser"]["tree"])
    monkeypatch.setattr(components,"manifest",manifest)
    components.require("capture")
    manifest["driver"]["version"] = "2"
    with pytest.raises(jobs.JobError,match="版本"):
        components.require("capture")
    manifest["driver"]["version"] = components.CFT_PAIR
    (components.runtime("driver")/"binary").write_text("damage")
    assert not components.ready("driver")
    manifest["browser"]["minimum"]="15.0"
    assert not components.ready("browser")


def test_login_only_wakes_matching_role(monkeypatch):
    with db.connect(write=True) as c:
        for key in ("douyin:scout","douyin:owner","x:scout"):
            jid = jobs.enqueue(c,"process",{})
            c.execute("UPDATE jobs SET state='waiting',wait_account=?,error_code='LOGIN_REQUIRED' WHERE id=?", (key,jid))
    async def ok(*args):
        return {}
    monkeypatch.setattr(platforms,"login",ok)
    asyncio.run(browser_login("test",{"platform":"douyin","role":"scout"}))
    assert len(db.rows("SELECT * FROM jobs WHERE state='waiting'")) == 2
    assert db.one("SELECT state FROM jobs WHERE wait_account IS NULL")["state"] == "queued"


def test_retry_stagger_keeps_unrelated_first_attempt(monkeypatch):
    for i in range(3):
        library.submit_url(link(i))

    async def command(*args, **kwargs):
        class Process:
            returncode = int(args[-1] != link(2))
            async def communicate(self):
                return b'{"title":"ok"}', b"HTTP Error 503 cookie=redact_me"
        return Process()

    monkeypatch.setattr(asyncio,"create_subprocess_exec",command)
    asyncio.run(drain())
    pending = db.rows("SELECT * FROM jobs WHERE kind='submit' AND state='queued' ORDER BY due")
    assert len(pending) == 2 and pending[1]["due"] >= pending[0]["due"] + 2
    assert pending[0]["first_error"] == "YTDLP_NETWORK" and "redact_me" not in str(pending)
    assert db.one("SELECT title FROM contents WHERE external_id='2'")["title"] == "ok"


def test_download_failure_restart_scoped_resume(monkeypatch):
    receipt = library.submit_url(link(9))
    with db.connect(write=True) as c:
        unrelated = jobs.enqueue(c,"process",{})
        c.execute("UPDATE jobs SET state='waiting',error_code='COMPONENT_CAPTURE' WHERE id=?",(receipt,))
        c.execute("UPDATE jobs SET state='waiting',error_code='ASR_NOT_CONFIGURED' WHERE id=?",(unrelated,))
    manifest = {name:dict(version=components.CFT_PAIR, arch="arm64", minimum="13.5", tree=components.CFT_TREE)
                for name in ("driver","browser")}
    monkeypatch.setattr(components,"manifest",manifest)
    installed = set()
    def install(name, report):
        if name == "browser":
            raise OSError("interrupted")
        installed.add(name)
    monkeypatch.setattr(components,"install_one",install)
    monkeypatch.setattr(components,"ready",installed.__contains__)
    with pytest.raises(jobs.JobError, match="安装未完成"):
        asyncio.run(components.install("test",{"group":"capture"}))
    jobs.reset_interrupted()
    components.resume_ready()
    assert api.job_detail(receipt)["state"] == "waiting"
    monkeypatch.setattr(components,"install_one",lambda name,report:installed.add(name))
    asyncio.run(components.install("test",{"group":"capture"}))
    assert api.job_detail(receipt)["state"] == "queued"
    assert api.job_detail(unrelated)["state"] == "waiting"


def test_short_link_matches_existing_and_only_one_card_survives(monkeypatch):
    post = platforms.Content("douyin","7",link(7),"标题","作者","video")
    with db.connect(write=True) as c:
        cid,_ = library.insert_content(c,post)
    async def fetch(url):
        return post
    monkeypatch.setattr(platforms,"get_content",fetch)
    receipt = library.submit_url("https://v.douyin.com/demo/")
    asyncio.run(drain())
    assert api.job_detail(receipt)["result"]["content_id"] == cid
    assert len(db.rows("SELECT id FROM contents")) == 1


def test_prior_completed_share_with_different_query_is_not_restored():
    with db.connect(write=True) as c:
        c.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES('a','a','hash',?,1)", (db.pack(["submit"]),))
        old = jobs.enqueue(c,"submit",dict(url=link(8)+"?old=1",agent_id="a",note=None))
        current = jobs.enqueue(c,"submit",dict(url=link(8),agent_id="a",note=None))
        c.execute("UPDATE jobs SET state='done' WHERE id=?", (old,))
        c.execute("UPDATE jobs SET state='waiting',error_code='COMPONENT_CAPTURE' WHERE id=?", (current,))
    library.recover_links()
    assert not db.one("SELECT * FROM contents")
    assert not library.receipt_job(current)
    with pytest.raises(HTTPException):
        api.job_retry(current)


@pytest.mark.parametrize("detail,code,account,first", [
    (b"HTTP Error 403: Forbidden\nFresh cookies (not necessarily logged in) are needed",
     "PLATFORM_DENIED", None, "YTDLP_DENIED"),
    (b"HTTP Error 401", "PLATFORM_DENIED", None, "YTDLP_DENIED"),
    (b"HTTP Error 429: timed out", "PLATFORM_RATE_LIMIT", None, "YTDLP_RATE_LIMIT"),
    (b"login required", "LOGIN_REQUIRED", "douyin:scout", "YTDLP_LOGIN"),
    (b"captcha", "CHALLENGE", "douyin:scout", "YTDLP_VERIFICATION"),
    (b"Fresh cookies (not necessarily logged in) are needed", "COMPONENT_SIGNATURE", None, "YTDLP_COOKIES"),
])
def test_access_receipt(monkeypatch, detail, code, account, first, installed_pair):
    calls = []

    async def fake(*args, **kwargs):
        calls.append("extract")
        async def communicate():
            return b"", detail
        return SimpleNamespace(returncode=1, communicate=communicate)

    async def page(*args):
        calls.append("browser")
        raise jobs.JobError("COMPONENT_SIGNATURE", "组件校验失败")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    monkeypatch.setattr(platforms, "douyin_page", page)
    monkeypatch.setattr(agents, "access", lambda *_: {"id": "qa"})
    with db.connect(write=True) as c:
        c.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES(?,?,?,?,?)",
                  ("qa", "test", "fake", '["submit"]', time.time()))
    receipt = agents.submit_content(link(10), None)["job_id"]
    asyncio.run(drain())
    status = agents.get_job_status(receipt, None)
    row, = api.active_jobs()
    assert status["saved"] and row["url"] == link(10)
    assert status["error_code"] == status["capture"]["info"]["error_code"] == row["error_code"] == code
    assert status["first_error"] == first and row["wait_account"] == account
    assert status["state"] == row["state"] == ("waiting" if account else "failed")
    assert calls == (["extract", "browser"] if first == "YTDLP_COOKIES" else ["extract"])
    jobs.resume_account("douyin", "scout")
    assert bool(jobs.claim(["submit"])) == bool(account)


def test_cookie_only_page_success(monkeypatch, installed_pair):
    async def fake(*args, **kwargs):
        async def communicate():
            return b"", b"Fresh cookies (not necessarily logged in) are needed"
        return SimpleNamespace(returncode=1, communicate=communicate)

    async def page(url, key):
        return platforms.Content("douyin", key, url, "公开作品", "作者", "video")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    monkeypatch.setattr(platforms, "douyin_page", page)
    assert asyncio.run(platforms.get_content(link(10))).title == "公开作品"


@pytest.mark.parametrize("text,code", [("验证码登录", None), ("请拖动滑块", "CHALLENGE"), ("登录后观看", "LOGIN_REQUIRED")])
def test_blocking_dialog(text, code):
    from unittest.mock import AsyncMock, Mock
    dialog = SimpleNamespace(is_visible=AsyncMock(return_value=True), inner_text=AsyncMock(return_value=text))
    page = SimpleNamespace(locator=Mock(return_value=SimpleNamespace(all=AsyncMock(return_value=[dialog]))))
    if not code:
        asyncio.run(platforms.check_dialog(page))
    else:
        with pytest.raises(jobs.JobError) as exc:
            asyncio.run(platforms.check_dialog(page))
        assert exc.value.code == code


@pytest.fixture
def installed_pair(monkeypatch):
    monkeypatch.setattr(components, "manifest", {"driver": {}, "browser": {}})
    monkeypatch.setattr(components, "ready", lambda name: True)


def test_installed_pair_still_tries_direct_info_and_subtitles_first(monkeypatch, installed_pair):
    calls = []

    async def direct(*args):
        if "--dump-single-json" in args:
            calls.append("info")
            return b'{"title": "direct"}'
        assert "--write-subs" in args
        calls.append("subtitles")
        folder = Path(args[args.index("-o") + 1]).parent
        (folder / "source.zh.vtt").write_text("WEBVTT\n\n00:00.200 --> 00:01.100\n对白\n")

    monkeypatch.setattr(platforms, "ytdlp", direct)
    monkeypatch.setattr(platforms, "douyin_page", lambda *_: pytest.fail("unnecessary browser"))
    monkeypatch.setattr(platforms, "prepare_video", lambda *a, **kw: pytest.fail("unnecessary media"))
    receipt = library.submit_url(link(28))
    asyncio.run(drain())
    key = library.receipt_job(receipt)["content_id"]
    asyncio.run(library.process("test", {"id": key}))
    assert library.get(key)["title"] == "direct"
    assert library.full_text(key)["segments"][0]["text"] == "对白"
    assert calls == ["info", "subtitles"]


@pytest.mark.parametrize("failure", [None, "PLATFORM_FETCH", "PLATFORM_DENIED", "PLATFORM_RATE_LIMIT"])
def test_installed_pair_audio_order(monkeypatch, tmp_path, installed_pair, failure):
    calls = []

    async def direct(*args):
        calls.append(args[1])
        if failure:
            raise jobs.JobError(failure, failure)
        (tmp_path / "audio.m4a").write_bytes(b"audio")

    async def audio_track(content, *, audio_only):
        assert audio_only
        calls.append("browser")
        return "https://a.douyinvod.com/audio"

    async def download(url, referer, folder, *, audio):
        assert audio and url == "https://a.douyinvod.com/audio"
        calls.append("audio")
        path = folder / "audio.m4a"
        path.write_bytes(b"audio")
        return path

    monkeypatch.setattr(platforms, "ytdlp", direct)
    monkeypatch.setattr(platforms, "douyin_tracks", audio_track)
    monkeypatch.setattr(platforms, "download_video", download)
    monkeypatch.setattr(platforms, "usable_track", lambda path, audio: audio)
    monkeypatch.setattr(platforms, "browser_media", lambda *a, **kw: pytest.fail("full video downloaded"))
    work = platforms.prepare_media("test", {"platform": "douyin", "url": link(28)}, tmp_path, True)
    if failure in {"PLATFORM_DENIED", "PLATFORM_RATE_LIMIT"}:
        with pytest.raises(jobs.JobError, match=failure):
            asyncio.run(work)
    else:
        assert asyncio.run(work).name == "audio.m4a"
    assert calls == (["ba", "browser", "audio"] if failure == "PLATFORM_FETCH" else ["ba"])


def test_old_generic_wait_preserves_link_without_replaying():
    receipt = library.submit_url(link(29))
    with db.connect(write=True) as c:
        c.execute("DELETE FROM migrations WHERE name='028_access_status.sql'")
        c.execute("UPDATE jobs SET state='waiting',error_code='PLATFORM_VERIFICATION',wait_account='douyin:scout'")
    db.initialize()
    jobs.resume_account("douyin", "scout")
    assert jobs.claim(["submit"]) is None
    status = api.job_detail(receipt)
    assert status["saved"] and status["error_code"] == "ACCESS_UNCONFIRMED"


def test_receipt_keeps_intrinsic_video_dimensions(monkeypatch):
    async def resolve(url):
        return platforms.Content("douyin", "71", url, "作品", "作者", "video",
                                 video_width=3840, video_height=2160)

    monkeypatch.setattr(platforms, "get_content", resolve)
    library.submit_url(link(71))
    before = db.one("SELECT id FROM contents WHERE external_id='71'")
    asyncio.run(drain())
    card = db.one("SELECT id, video_width, video_height FROM contents WHERE external_id='71'")
    assert card == dict(before, video_width=3840, video_height=2160)
    assert platforms.video_dimensions({"cover": {"width": 330, "height": 441}}) == (None, None)
    assert platforms.video_dimensions({"width": True, "height": 441}) == (None, None)
    assert platforms.video_dimensions({"width": 720, "height": 1280}) == (720, 1280)


def test_frozen_receipt_order_across_redirects_retries_and_pages(monkeypatch):
    from lgk import reading
    now = time.time()
    monkeypatch.setattr(library, "time", SimpleNamespace(time=lambda: now))
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES(?,?,?,?,?)",
                     ("a", "a", agents.digest("a"), db.pack(["submit"]), now))
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(
        headers={"authorization": "Bearer a"})))
    short = "https://v.douyin.com/test/"
    receipts = [library.submit_url(short)]
    for i in range(1, 10):
        receipts.append(agents.submit_content(link(i), ctx)["job_id"] if i % 2
                        else library.submit_url(link(i)))
    assert library.submit_url(link(2)) == receipts[2]

    def pages():
        return [c["url"] for offset in range(0, 10, 3)
                for c in library.list_contents("today", "manual", 3, offset)]
    assert pages() == [link(i) for i in range(9, 0, -1)] + [short]

    async def fetch(url):
        key = "5" if url == short else url.split("/")[-1]
        return platforms.Content("douyin", key, link(key), key, "作者", "video")

    monkeypatch.setattr(platforms, "get_content", fetch)
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='failed' WHERE id=?", (receipts[2],))
    asyncio.run(drain())
    assert library.submit_url(link(2))
    asyncio.run(drain())
    expected = [link(i) for i in (9, 8, 7, 6, 4, 3, 2, 1, 5)]
    assert pages() == expected
    assert all(not c["link_pending"] for c in library.list_contents())
    with db.connect() as conn:
        conn.execute("VACUUM")
    db.initialize()
    assert pages() == expected
    cid = library.receipt_job(receipts[1])["content_id"]
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET read_at=? WHERE id=?", (now, cid))
    assert link(1) not in pages()
    assert library.list_contents("read")[0]["id"] == cid
    with db.connect(write=True) as conn:
        reading.restore(conn, cid)
    assert pages()[0] == link(1)
    assert [c["url"] for c in library.list_contents()] == expected


def test_detail_extractor_only_falls_back_for_metadata(monkeypatch):
    detail = (b"WARNING: [Douyin] 123: Failed to download web detail JSON: HTTP Error 403: Forbidden\n"
              b"ERROR: [Douyin] 123: Fresh cookies (not necessarily logged in) are needed\n")

    async def fake(*args, **kwargs):
        async def communicate():
            return b"", detail
        return SimpleNamespace(returncode=1, communicate=communicate)

    async def page(url, key):
        assert url == link(123)
        return platforms.Content("douyin", key, url, "作品", "作者", "video")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    monkeypatch.setattr(platforms, "douyin_page", page)
    receipt = library.submit_url(link(123))
    asyncio.run(drain())
    assert library.get(library.receipt_job(receipt)["content_id"])["capture_mode"] == "browser"
    subtitle_args = ("--skip-download", "--write-subs", "--sub-langs", "zh.*,en.*",
                     "--sub-format", "vtt/best", "--convert-subs", "vtt",
                     "-o", "source.%(ext)s", "--", link(123))
    with pytest.raises(jobs.JobError, match="PLATFORM_FETCH"):
        asyncio.run(platforms.ytdlp(*subtitle_args))
    for args in [("-f", "ba"), ("-f", "b")]:
        with pytest.raises(jobs.JobError, match="PLATFORM_DENIED"):
            asyncio.run(platforms.ytdlp(*args, "--", link(123)))
    detail += b"HTTP Error 403: Forbidden\n"
    with pytest.raises(jobs.JobError, match="PLATFORM_DENIED"):
        asyncio.run(platforms.get_content(link(123)))


def test_cached_denied_process_duplicate_only_requeues_asr(monkeypatch):
    from lgk import video_downloads

    async def fetch(url):
        return platforms.Content("douyin", "123", url, "作品", "作者", "video")
    monkeypatch.setattr(platforms, "get_content", fetch)
    receipt = library.submit_url(link(123))
    asyncio.run(drain())
    cid = library.receipt_job(receipt)["content_id"]
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='failed',error_code='PLATFORM_DENIED' WHERE kind='process'")
        conn.execute("UPDATE contents SET media='video.mp4'")
    with pytest.raises(jobs.JobError, match="PLATFORM_DENIED"):
        library.submit_url(link(123))
    path = video_downloads.target(cid)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"cached")
    assert library.submit_url(link(123)) == receipt
    assert library.submit_url(link(123)) == receipt
    assert len(db.rows("SELECT id FROM jobs WHERE kind='process' AND state='queued'")) == 1
    assert db.one("SELECT json_extract(payload,'$.local_only') AS local FROM jobs WHERE kind='process' AND state='queued'")["local"]
    assert len(db.rows("SELECT id FROM jobs WHERE kind='submit'")) == 1


def test_manual_retry_of_denied_process_queues_once_without_running_worker(monkeypatch):
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("douyin", "403", link(403), "作品", "作者", "video"))
        failed = library.enqueue_content(conn, "process", cid)
        conn.execute("UPDATE jobs SET state='failed',error_code='PLATFORM_DENIED',error='403' WHERE id=?", (failed,))
    monkeypatch.setattr(platforms, "subtitles", lambda *_: pytest.fail("retry must stay queued"))
    monkeypatch.setattr(platforms, "prepare_video", lambda *a, **k: pytest.fail("retry must stay queued"))

    result = api.job_retry(failed)

    assert result["job_id"] != failed
    queued = db.one("SELECT state,kind FROM jobs WHERE id=?", (result["job_id"],))
    assert queued["state"] == "queued" and queued["kind"] == "process"
    with pytest.raises(HTTPException) as error:
        api.job_retry(result["job_id"])
    assert error.value.status_code == 409


def test_manual_retry_of_running_process_is_rejected():
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("douyin", "running", link(404), "作品", "作者", "video"))
        running = library.enqueue_content(conn, "process", cid)
        conn.execute("UPDATE jobs SET state='running' WHERE id=?", (running,))
    with pytest.raises(HTTPException) as error:
        api.job_retry(running)
    assert error.value.status_code == 409


def test_short_after_public_page_resolution_deduplicates(monkeypatch):
    async def fetch(url):
        return platforms.Content("douyin", "123", link(123), "作品", "作者", "video", public_page=True)

    monkeypatch.setattr(platforms, "get_content", fetch)
    original = library.submit_url(link(123))
    asyncio.run(drain())
    short = library.submit_url("https://v.douyin.com/one/")
    asyncio.run(drain())
    assert library.receipt_job(short)["content_id"] == library.receipt_job(original)["content_id"]
    assert len(library.list_contents()) == 1


def test_cache_removed_before_worker_after_denial_never_uses_network(monkeypatch):
    from lgk import speech
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("douyin", "123", link(123), "作品", "作者", "video"))
        first = library.enqueue_content(conn, "process", cid)
        conn.execute("UPDATE jobs SET state='failed',error_code='PLATFORM_DENIED' WHERE id=?", (first,))
        retry = library.enqueue_content(conn, "process", cid)
    monkeypatch.setattr(platforms, "subtitles", lambda *_: pytest.fail("denied subtitle"))
    monkeypatch.setattr(platforms, "prepare_video", lambda *a, **k: pytest.fail("unexpected network"))
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    with pytest.raises(jobs.JobError, match="MEDIA_UNAVAILABLE"):
        asyncio.run(library.process(retry, {"id": cid, "local_only": True}))


def test_capture_missing_damaged_and_retry(tmp_path,monkeypatch):
    from playwright._impl import _driver
    root=tmp_path/"browser-engines"
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH",str(root))
    monkeypatch.setattr(platforms.sys,"platform","darwin")
    driver=tmp_path/"driver"
    monkeypatch.setattr(_driver,"compute_driver_executable",lambda:(driver/"node",driver/"package/cli.js"))
    monkeypatch.setattr(components,"driver_revision",lambda _:("mock","mock"))
    checks=[]
    def verify(kind,*args,**kwargs):
        checks.append(kind)
        if kind=="browser":
            raise ValueError("invalid tree")
    async def fail(*args):
        raise jobs.JobError("PLATFORM_FETCH","offline")
    monkeypatch.setattr(components,"verify_runtime",verify)
    monkeypatch.setattr(platforms,"ytdlp",fail)
    monkeypatch.setattr(platforms,"async_playwright",lambda:pytest.fail("unverified runtime executed"))
    receipt=library.submit_url(link(372))
    asyncio.run(drain())
    assert library.receipt_job(receipt)["error_code"]=="COMPONENT_MISSING"
    assert checks==["driver"]
    root.mkdir()
    (root/"partial").touch()
    api.job_retry(receipt)
    asyncio.run(drain())
    assert library.receipt_job(receipt)["error_code"]=="COMPONENT_SIGNATURE"
    assert checks==["driver","driver","browser"]
    async def recovered(url,key):
        return platforms.Content("douyin",key,url,"恢复成功","作者","video")
    monkeypatch.setattr(platforms,"douyin_page",recovered)
    api.job_retry(receipt)
    asyncio.run(drain())
    assert library.receipt_job(receipt)["state"]=="done"
    assert len(db.rows("SELECT id FROM contents"))==1


def test_capture_manifest_damage_resumes_only_after_repair(monkeypatch):
    monkeypatch.setattr(components,"manifest",{"browser":{},"driver":{}})
    monkeypatch.setattr(components,"check_pair",lambda:None)
    monkeypatch.setattr(components,"compatible",lambda _:True)
    receipt=library.submit_url(link(373))
    for state,code in [("missing","COMPONENT_CAPTURE"),("damaged","COMPONENT_CAPTURE_DAMAGED")]:
        monkeypatch.setattr(components,"inspect",lambda _,s=state:(None,s))
        with pytest.raises(jobs.JobError) as exc:
            components.require("capture")
        assert exc.value.code==code and exc.value.wait
        with db.connect(write=True) as c:
            c.execute("UPDATE jobs SET state='waiting',error_code=? WHERE id=?",(code,receipt))
        components.resume_ready("capture")
        assert library.receipt_job(receipt)["state"]=="waiting"
        monkeypatch.setattr(components,"inspect",lambda _:(Path("mock"),"ready"))
        components.resume_ready("capture")
        assert library.receipt_job(receipt)["state"]=="queued"
