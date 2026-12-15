import asyncio
import hashlib
import json
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import httpx

from . import db, jobs, speech


def clip_key(content_id, url):
    return f"article_video:{content_id}:" + hashlib.sha256(urlsplit(url).path.encode()).hexdigest()


def clip(content_id, index):
    row = db.one("SELECT article FROM contents WHERE id=?", (content_id,))
    blocks = json.loads(row["article"])["blocks"] if row and row["article"] else []
    if not 0 <= index < len(blocks) or blocks[index]["type"] != "video":
        raise jobs.JobError("NOT_FOUND", "找不到这段视频。")
    return blocks[index]["url"]


def attach(content_id, blocks):
    for block in blocks:
        if block["type"] == "video":
            row = db.one("SELECT * FROM jobs WHERE dedupe=? ORDER BY created DESC LIMIT 1",
                         (clip_key(content_id, block["url"]),))
            block["transcription"] = jobs.public(row) if row else None


async def transcribe(job_id, payload):
    url = clip(payload["id"], payload["index"])
    if clip_key(payload["id"], url) != payload["key"] or urlsplit(url).hostname != "video.twimg.com" or urlsplit(url).scheme != "https":
        raise jobs.JobError("VIDEO_CHANGED", "视频来源已变更，请重新打开文章。")
    model = await asyncio.to_thread(speech.verified_model)
    if not model:
        raise jobs.JobError("ASR_NOT_CONFIGURED", "请先在设置中启用本地转写。", wait=True)
    jobs.progress(job_id, "读取内嵌视频")
    with NamedTemporaryFile(suffix=".mp4") as file:
        async with httpx.AsyncClient(timeout=60) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes(65536):
                    file.write(chunk)
                    if file.tell() > 512 * 1024**2:
                        raise jobs.JobError("VIDEO_TOO_LARGE", "此视频超过本地转写大小限制。")
        file.flush()
        jobs.progress(job_id, "识别视频中的语音")
        try:
            return {"segments": await speech.transcribe(file.name, model)}
        except jobs.JobError as exc:
            if exc.code == "NO_SPEECH":
                return {"segments": []}
            raise
