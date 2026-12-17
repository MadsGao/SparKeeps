import asyncio
import shutil
import time
from pathlib import Path

import pytest

from lgk import api, covers, db, jobs, library, platforms, speech, transcription_media, video_downloads

URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
VTT = """WEBVTT

00:00.200 --> 00:01.000
开头

00:01.000 --> 00:02.000
开头

00:05.000 --> 00:06.500
结尾
"""


@pytest.fixture
def card(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    receipt = library.submit_url(URL)
    cid = library.receipt_job(receipt)["content_id"]
    with db.connect(write=True) as c:
        c.execute("UPDATE contents SET link_pending=0,card_only=0 WHERE id=?", (cid,))
        c.execute("UPDATE jobs SET state='done',result=? WHERE id=?", (db.pack({"content_id": cid}), receipt))
    return library.get(cid)


def test_tracks_ignore_old_skip_bad_and_keep_repeats(card, monkeypatch):
    stale = db.DATA / "media" / card["id"] / "source.zh-000-old.vtt"
    stale.parent.mkdir(parents=True)
    stale.write_text(VTT.replace("结尾", "旧文稿"))
    with db.connect(write=True) as c:
        c.execute("INSERT INTO transcripts VALUES (?,?,?,?,?,?)", (card["id"], "full", "platform", None, "[]", time.time()))

    async def tracks(*args):
        assert "--skip-download" in args
        root = Path(args[args.index("-o")+1]).parent
        (root / "source.zh-0.vtt").write_text(VTT + "\n00:09.000 --> 00:10.000\n")
        (root / "source.zh-Hans.vtt").write_text(VTT)
        (root / "source.en.vtt").write_text(VTT.replace("结尾", "end"))

    monkeypatch.setattr(platforms, "ytdlp", tracks)
    asyncio.run(library.process("task", card))
    text = library.full_text(card["id"])
    assert (text["engine"], text["language"]) == ("platform", "zh-Hans")
    assert [(s["start"], s["end"], s["text"]) for s in text["segments"]] == [
        (.2, 1, "开头"), (1, 2, "开头"), (5, 6.5, "结尾")]
    assert stale.exists() and not list((db.DATA / "capture-tmp").iterdir())
    monkeypatch.setattr(platforms, "subtitles", lambda *_: pytest.fail("already complete"))
    asyncio.run(library.process("again", card))
    receipt = library.submit_url(URL)
    assert not db.one("SELECT 1 FROM jobs WHERE kind='process'")
    assert api.job_detail(receipt)["capture"]["cover"]["state"] == "queued"


@pytest.mark.parametrize("outcome", ["ok", "failure", "cancel", "restricted", "combined"])
def test_only_owned_scratch_removed(card, monkeypatch, outcome):
    formats = []
    original = db.DATA / "original.mp4"
    original.write_bytes(b"protected")
    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(platforms.shutil, "which", lambda _: "/test")
    async def transfer(*args):
        folder = Path(args[args.index("-o")+1]).parent
        (folder / "segment.part").write_bytes(b"fragment")
        if outcome == "restricted":
            raise jobs.JobError("PLATFORM_VERIFICATION", "登录")
        if "--skip-download" in args:
            return
        formats.append(args[1])
        if args[1] == "ba" and outcome == "combined":
            raise jobs.JobError("NO_FORMAT", "没有音轨")
        (folder / ("audio.m4a" if args[1] == "ba" else "video.mp4")).write_bytes(b"bytes")

    async def transcribe(path, name, *, terms):
        assert path.read_bytes() == b"bytes"
        if outcome == "cancel":
            raise asyncio.CancelledError()
        if outcome == "failure":
            raise jobs.JobError("ASR_FAILED", "失败")
        return [{"text": "文稿", "start": 0, "end": 1}]

    monkeypatch.setattr(platforms, "ytdlp", transfer)
    monkeypatch.setattr(speech, "transcribe", transcribe)
    if outcome == "combined":
        monkeypatch.setattr(video_downloads, "low_space", lambda: False)
        monkeypatch.setattr(platforms, "usable_track", lambda path, audio: not audio)

        async def extract(video, output):
            assert video == video_downloads.cached(library.get(card["id"]))
            output.write_bytes(video.read_bytes())

        monkeypatch.setattr(transcription_media, "extract_audio", extract)

    async def process():
        worker = asyncio.create_task(jobs.work({"video": library.video}))
        try:
            await asyncio.wait_for(library.process("task", card), 5)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    with platforms.capture_workspace() as live:
        (live / "peer.part").touch()
        stale = live.parent / "job-99999999-abcdefgh"
        stale.mkdir()
        (stale / "abandoned.part").touch()
        platforms.clean_interrupted()
        assert not stale.exists()
        if outcome in ("cancel", "failure", "restricted"):
            with pytest.raises(asyncio.CancelledError if outcome == "cancel" else jobs.JobError):
                asyncio.run(process())
            assert not library.full_text(card["id"])
        else:
            asyncio.run(process())
            assert library.full_text(card["id"])["engine"] == "mlx-whisper"
        assert formats == ([] if outcome == "restricted" else ["ba", "bv*+ba/b"] if outcome == "combined" else ["ba"])
        assert list(live.parent.iterdir()) == [live] and (live / "peer.part").exists()
        assert original.read_bytes() == b"protected"
        assert bool(video_downloads.cached(library.get(card["id"]))) == (outcome == "combined")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires media tools")
def test_real_cached_video_unchanged(card, monkeypatch):
    media = db.DATA / "media" / card["id"] / "video.mp4"
    media.parent.mkdir(parents=True)
    shutil.copy(speech.SAMPLE, media)
    monkeypatch.setattr(platforms, "ytdlp", lambda *_: pytest.fail("network"))
    assert asyncio.run(platforms.prepare_video("task", {**card, "media": "video.mp4"}, audio_only=True)) == media
    assert media.read_bytes() == speech.SAMPLE.read_bytes()


@pytest.mark.parametrize("platform,host", [
    ("youtube","i.ytimg.com"), ("bilibili","i0.hdslb.com"), ("x","pbs.twimg.com"),
    ("douyin","p3.douyinpic.com"), ("xhs","sns-webpic.xhscdn.com")
])
def test_corrupt_cover_can_be_replaced(card, monkeypatch, platform, host):
    folder = db.DATA / "covers"
    folder.mkdir()
    (folder / (card["id"] + ".jpeg")).write_bytes(b"corrupt")
    url = "https://" + host + "/cover.jpeg"
    with db.connect(write=True) as c:
        c.execute("UPDATE contents SET platform=?,cover=? WHERE id=?", (platform, url, card["id"]))
    assert not covers.local_cover(card["id"])
    calls = []
    async def download(folder, key, source, referer):
        calls.append((folder, key, source))
        return True
    monkeypatch.setattr(covers, "download", download)
    asyncio.run(covers.fetch("cover", card))
    assert calls == [("covers", card["id"], url)]


def test_resolution_does_not_imply_capture(card):
    result = api.submit(api.Submit(url=URL))
    with db.connect(write=True) as c:
        c.execute("UPDATE jobs SET state='waiting',error_code='ASR_NOT_CONFIGURED',error='请启用转写' WHERE kind='process'")
    status = api.job_detail(result["job_id"])
    assert status["saved"] and status["state"] == "done"
    assert status["capture"]["state"] == "waiting"
    assert status["capture"]["transcript"]["error_code"] == "ASR_NOT_CONFIGURED"
    assert status["capture"]["video"]["state"] == "missing"
    assert library.full(card["id"])["capture"] == status["capture"]


def test_cover_repair_only_when_missing_and_no_newer_failure(card):
    with db.connect(write=True) as c:
        jid = library.enqueue_content(c, "cover", card["id"])
        c.execute("UPDATE jobs SET state='done' WHERE id=?", (jid,))
    library.repair_covers()
    job = jobs.claim(["cover"])
    assert job and job["id"] != jid
    with db.connect(write=True) as c:
        c.execute("UPDATE jobs SET state='failed' WHERE id=?", (job["id"],))
    library.repair_covers()
    assert not jobs.claim(["cover", "process", "submit"])


def test_alignment_confidence_keeps_short_speech():
    weak = {"start": 1.2, "end": 1.42, "probability": .03}
    collapsed = {"start": 1.42, "end": 1.42, "probability": .02}
    assert not speech.reliable_segment({"words": [weak, collapsed]})
    assert speech.reliable_segment({"words": [weak]})
    assert speech.reliable_segment({"words": [{**weak, "probability": .9}, collapsed]})
    assert speech.reliable_segment({"text": "短句"})


def test_local_whisper_alignment(tmp_path, monkeypatch):
    """Optional offline regression with the W3C Sintel trailer and a verified local model."""
    import hashlib
    import os
    import subprocess
    source = os.environ.get("LGK_TEST_SINTEL")
    if not source:
        pytest.skip("set LGK_TEST_SINTEL and LGK_TEST_MODEL to local fixtures")
    assert hashlib.sha256(Path(source).read_bytes()).hexdigest() == (
        "b670602fa00934ca27c4351bb0efe7ea7a07fae57284e44226025eeed7c51254")
    model = Path(os.environ["LGK_TEST_MODEL"])
    monkeypatch.setattr(speech, "model_dir", lambda _: model)
    name = "large-v3-turbo"
    assert speech.installed(name)
    with (model / speech.MODELS[name][2]).open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == speech.MODELS[name][-1]
    segments = asyncio.run(speech.transcribe(source, name))
    assert len(segments) == 4
    for segment, onset in zip(segments, [12, 18, 36, 41], strict=True):
        assert abs(segment["start"] - onset) < 1
    short = tmp_path / "short.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(speech.SAMPLE),
                    "-t", "0.65", str(short)], check=True)
    assert "你好" in asyncio.run(speech.transcribe(short, name))[0]["text"]


@pytest.mark.parametrize("status,code", [(401, "PLATFORM_DENIED"), (403, "PLATFORM_DENIED"),
                                        (429, "PLATFORM_RATE_LIMIT")])
def test_media_refusal_stops_before_alternate(monkeypatch, tmp_path, status, code):
    import httpx
    requests = []

    def response(request):
        requests.append(request.url.host)
        return httpx.Response(status)

    async def page(*args):
        return ["https://first.douyinvod.com/video", "https://next.douyinvod.com/video"]

    client = httpx.AsyncClient
    monkeypatch.setattr(platforms, "on_page", page)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(response)))
    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(platforms.browser_media({"platform": "douyin", "url": "https://www.douyin.com/video/74"}, tmp_path))
    assert exc.value.code == code and not exc.value.retry and not exc.value.wait
    assert requests == ["first.douyinvod.com"] and not list(tmp_path.iterdir())
