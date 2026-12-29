"""Keep the cache lease live until Whisper exits, including cancellation."""
import asyncio
import json
import shutil
import subprocess
from contextlib import asynccontextmanager

from . import jobs, platforms
from .video_downloads import borrow, cached as cached_video, for_transcription


_ACCESS_ERRORS = {
    "PLATFORM_DENIED", "PLATFORM_RATE_LIMIT", "PLATFORM_VERIFICATION", "LOGIN_REQUIRED",
    "CHALLENGE", "DOWNLOAD_RESTRICTED", "MEDIA_LIMIT",
}


def component_error(code):
    return code.startswith("COMPONENT_") or code in {"ASR_REQUIREMENTS", "BROWSER_UNAVAILABLE"}


def confirms_no_audio(path):
    try:
        probe = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
            "-show_entries", "stream=codec_type", "-of", "json", str(path),
        ], capture_output=True, check=True, timeout=10)
        kinds = {stream["codec_type"] for stream in json.loads(probe.stdout)["streams"]}
        return "video" in kinds and "audio" not in kinds and not probe.stderr.strip()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return False


@asynccontextmanager
async def audio_source(job_id, content, *, local_only=False, subtitle_error="字幕不可用"):
    with platforms.capture_workspace() as scratch:
        async with borrow(content) as cached:
            if cached is not None:
                jobs.progress(job_id, "读取缓存音轨")
                yield cached
                return
            # borrow holds the cache lease even for a video without a usable audio stream.
            video = cached_video(content)
            if video and await asyncio.to_thread(confirms_no_audio, video):
                raise jobs.JobError("NO_AUDIO_TRACK", "视频没有音轨。")
            if local_only:
                raise jobs.JobError("MEDIA_UNAVAILABLE", "本地缓存音轨不可用。")
            try:
                source = await platforms.prepare_video(
                    job_id, {**content, "_scratch": scratch}, audio_only=True,
                )
            except jobs.JobError as audio_error:
                if audio_error.code in _ACCESS_ERRORS:
                    raise jobs.JobError(
                        audio_error.code,
                        f"字幕读取失败（{subtitle_error}）；音频获取受限（{audio_error.message}）",
                        retry=audio_error.retry, wait=audio_error.wait,
                    ) from audio_error
                if component_error(audio_error.code) or audio_error.code == "CACHE_CONFLICT":
                    raise
                jobs.progress(job_id, "获取视频以提取音轨")
                try:
                    video = await for_transcription(content)
                except jobs.JobError as video_error:
                    if component_error(video_error.code):
                        raise
                    code = (video_error.code if video_error.code in _ACCESS_ERRORS | {
                        "CACHE_CONFLICT", "DISK_FULL", "CANCELLED", "REMOVED",
                    } else "VIDEO_DOWNLOAD_FAILED")
                    raise jobs.JobError(
                        code,
                        f"字幕读取失败（{subtitle_error}）；音频获取失败（{audio_error.message}）；视频获取失败（{video_error.message}）",
                        retry=video_error.retry, wait=video_error.wait,
                    ) from video_error
                source = scratch / "transcription-audio.m4a"
                jobs.progress(job_id, "从视频提取音轨")
                if not shutil.which("ffmpeg"):
                    raise jobs.JobError("ASR_REQUIREMENTS", "缺少 FFmpeg，无法提取音轨。")
                try:
                    await extract_audio(video, source)
                except (OSError, TimeoutError) as exc:
                    if isinstance(exc, OSError) and await asyncio.to_thread(confirms_no_audio, video):
                        raise jobs.JobError("NO_AUDIO_TRACK", "视频没有音轨。") from exc
                    raise jobs.JobError(
                        "AUDIO_EXTRACT_FAILED",
                        f"字幕读取失败（{subtitle_error}）；音频获取失败（{audio_error.message}）；已下载视频的音轨无法提取。",
                    ) from exc
            yield source


async def extract_audio(video, source):
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe",
        "-i", str(video), "-map", "0:a:0", "-vn", "-c:a", "aac", str(source),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(process.wait(), timeout=300)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
        raise
    if process.returncode or not source.is_file() or not source.stat().st_size:
        raise OSError("FFmpeg audio extraction failed")
