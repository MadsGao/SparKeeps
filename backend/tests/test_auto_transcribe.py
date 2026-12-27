import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from lgk import agents, api, db, jobs, library, platforms, speech, transcription_media, video_downloads

URL = "https://www.douyin.com/video/123"
CUES = [{"start": 0, "end": 1, "text": "OpenAI"}]


@pytest.mark.parametrize("scenario", ["captions", "audio", "video", "manual_video", "both_fail", "refused"])
def test_caption_failure_fallback_and_cache(monkeypatch, scenario):
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("douyin", "123", URL, "标题", "作者", "video"))
        db.set_value(conn, "cache_days", 2)
    calls = []

    async def captions(card):
        if scenario == "captions":
            return CUES
        code = "PLATFORM_DENIED" if scenario == "refused" else "SUBTITLE_FAILED"
        raise jobs.JobError(code, "拒绝读取（403）")

    async def prepare(job, card, *, audio_only=False):
        calls.append("audio" if audio_only else "video")
        if audio_only and scenario != "audio":
            if scenario == "manual_video":
                with db.connect(write=True) as conn:
                    video_downloads.enqueue(conn, cid)
            raise jobs.JobError("NO_FORMAT", "没有独立音轨")
        if scenario == "both_fail":
            raise jobs.JobError("MEDIA_UNAVAILABLE", "没有视频")
        path = (Path(card["_scratch"]) / "audio.m4a" if audio_only else
                video_downloads.current.get().folder / "video.mp4")
        path.write_bytes(b"audio" if audio_only else b"video")
        return path

    async def extract(video, output):
        assert video.read_bytes() == b"video"
        assert video_downloads.cached(library.get(cid)) == video
        calls.append("extract")
        output.write_bytes(b"audio")

    async def transcribe(path, model, *, terms):
        assert path.read_bytes() == b"audio"
        calls.append("whisper")
        return CUES

    monkeypatch.setattr(platforms, "subtitles", captions)
    monkeypatch.setattr(platforms, "prepare_video", prepare)
    monkeypatch.setattr(transcription_media, "extract_audio", extract)
    monkeypatch.setattr(transcription_media.shutil, "which", lambda _: "/test")
    monkeypatch.setattr(video_downloads, "low_space", lambda: False)
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(speech, "transcribe", transcribe)

    async def run():
        worker = asyncio.create_task(jobs.work({"video": library.video}))
        try:
            await asyncio.wait_for(library.process("test", {"id": cid}), 5)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    if scenario in {"both_fail", "refused"}:
        with pytest.raises(jobs.JobError) as error:
            asyncio.run(run())
        assert error.value.code == ("VIDEO_DOWNLOAD_FAILED" if scenario == "both_fail" else "PLATFORM_DENIED")
        assert not library.full_text(cid)
        if scenario == "both_fail":
            assert all(part in error.value.message for part in ("403", "没有独立音轨", "没有视频"))
    else:
        asyncio.run(run())
        assert library.full_text(cid)["engine"] == ("platform" if scenario == "captions" else "mlx-whisper")
    assert calls == {
        "captions": [], "audio": ["audio", "whisper"], "video": ["audio", "video", "extract", "whisper"],
        "manual_video": ["audio", "video", "extract", "whisper"], "both_fail": ["audio", "video"], "refused": [],
    }[scenario]
    assert not list((db.DATA / "capture-tmp").glob("*"))
    card = library.get(cid)
    has_video = scenario in {"video", "manual_video"}
    assert bool(video_downloads.cached(card)) == has_video
    if has_video:
        assert video_downloads.status(cid)["manual"] == (scenario == "manual_video")
        assert len(db.rows("SELECT id FROM jobs WHERE kind='video'")) == 1
        expires = db.one("SELECT media_expires FROM contents WHERE id=?", (cid,))["media_expires"]
        assert video_downloads.cleanup(expires + 1) == len(b"video")
        assert not video_downloads.cached(library.get(cid))


@pytest.mark.parametrize("extra,code", [
    (b"", "SUBTITLE_FAILED"),
    (b"ERROR: private video", "PLATFORM_DENIED"),
])
def test_ytdlp_caption_403_identifies_the_failed_request(monkeypatch, extra, code):
    async def subprocess(*args, **kwargs):
        async def communicate():
            return b"", b"ERROR: Unable to download video subtitles for 'en': HTTP Error 403: Forbidden\n" + extra
        return SimpleNamespace(returncode=1, communicate=communicate)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", subprocess)
    with pytest.raises(jobs.JobError) as error:
        asyncio.run(platforms.ytdlp("--write-subs", "--", URL))
    assert error.value.code == code


def test_caption_lookup_distinguishes_detail_api_denial_from_site_denial(monkeypatch):
    detail = (b"WARNING: [Douyin] 123: Failed to download web detail JSON: HTTP Error 403: Forbidden\n"
              b"ERROR: [Douyin] 123: Fresh cookies (not necessarily logged in) are needed\n")

    async def subprocess(*args, **kwargs):
        async def communicate():
            return b"", detail
        return SimpleNamespace(returncode=1, communicate=communicate)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", subprocess)
    subtitle_args = ("--skip-download", "--write-subs", "--sub-langs", "zh.*,en.*",
                     "--sub-format", "vtt/best", "--convert-subs", "vtt",
                     "-o", "source.%(ext)s", "--", URL)
    with pytest.raises(jobs.JobError) as error:
        asyncio.run(platforms.ytdlp(*subtitle_args))
    assert error.value.code == "PLATFORM_FETCH"
    assert not error.value.retry


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()


@pytest.mark.parametrize("enabled", [None, True, False])
@pytest.mark.parametrize("via_agent", [True, False])
def test_url_only_submission(monkeypatch, enabled, via_agent):
    async def resolve(url):
        return platforms.Content("douyin", "123", url, "OpenAI", "其他作者", "video")

    async def captions(card):
        return CUES

    monkeypatch.setattr(platforms, "get_content", resolve)
    monkeypatch.setattr(platforms, "subtitles", captions)
    with db.connect(write=True) as conn:
        if enabled is not None:
            db.set_value(conn, "auto_transcribe", enabled)
        conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES('id','name',?,?,1)",
                     (agents.digest("test"), db.pack(["submit"])))
    req = SimpleNamespace(headers={"authorization": "Bearer test"})
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=req))
    receipt = agents.submit_content(URL, ctx) if via_agent else api.submit(api.Submit(url=URL))
    cid = receipt["content_id"]
    result = asyncio.run(library.resolve_job(receipt["job_id"], {}))
    assert not db.rows("SELECT * FROM douyin_transcription_grants")
    if enabled is False:
        assert "job_id" not in result
        assert library.capture_status(cid)["transcript"]["state"] == "off"
        with db.connect(write=True) as conn:
            job = library.enqueue_content(conn, "process", cid)
    else:
        job = result["job_id"]
    asyncio.run(library.process(job, {"id": cid}))
    assert library.full_text(cid)["segments"] == CUES
    assert db.one("SELECT count(*) n FROM jobs WHERE dedupe=?", ("analyze:" + cid,))["n"] == 1


@pytest.mark.parametrize("cancel", [False, True])
def test_cache_lease_covers_inference(tmp_path, monkeypatch, cancel):
    cached = tmp_path / "peer.mp4"
    cached.write_bytes(b"owned by cache")
    events = []

    @asynccontextmanager
    async def borrow(content):
        events.append("acquire")
        try:
            yield cached
        finally:
            events.append("release")

    async def captions(card):
        return [{"start": 2, "end": 1, "text": "bad"}]

    async def transcribe(path, model, *, terms):
        assert path == cached and terms == "OpenAI, GitHub"
        events.append("infer")
        if cancel:
            raise asyncio.CancelledError
        return CUES

    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content(
            "douyin", "123", URL, "介绍 OpenAI 和 GitHub", "其他作者", "video"))
    monkeypatch.setattr(transcription_media, "borrow", borrow)
    monkeypatch.setattr(platforms, "subtitles", captions)
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(speech, "transcribe", transcribe)
    job = library.process("test", {"id": cid})
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(job)
    else:
        asyncio.run(job)
    assert events == ["acquire", "infer", "release"]
    assert cached.read_bytes() == b"owned by cache"
    assert not list((db.DATA / "capture-tmp").iterdir())


@pytest.mark.parametrize("code", ["DOWNLOAD_RESTRICTED", "PLATFORM_DENIED", "CHALLENGE", "LOGIN_REQUIRED", "MEDIA_UNAVAILABLE"])
def test_refusal_never_records_player(monkeypatch, tmp_path, code):
    async def tracks(content, *, audio_only=False):
        assert audio_only
        raise jobs.JobError(code, "restricted")

    monkeypatch.setattr(platforms, "douyin_tracks", tracks)
    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(platforms.prepare_media("job", {
            "platform": "douyin", "capture_mode": "browser"
        }, tmp_path, True))
    assert exc.value.code == code


def test_word_alignment_and_names():
    words = [{"word": "OpenAI", "start": 0, "end": 1},
             {"word": " 和", "start": 2, "end": 2.3},
             {"word": " GitHub", "start": 2.3, "end": 3}]
    cues = speech.aligned_segments([
        {"start": 0, "end": 3, "text": "OpenAI 和 GitHub", "words": words},
        {"start": 2.9, "end": 4.1, "text": "后续"}], 4)
    assert cues == [*CUES, {"start": 2, "end": 3, "text": "和 GitHub"},
                    {"start": 3, "end": 4, "text": "后续"}]


def test_title_names_are_local_and_do_not_replace_homophones():
    terms = speech.title_terms("OpenAI GitHub iPhone ChatGPT OpenAI")
    assert terms == "OpenAI, GitHub, iPhone, ChatGPT"
    cues = [{"text": "介绍 open ai、Github 和 iphone。OpenEye openair chat gpt"}]
    assert speech.restore_names(cues, terms)[0]["text"] == "介绍 OpenAI、GitHub 和 iPhone。OpenEye openair ChatGPT"


def test_mcp_url_only_over_http_without_read_or_grant(monkeypatch):
    import json
    import time
    from fastapi.testclient import TestClient
    from lgk import app

    # FastMCP session managers are one-shot. Leave the app's manager for other tests.
    monkeypatch.setattr(agents.server, "_session_manager", None)
    monkeypatch.setattr(app, "mcp_app", agents.server.streamable_http_app())

    async def resolve(url):
        return platforms.Content("douyin", "123", url, "OpenAI", "其他作者", "video")

    async def captions(card):
        return CUES

    async def noop(*args):
        return {}

    monkeypatch.setattr(platforms, "get_content", resolve)
    monkeypatch.setattr(platforms, "subtitles", captions)
    monkeypatch.setattr(library.covers, "fetch", noop)
    monkeypatch.setattr(library, "analyze", noop)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES('id','name',?,?,1)",
                     (agents.digest("test"), db.pack(["submit"])))
    with TestClient(app.application) as client:
        def rpc(method, **params):
            return client.post("/mcp", headers={
                "Authorization": "Bearer test", "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-03-26"
            }, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).json()["result"]

        schema = next(t["inputSchema"] for t in rpc("tools/list")["tools"] if t["name"] == "submit_content")
        assert schema["required"] == ["url"] and "local_transcription" not in schema["properties"]
        def call(name, **arguments):
            response = rpc("tools/call", name=name, arguments=arguments)
            assert not response.get("isError"), response
            return response.get("structuredContent") or json.loads(response["content"][0]["text"])

        receipt = call("submit_content", url=URL)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            status = call("get_job_status", job_id=receipt["job_id"])
            if status["capture"]["transcript"]["state"] == "done":
                break
            time.sleep(.1)
        else:
            pytest.fail("transcript did not finish")
        assert library.full_text(receipt["content_id"])["segments"] == CUES
        assert rpc("tools/call", name="get_content", arguments={"content_id": receipt["content_id"]})["isError"]


def test_sparse_window_redecoded_only_with_same_anchor():
    original = [{"start": 100, "end": 129.98, "text": "今天去图书馆"}]

    def decode(start, end):
        assert (start, end) == (100, 129.98)
        return [{"start": 0, "end": 4, "text": "今天去图书馆"},
                {"start": 6, "end": 16, "text": "读完一本书"},
                {"start": 17, "end": 29, "text": "再回家"}]

    result = speech.recover_sparse_windows(original, decode)
    assert [(s["start"], s["end"]) for s in result] == [(100, 104), (106, 116), (117, 129)]
    original[0]["text"] = "另一段内容"
    assert speech.recover_sparse_windows(original, decode) == original


def test_douyin_share_query_skips_invalid_track_and_rechecks_refusal(monkeypatch, tmp_path):
    item = {"aweme_id": "123", "author": {"uid": "456"}, "video_control": {"allow_download": True}}
    platforms.record_account("douyin", "owner", "ok", "456")

    async def detail(page, url, key):
        assert url == URL
        return item

    async def ready(*a, **kw):
        pass

    async def evaluate(script):
        return [{"language": "zh", "cues": list(reversed([*CUES, {**CUES[0], "start": 2, "end": 4}]))},
                {"language": "en", "cues": CUES}]

    async def on_page(platform, role, url, read, **kw):
        return await read(SimpleNamespace(url=URL, evaluate=evaluate,
            locator=lambda _: SimpleNamespace(first=SimpleNamespace(wait_for=ready))))

    monkeypatch.setattr(platforms, "on_page", on_page)
    monkeypatch.setattr(platforms, "douyin_detail", detail)
    monkeypatch.setattr(platforms, "check_dialog", ready)
    card = {"platform": "douyin", "external_id": "123", "url": URL + "?from=share"}
    assert asyncio.run(platforms.douyin_tracks(card)) == CUES
    assert card["_subtitle_language"] == "en"
    item["video_control"]["allow_download"] = False
    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(platforms.douyin_tracks(card, download=True))
    assert exc.value.code == "MEDIA_UNAVAILABLE"


def test_douyin_tracks_uses_matching_public_rendered_media_when_detail_is_empty(monkeypatch):
    media_url = "https://v3-dy.douyinvod.com/video/tos/cn/tos-cn-v-0000/abc.mp4"

    class Locator:
        first = None

        async def wait_for(self, **kwargs):
            return None

        async def evaluate_all(self, script):
            return media_url

    video = Locator()
    heading = Locator()
    video.first = video
    heading.first = heading

    async def evaluate(_):
        return [{"language": "zh", "cues": CUES}]

    page = SimpleNamespace(
        url=URL,
        evaluate=evaluate,
        locator=lambda selector: heading if selector == "h1" else video,
    )

    async def on_page(platform, role, url, read, **kwargs):
        assert (platform, role, url) == ("douyin", "scout", None)
        return await read(page)

    async def empty_detail(*_):
        return {}

    async def no_dialog(_):
        return None

    monkeypatch.setattr(platforms, "on_page", on_page)
    monkeypatch.setattr(platforms, "douyin_detail", empty_detail)
    monkeypatch.setattr(platforms, "check_dialog", no_dialog)
    card = {"platform": "douyin", "external_id": "123", "url": URL}

    assert asyncio.run(platforms.douyin_tracks(card)) == CUES
    assert card["_douyin_rendered_media"] == media_url
    assert card["_douyin_audio"] is None


def test_douyin_tracks_does_not_accept_untrusted_rendered_media(monkeypatch):
    class Locator:
        first = None

        async def wait_for(self, **kwargs):
            return None

        async def evaluate_all(self, script):
            return "https://douyinvod.com.attacker.example/video.mp4"

    video = Locator()
    video.first = video
    page = SimpleNamespace(url=URL, locator=lambda _: video)

    async def on_page(platform, role, url, read, **kwargs):
        return await read(page)

    async def empty_detail(*_):
        return {}

    async def no_dialog(_):
        return None

    monkeypatch.setattr(platforms, "on_page", on_page)
    monkeypatch.setattr(platforms, "douyin_detail", empty_detail)
    monkeypatch.setattr(platforms, "check_dialog", no_dialog)
    card = {"platform": "douyin", "external_id": "123", "url": URL}

    with pytest.raises(jobs.JobError) as error:
        asyncio.run(platforms.douyin_tracks(card))
    assert error.value.code == "CONTENT_UNAVAILABLE"


def test_url_only_reuses_browser_card_without_switching_reader():
    with db.connect(write=True) as conn:
        db.set_value(conn, "auto_transcribe", False)
    receipt = library.submit_url(URL, capture_mode="browser")
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET link_pending=0,card_only=0")
        conn.execute("UPDATE jobs SET state='done' WHERE id=?", (receipt,))
    assert library.submit_url(URL) == receipt
    assert not db.rows("SELECT id FROM jobs WHERE kind='process'")
    with db.connect(write=True) as conn:
        db.set_value(conn, "auto_transcribe", True)
    assert library.submit_url(URL) == receipt
    assert len(db.rows("SELECT id FROM jobs WHERE kind='process'")) == 1


def test_english_fragments_keep_pauses_and_sentence_boundaries():
    cues = [{"start": 0, "end": .4, "text": "Good"},
            {"start": .4, "end": .9, "text": "morning."},
            {"start": .9, "end": 2, "text": "Go"},
            {"start": 3, "end": 4, "text": "home"}]
    assert speech.join_english_fragments(cues) == [
        {"start": 0, "end": .9, "text": "Good morning."}, *cues[2:]]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("retry", [True, False])
def test_snapshot_survives_delay_duplicate_and_receipt_retry(monkeypatch, enabled, retry):
    async def resolve(url):
        return platforms.Content("douyin", "123", url, "标题", "作者", "video")

    monkeypatch.setattr(platforms, "get_content", resolve)
    with db.connect(write=True) as conn:
        db.set_value(conn, "auto_transcribe", enabled)
        db.set_value(conn, "auto_transcribe_monitored", not enabled)
    saved = api.submit(api.Submit(url=URL))
    cid, jid = saved["content_id"], saved["job_id"]
    with db.connect(write=True) as conn:
        db.set_value(conn, "auto_transcribe", not enabled)
        if retry:
            conn.execute("UPDATE jobs SET state='failed',error_code='PLATFORM_FETCH' WHERE id=?", (jid,))
    if retry:
        api.job_retry(jid)
    assert library.submit_url(URL) == jid
    job = jobs.claim(["submit"])
    assert job["id"] == jid
    result = asyncio.run(library.resolve_job(jid, {}))
    assert asyncio.run(library.resolve_job(jid, {})) == result
    rows = db.rows("SELECT id FROM jobs WHERE kind='process'")
    assert len(rows) == int(enabled)
    stage = library.capture_status(cid)["transcript"]
    assert stage["state"] == ("queued" if enabled else "off")
    if enabled:
        assert stage["id"] == result["job_id"]
        assert api.process(cid)["job_id"] == rows[0]["id"]


def test_blocked_caption_read_does_not_hold_next_work(monkeypatch):
    from fastapi.testclient import TestClient
    from lgk import app
    import threading
    import time

    blocked, release = threading.Event(), threading.Event()

    async def resolve(url):
        return platforms.Content("douyin", url.rsplit("/",1)[-1], url, "标题", "作者", "video")

    async def captions(card):
        if card["external_id"] == "123":
            blocked.set()
            await asyncio.to_thread(release.wait, 8)
        return CUES

    async def noop(*args):
        return {}

    monkeypatch.setattr(agents.server, "_session_manager", None)
    monkeypatch.setattr(app, "mcp_app", agents.server.streamable_http_app())
    monkeypatch.setattr(platforms, "get_content", resolve)
    monkeypatch.setattr(platforms, "subtitles", captions)
    monkeypatch.setattr(library.covers, "fetch", noop)
    monkeypatch.setattr(library, "analyze", noop)
    with TestClient(app.application):
        try:
            first = api.submit(api.Submit(url=URL))
            assert blocked.wait(3)
            second = api.submit(api.Submit(url=URL.replace("123","456")))
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline and not library.full_text(second["content_id"]):
                time.sleep(.05)
            assert library.full_text(second["content_id"])["segments"] == CUES
            assert not library.full_text(first["content_id"])
        finally:
            release.set()


@pytest.mark.parametrize("waiting", [True, False])
def test_video_text_is_committed_before_ai_and_remains_readable(monkeypatch, waiting):
    from lgk import llm, work_ai
    api.set_auto_documents(api.AutoDocuments(edited=False, overview=True, translation=False))

    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("douyin", "123", URL, "作品", "作者", "video"))

    async def captions(content):
        return CUES

    seen = []

    async def offline(purpose, *args, **kwargs):
        seen.append(purpose)
        assert library.full(cid)["transcript"]["segments"] == CUES
        raise jobs.JobError("LLM_NOT_CONFIGURED" if waiting else "LLM_FAILED", "模拟", wait=waiting)

    monkeypatch.setattr(platforms, "subtitles", captions)
    monkeypatch.setattr(llm, "complete", offline)
    monkeypatch.setattr(llm, "complete_stream", offline)

    async def scenario():
        await library.process("process", {"id": cid})
        assert library.full(cid)["transcript"]["segments"] == CUES
        assert not seen
        assert db.one("SELECT created FROM jobs WHERE kind='analyze'")["created"] >= library.full_text(cid)["created"]
        workers = [asyncio.create_task(jobs.work({kind: handler}))
                   for kind, handler in (("analyze", library.analyze), ("work_document", work_ai.generate))]
        try:
            async with asyncio.timeout(4):
                while len(db.rows("SELECT id FROM jobs WHERE state=?", ("waiting" if waiting else "failed",))) < 2:
                    await asyncio.sleep(.05)
            assert sorted(seen) == ["analysis", "polish"]
            detail = library.full(cid)
            assert detail["capture"]["transcript"]["state"] == "done"
            assert detail["transcript"]["segments"] == CUES
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("source", ["cache", "audio", "missing"])
def test_douyin_no_original_download_still_uses_existing_sound(monkeypatch, source):
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("douyin", "123", URL, "作品", "作者", "video"))
        if source == "cache":
            conn.execute("UPDATE contents SET media='video.mp4' WHERE id=?", (cid,))
    local = db.DATA / "media" / cid / ("video.mp4" if source == "cache" else "audio.m4a")
    if source != "missing":
        local.parent.mkdir(parents=True)
        local.write_bytes(b"isolated fixture")

    async def captions(content):
        return []

    async def transcribe(path, name, **kw):
        assert path == local
        return CUES

    def forbidden(*args, **kwargs):
        pytest.fail("no network media permitted")

    monkeypatch.setattr(platforms, "subtitles", captions)
    monkeypatch.setattr(platforms.shutil, "which", lambda _: "/fixture")
    monkeypatch.setattr(platforms, "usable_track", lambda path, audio: audio and path == local)
    async def denied(*args, **kwargs):
        assert source == "missing"
        raise jobs.JobError("PLATFORM_DENIED", "403")
    monkeypatch.setattr(platforms, "ytdlp", denied)
    for attr in ["browser_media", "download_video", "douyin_tracks"]:
        monkeypatch.setattr(platforms, attr, forbidden)
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(speech, "transcribe", transcribe)
    if source == "missing":
        with pytest.raises(jobs.JobError) as error:
            asyncio.run(library.process("job", {"id": cid}))
        assert error.value.code == "PLATFORM_DENIED"
        assert not library.full_text(cid)
        assert not db.one("SELECT id FROM jobs WHERE kind='analyze'")
    else:
        asyncio.run(library.process("job", {"id": cid}))
        assert library.full_text(cid)["segments"] == CUES
        assert local.read_bytes() == b"isolated fixture"
