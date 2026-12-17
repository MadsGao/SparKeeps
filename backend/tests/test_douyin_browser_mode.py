import asyncio
import httpx
from types import SimpleNamespace

import pytest

from lgk import agents, api, db, jobs, library, platforms, speech

URL = "https://www.douyin.com/video/123"
MEDIA = "https://v.douyinvod.com/file.mp4"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()


def test_browser_mode_is_explicit_and_cannot_replace_direct(isolated):
    with pytest.raises(jobs.JobError):
        library.submit_url("https://www.youtube.com/watch?v=jNQXAC9IVRw", capture_mode="browser")
    direct = library.submit_url(URL)
    assert library.submission(direct)["capture"]["mode"] == "direct"
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='failed',error_code='PLATFORM_DENIED' WHERE id=?", (direct,))
    with pytest.raises(jobs.JobError):
        library.submit_url(URL, capture_mode="browser")
    assert len(db.rows("SELECT id FROM jobs")) == 1


@pytest.mark.parametrize("control", [{}, {"allow_download": False}, {"prevent_download": True, "prevent_download_type": 2}])
def test_public_video_prefers_h264_despite_download_preferences(control):
    video = {"play_addr_h264": {"url_list": [MEDIA]}, "play_addr": {"url_list": [MEDIA+"2"]}}
    assert platforms.douyin_media_urls({"video_control": control, "video": video}) == [MEDIA]
    with pytest.raises(jobs.JobError):
        platforms.douyin_media_urls({"video": {"play_addr": {"url_list": [
            "https://evil.test/file", "https://v.douyinvod.com:9000/file"]}}})


@pytest.mark.parametrize("field", ["is_private", "private_status", "is_paid", "is_prohibited", "is_drm", "is_encrypted"])
def test_public_media_rejects_protected_work(field):
    item = {"status": {field: True}, "video": {"play_addr": {"url_list": [MEDIA]}}}
    for resolve in (platforms.douyin_media_urls, platforms.douyin_audio):
        with pytest.raises(jobs.JobError) as exc:
            resolve(item)
        assert exc.value.code == "PLATFORM_DENIED"


def test_independent_public_audio_precedes_video(isolated, monkeypatch, tmp_path):
    item = {"video": {"bit_rate_audio": [{"audio_meta": {"url_list": {
        "backup_url": MEDIA + "2", "main_url": MEDIA}}}]}}
    async def download(url, referer, folder, *, audio):
        assert audio and url == MEDIA and referer == URL
        return folder / "audio.m4a"
    monkeypatch.setattr(platforms, "download_video", download)
    monkeypatch.setattr(platforms, "usable_track", lambda path, audio: audio)
    card = {"platform":"douyin", "url":URL, "_douyin_audio":platforms.douyin_audio(item)}
    assert asyncio.run(platforms.prepare_media("task",card,tmp_path,True)).name == "audio.m4a"


@pytest.mark.parametrize("captions", [True, False])
def test_browser_job_uses_tracks_then_allowed_download(isolated, monkeypatch, captions):
    calls = []
    cues = [{"start": 0, "end": 1, "text": "你好"}]

    async def page(url, key):
        return platforms.Content("douyin", key, url, "作品", "作者", "video")

    async def detail(*args):
        return {"aweme_id":"123", "video_control": {"allow_download": not captions},
                "video": {"download_addr": {"url_list": [MEDIA]}}}

    async def ready(*args, **kwargs):
        pass

    async def evaluate(script):
        return [{"language": "zh", "cues": cues}] if captions else []

    async def on_page(platform, role, url, read):
        assert (platform, role, url) == ("douyin", "scout", None)
        return await read(SimpleNamespace(url=URL, evaluate=evaluate,
            locator=lambda _: SimpleNamespace(first=SimpleNamespace(wait_for=ready))))

    async def download(url, referer, folder):
        assert (url, referer) == (MEDIA, URL)
        calls.append("download")
        return folder / "video.mp4"

    async def transcribe(path, model, *, terms):
        calls.append(model)
        return cues

    monkeypatch.setattr(platforms, "douyin_page", page)
    monkeypatch.setattr(platforms, "douyin_detail", detail)
    monkeypatch.setattr(platforms, "check_dialog", ready)
    monkeypatch.setattr(platforms, "on_page", on_page)
    monkeypatch.setattr(platforms, "download_video", download)
    monkeypatch.setattr(platforms, "ytdlp", lambda *args: pytest.fail("unexpected direct request"))
    monkeypatch.setattr(platforms.shutil, "which", lambda _: "/test")
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(speech, "transcribe", transcribe)
    receipt = library.submit_url(URL, capture_mode="browser")
    cid = library.submission(receipt)["content_id"]
    result = asyncio.run(library.resolve_job(receipt, {}))
    from lgk import transcription_media, video_downloads

    async def extract(video, output):
        assert video == video_downloads.cached(library.get(cid))
        output.write_bytes(b"sound")

    async def stored_download(url, referer, folder):
        path = await download(url, referer, folder)
        path.write_bytes(b"video")
        return path

    monkeypatch.setattr(platforms, "download_video", stored_download)
    monkeypatch.setattr(platforms, "usable_track", lambda path, audio: not audio)
    monkeypatch.setattr(video_downloads, "low_space", lambda: False)
    monkeypatch.setattr(transcription_media, "extract_audio", extract)

    async def process():
        worker = asyncio.create_task(jobs.work({"video": library.video}))
        try:
            await asyncio.wait_for(library.process(result["job_id"], {"id": cid}), 5)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(process())
    assert library.capture_status(cid)["mode"] == "browser"
    assert library.full_text(cid)["segments"] == cues
    assert calls == ([] if captions else ["download", "small"])
    assert not list((db.DATA / "capture-tmp").glob("*"))


def test_old_download_preference_does_not_block_video(isolated):
    receipt = library.submit_url(URL, capture_mode="browser")
    cid = library.submission(receipt)["content_id"]
    with db.connect(write=True) as conn:
        task = library.enqueue_content(conn, "process", cid)
        conn.execute("UPDATE jobs SET state='failed',error_code='DOWNLOAD_RESTRICTED' WHERE id=?", (task,))
    assert library.submit_url(URL, capture_mode="browser") == receipt
    assert len(db.rows("SELECT id FROM jobs")) == 2
    with db.connect(write=True) as conn:
        assert library.enqueue_content(conn, "video", cid) != task
    with db.connect(write=True) as conn:
        assert library.enqueue_content(conn, "process", cid) != task


MODAL_ID = "7111111111111111111"
SELF = "https://www.douyin.com/user/self?modal_id=" + MODAL_ID
JINGXUAN = "https://www.douyin.com/jingxuan?modal_id=" + MODAL_ID
CANONICAL = "https://www.douyin.com/video/" + MODAL_ID
PROFILE = "https://www.douyin.com/user/MS4wLjABAAAA-example?modal_id=" + MODAL_ID
SHARE = f"https://www.iesdouyin.com/share/video/{MODAL_ID}/?utm_source=copy"
TRACKED = CANONICAL + "?previous_page=app_code_link"
SHORT = "https://v.douyin.com/example/"


@pytest.mark.parametrize("mode", ["direct", "browser"])
@pytest.mark.parametrize("first,second", [(SELF, CANONICAL), (CANONICAL, SELF),
                                          (JINGXUAN, CANONICAL), (CANONICAL, JINGXUAN),
                                          (PROFILE, CANONICAL), (CANONICAL, PROFILE),
                                          (TRACKED, SHARE), (SHARE, TRACKED)])
def test_douyin_work_normalization_and_receipt(isolated, mode, first, second):
    import json

    receipt = library.submit_url(first, capture_mode=mode)
    assert library.link_identity(first) == library.link_identity(second) == ("douyin", MODAL_ID)
    assert library.submit_url(second, capture_mode=mode) == receipt
    assert db.one("SELECT original_url FROM submissions")["original_url"] == first
    assert db.rows("SELECT url,external_id FROM contents") == [{"url": CANONICAL, "external_id": MODAL_ID}]
    assert json.loads(library.receipt_job(receipt)["payload"])["url"] == CANONICAL
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='done' WHERE id=?", (receipt,))
        conn.execute("UPDATE contents SET link_pending=0,card_only=0")
    assert library.submit_url(second, capture_mode=mode) == receipt
    assert len(db.rows("SELECT id FROM jobs WHERE kind='submit'")) == 1


def test_copied_jingxuan_work_link_normalizes(isolated):
    copied = "https://www.douyin.com/jingxuan?modal_id=7717279055782939923"
    assert library.canonical_submission_url(copied) == "https://www.douyin.com/video/7717279055782939923"


@pytest.mark.parametrize("url", [
    SELF.replace("https:", "http:"), SELF.replace("www.", "v."),
    JINGXUAN.replace("https:", "http:"), JINGXUAN.replace("www.", "v."),
    SELF.replace(".com/", ".com.evil.test/"), SELF.replace("www.", "evil@www."),
    SELF.replace(".com/", ".com:443/"), SELF.replace("/self?", "/self/video/123?"),
    SELF.replace("/self?", "/other?"), SELF.split("?")[0], SELF + "#fragment",
    SELF + "&modal_id=" + MODAL_ID, SELF + "&modal_id=", SELF + "&%6dodal_id=42",
    SELF + "&extra=2", JINGXUAN + "&extra=2", SELF.replace(MODAL_ID, ""), SELF.replace(MODAL_ID, "0" * 19),
    SELF.replace(MODAL_ID, "9" * 19), SELF.replace(MODAL_ID, "１" * 19),
    SELF + "x", SELF.replace(MODAL_ID, "-1"), SELF.replace(MODAL_ID, "12%2F34"),
])
def test_douyin_modal_rejects_invalid_sources(isolated, url):
    with pytest.raises(jobs.JobError):
        library.submit_url(url)
    assert not db.rows("SELECT id FROM jobs")


@pytest.mark.parametrize("url", [
    SHARE.replace("www.iesdouyin.com", "untrusted.iesdouyin.com"),
    CANONICAL.replace("www.douyin.com", "creator.douyin.com"),
    CANONICAL + "/extra", CANONICAL + "?%6dodal_id=123", SHORT + "?modal_id=123",
    "https://v.douyin.com/video/123", SHARE.replace("/share/", "/nested/share/"),
])
def test_douyin_rejects_misleading_work_links(isolated, url):
    with pytest.raises(jobs.JobError):
        library.submit_url(url)
    assert not db.rows("SELECT id FROM jobs")


def mock_douyin_redirects(monkeypatch, destination, status=302):
    client = httpx.AsyncClient
    requests = []

    def response(request):
        requests.append(str(request.url))
        if str(request.url) == SHORT:
            return httpx.Response(302, headers={"location": SHARE})
        assert str(request.url) == SHARE
        return httpx.Response(status, headers={"location": destination})

    monkeypatch.setattr(platforms.httpx, "AsyncClient",
                        lambda **kwargs: client(transport=httpx.MockTransport(response), **kwargs))
    return requests


def test_douyin_short_reaches_canonical_metadata_fallback_and_merges(isolated, monkeypatch):
    requests = mock_douyin_redirects(monkeypatch, TRACKED)

    async def metadata(*args):
        assert args == ("--skip-download", "--dump-single-json", "--", CANONICAL)
        raise jobs.JobError("PLATFORM_FETCH", "metadata unavailable")

    async def page(url, key):
        assert (url, key) == (CANONICAL, MODAL_ID)
        return platforms.Content("douyin", key, url, "作品", "作者", "video")

    monkeypatch.setattr(platforms, "ytdlp", metadata)
    monkeypatch.setattr(platforms, "douyin_page", page)
    direct = library.submit_url(TRACKED)
    short = library.submit_url(SHORT)
    asyncio.run(library.resolve_job(short, {}))
    assert requests == [SHORT, SHARE]
    assert library.receipt_job(direct)["content_id"] == library.receipt_job(short)["content_id"]
    assert db.rows("SELECT url,external_id,capture_mode FROM contents") == [
        {"url": CANONICAL, "external_id": MODAL_ID, "capture_mode": "browser"},
    ]


@pytest.mark.parametrize("destination,status,code", [
    (TRACKED.replace(MODAL_ID, "123"), 302, "LINK_UNAVAILABLE"),
    ("https://evil.test/video/" + MODAL_ID, 302, "LINK_UNAVAILABLE"),
    (TRACKED.replace("https:", "http:"), 302, "LINK_UNAVAILABLE"),
    (TRACKED, 403, "PLATFORM_DENIED"),
])
def test_douyin_short_stops_on_untrusted_or_denied_redirect(isolated, monkeypatch, destination, status, code):
    requests = mock_douyin_redirects(monkeypatch, destination, status)
    with pytest.raises(jobs.JobError) as error:
        asyncio.run(platforms.get_content(SHORT))
    assert error.value.code == code
    assert requests == [SHORT, SHARE]


@pytest.mark.parametrize("source", ["track", "legacy", "unavailable"])
def test_authorized_default_process(isolated, monkeypatch, source):
    from pathlib import Path

    assert not platforms.playback_granted("douyin", MODAL_ID)
    assert not platforms.playback_granted("douyin", "123")
    assert not platforms.playback_granted("x", MODAL_ID)
    calls = []
    cues = [{"start": 0, "end": 1, "text": "文稿"}]

    async def page(url):
        key = platforms.content_id("douyin", url)
        assert (url, key) == (CANONICAL, MODAL_ID)
        return platforms.Content("douyin", key, url, "作品", "作者", "video")

    async def tracks(card, *, download=False, audio_only=False):
        assert not audio_only
        if download:
            if source == "unavailable":
                raise jobs.JobError("MEDIA_UNAVAILABLE", "无下载地址")
            raise jobs.JobError("DOWNLOAD_RESTRICTED", "未允许下载")
        card["_douyin_audio"] = None
        calls.append("tracks")
        return cues if source == "track" else []

    async def transcribe(path, name, *, terms):
        assert Path(path).read_bytes() == b"audio"
        calls.append(name)
        return cues

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected original or extractor request")

    async def extract(*args):
        if "--write-subs" not in args:
            calls.append("audio")
            raise jobs.JobError("NO_FORMAT", "没有独立音轨")

    monkeypatch.setattr(platforms, "get_content", page)
    monkeypatch.setattr(platforms, "douyin_tracks", tracks)
    monkeypatch.setattr(platforms, "usable_track", lambda path, audio: audio)
    monkeypatch.setattr(platforms, "ytdlp", extract)
    monkeypatch.setattr(platforms, "download_video", forbidden)
    monkeypatch.setattr(platforms.shutil, "which", lambda _: "/test")
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(speech, "transcribe", transcribe)
    receipt = api.submit(api.Submit(url=CANONICAL))["job_id"]
    assert not platforms.playback_granted("douyin", MODAL_ID)
    cid = library.submission(receipt)["content_id"]
    task = asyncio.run(library.resolve_job(receipt, {}))["job_id"]
    legacy = db.DATA / "media" / cid / "audio.m4a"
    if source == "legacy":
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"audio")
    if source == "unavailable":
        async def fallback(content):
            assert content["id"] == cid
            calls.append("video")
            raise jobs.JobError("MEDIA_UNAVAILABLE", "无下载地址")

        from lgk import transcription_media
        monkeypatch.setattr(transcription_media, "for_transcription", fallback)
        with pytest.raises(jobs.JobError) as exc:
            asyncio.run(library.process(task, {"id": cid}))
        assert exc.value.code == "VIDEO_DOWNLOAD_FAILED"
        assert "字幕读取失败" in exc.value.message and "视频获取失败" in exc.value.message
        assert calls == ["tracks", "audio", "video"]
        assert not library.full_text(cid)
        assert not list((db.DATA / "capture-tmp").glob("*"))
        return
    asyncio.run(library.process(task, {"id": cid}))
    assert calls == {"track": ["tracks"], "legacy": ["tracks", "small"]}[source]
    assert library.full_text(cid)["segments"] == cues
    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(platforms.prepare_video("test", library.get(cid)))
    assert exc.value.code == "DOWNLOAD_RESTRICTED"
    assert library.capture_status(cid)["transcript"]["state"] == "done"
    assert not legacy.with_name("video.mp4").exists()
    assert legacy.exists() == (source == "legacy")
    assert not list((db.DATA / "capture-tmp").glob("*"))


def test_url_default_resumes_only_restricted_transcript(isolated):
    receipt = library.submit_url(SELF, capture_mode="browser")
    cid = library.submission(receipt)["content_id"]
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='done' WHERE id=?", (receipt,))
        conn.execute("UPDATE contents SET link_pending=0,card_only=0")
        task = library.enqueue_content(conn, "process", cid)
        conn.execute("UPDATE jobs SET state='failed',error_code='PLATFORM_DENIED' WHERE id=?", (task,))
    with pytest.raises(jobs.JobError):
        library.submit_url(SELF)
    assert not platforms.playback_granted("douyin", MODAL_ID)
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET error_code='DOWNLOAD_RESTRICTED' WHERE id=?", (task,))
    assert library.submit_url(SELF) == library.submit_url(CANONICAL) == receipt
    assert len(db.rows("SELECT id FROM jobs WHERE state='queued' AND kind='process'")) == 1
    assert not db.rows("SELECT id FROM jobs WHERE kind='video'")
    assert library.get(cid)["capture_mode"] == "browser"


def test_consent_is_not_inferred_or_carried_to_recreated_card(isolated):
    first = api.submit(api.Submit(url=SELF))
    assert not platforms.playback_granted("douyin", MODAL_ID)
    assert api.submit(api.Submit(url=CANONICAL, local_transcription=True))["job_id"] == first["job_id"]
    assert not platforms.playback_granted("douyin", MODAL_ID)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO douyin_transcription_grants VALUES(?,?,NULL,1)", (first["content_id"], MODAL_ID))
    assert platforms.playback_granted("douyin", MODAL_ID)
    assert not platforms.playback_granted("douyin", "7222222222222222222")
    assert library.submit_url(SELF) == first["job_id"]
    assert len(db.rows("SELECT * FROM douyin_transcription_grants")) == 1
    api.delete_article(first["content_id"])
    assert not db.rows("SELECT * FROM douyin_transcription_grants")
    assert library.submit_url(SELF) != first["job_id"]
    assert not platforms.playback_granted("douyin", MODAL_ID)


@pytest.mark.parametrize("url", ["https://v.douyin.com/abc/", CANONICAL + "?other=1",
                                 CANONICAL.replace("/video/", "/note/"), SELF + "&flag=1",
                                 "https://www.youtube.com/watch?v=jNQXAC9IVRw"])
def test_old_api_parameter_cannot_grant_playback(isolated, url):
    try:
        api.submit(api.Submit(url=url, local_transcription=True))
    except jobs.JobError as exc:
        assert exc.code == "INVALID_CONTENT"
    assert not db.rows("SELECT * FROM douyin_transcription_grants")


def test_explicit_agent_permission_and_reuse(isolated):
    def ctx(name, scopes):
        with db.connect(write=True) as conn:
            conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES(?,?,?,?,1)",
                         (name, name, agents.digest(name), db.pack(scopes)))
        req = SimpleNamespace(headers={"authorization": "Bearer " + name})
        return SimpleNamespace(request_context=SimpleNamespace(request=req))

    ordinary = ctx("ordinary", ["submit", "read", "analysis"])
    trusted = ctx("trusted", ["submit"])
    with pytest.raises(ValueError):
        agents.submit_content(SELF, ctx("reader", ["read"]))
    assert not db.rows("SELECT * FROM contents")
    receipt = agents.submit_content(SELF, trusted)
    assert not platforms.playback_granted("douyin", MODAL_ID)
    for alias in (CANONICAL, PROFILE, JINGXUAN, TRACKED, SHARE):
        assert agents.submit_content(alias, trusted)["job_id"] == receipt["job_id"]
    cid = receipt["content_id"]
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET link_pending=0,card_only=0")
        conn.execute("UPDATE jobs SET state='done',result=?", (db.pack({"content_id": cid}),))
    library.store_transcript(cid, "mlx-whisper", "small", [{"start": 0, "end": 1, "text": "作品"}])
    other = agents.submit_content(SELF, ordinary)
    assert other["content_id"] == cid and other["job_id"] != receipt["job_id"]
    assert agents.submit_content(CANONICAL, ordinary)["job_id"] == other["job_id"]
    assert agents.get_job_status(other["job_id"], ordinary)["capture"]["transcript"]["state"] == "done"
    with pytest.raises(ValueError):
        agents.get_job_status(receipt["job_id"], ordinary)
    assert not db.rows("SELECT * FROM douyin_transcription_grants")
    assert not db.rows("SELECT id FROM jobs WHERE kind='process'")
    assert len(db.rows("SELECT id FROM jobs WHERE kind='submit'")) == 1


@pytest.mark.parametrize("code", ["PLATFORM_DENIED", "PLATFORM_RATE_LIMIT", "CHALLENGE", "LOGIN_REQUIRED"])
def test_consent_does_not_retry_blocked_read(isolated, code):
    receipt = library.submit_url(SELF)
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='failed',error_code=? WHERE id=?", (code, receipt))
    with pytest.raises(jobs.JobError) as exc:
        library.submit_url(SELF)
    assert exc.value.code == code
    assert not platforms.playback_granted("douyin", MODAL_ID)
    assert len(db.rows("SELECT id FROM jobs")) == 1


def test_url_only_modal_uses_matched_public_work(isolated, monkeypatch):
    async def page(url, key):
        assert (url, key) == (CANONICAL, MODAL_ID)
        return platforms.Content("douyin", key, url, "作品", "作者", "video")

    monkeypatch.setattr(platforms, "douyin_page", page)
    receipt = api.submit(api.Submit(url=SELF))
    assert receipt["capture"]["mode"] == "browser"
    result = asyncio.run(library.resolve_job(receipt["job_id"], {}))
    assert result["job_id"] == jobs.claim(["process"])["id"]
    assert not platforms.playback_granted("douyin", MODAL_ID)


@pytest.mark.parametrize("prior", [False, True])
def test_cached_recovery_after_subtitle_denial_never_retries_network(isolated, monkeypatch, prior):
    from lgk import video_downloads
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content("douyin", MODAL_ID, CANONICAL, "作品", "作者", "video"))
        conn.execute("UPDATE contents SET media='video.mp4' WHERE id=?", (cid,))
        job = library.enqueue_content(conn, "process", cid)
        retry = job
        if prior:
            conn.execute("UPDATE jobs SET state='failed',error_code='PLATFORM_DENIED' WHERE id=?", (job,))
            retry = library.enqueue_content(conn, "process", cid)
    media = video_downloads.target(cid)
    media.parent.mkdir(parents=True)
    media.write_bytes(b"cached")

    async def infer(path, model, **kwargs):
        assert path == media and video_downloads._users[cid] == 1
        return [{"start":0, "end":1, "text":"本地音频"}]

    async def denied(*args):
        assert not prior
        raise jobs.JobError("PLATFORM_DENIED", "403")
    monkeypatch.setattr(platforms, "subtitles", denied)
    monkeypatch.setattr(platforms, "prepare_video", lambda *a, **kw: pytest.fail("unexpected media transfer"))
    monkeypatch.setattr(platforms, "usable_track", lambda path, audio: audio and path == media)
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(speech, "transcribe", infer)
    asyncio.run(library.process(retry, {"id":cid}))
    assert library.full_text(cid)["segments"][0]["text"] == "本地音频"
