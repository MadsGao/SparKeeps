"""Keep the cache lease live until Whisper exits, including cancellation."""
from contextlib import asynccontextmanager

from . import jobs, platforms

from .video_downloads import borrow


@asynccontextmanager
async def audio_source(job_id, content, *, local_only=False):
    with platforms.capture_workspace() as scratch:
        async with borrow(content) as cached:
            if cached is not None:
                jobs.progress(job_id, "读取缓存音轨")
                yield cached
                return
            if local_only:
                raise jobs.JobError("MEDIA_UNAVAILABLE", "本地缓存音轨不可用。")
            source = await platforms.prepare_video(job_id, {**content, "_scratch": scratch}, audio_only=True)
            yield source
