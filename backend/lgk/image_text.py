import asyncio
import json
from pathlib import Path

from . import covers, db, jobs, platforms


IMAGE_DOMAINS = ("xhscdn.com", "douyinpic.com", "byteimg.com", "douyincdn.com", "twimg.com")
SCRIPT = Path(__file__).with_name("assets") / "recognize-images.swift"


async def recognize(job_id, payload):
    from . import library

    content = library.get(payload["id"])
    image_urls = json.loads(content["images"])
    paths = []
    for index, url in enumerate(image_urls, 1):
        jobs.progress(job_id, f"准备图片 {index}/{len(image_urls)}")
        key = covers.avatar_key(url)
        image = covers.local_image("gallery", key)
        if not image:
            source = next(filter(None, (platforms.cdn_image(url, domain) for domain in IMAGE_DOMAINS)), None)
            if source:
                referer = platforms.HOME[content["platform"]][0] if content["platform"] in {"xhs", "douyin"} else None
                await covers.download("gallery", key, source, referer)
                image = covers.local_image("gallery", key)
        if not image:
            raise jobs.JobError("OCR_IMAGE_MISSING", f"第 {index} 张图暂时无法读取。", retry=True)
        paths.append(str(image[0]))

    jobs.progress(job_id, f"识别 {len(paths)} 张图中的文字")
    try:
        worker = await asyncio.create_subprocess_exec(
            "/usr/bin/swift", str(SCRIPT), *paths,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            output, _ = await asyncio.wait_for(worker.communicate(), timeout=180)
        except (TimeoutError, asyncio.CancelledError):
            worker.kill()
            await worker.wait()
            raise
        if worker.returncode:
            raise ValueError("OCR failed")
        pages = json.loads(output)
    except (OSError, ValueError, TimeoutError) as exc:
        raise jobs.JobError("OCR_FAILED", "本机文字识别暂未完成，请重试。") from exc

    with db.connect(write=True) as connection:
        current = connection.execute("SELECT images FROM contents WHERE id=?", (content["id"],)).fetchone()
        if not current or current["images"] != content["images"]:
            raise jobs.JobError("OCR_IMAGES_CHANGED", "图集已更新，请重新识别。")
        connection.execute("INSERT OR REPLACE INTO image_transcripts VALUES (?,?)", (content["id"], db.pack(pages)))
        library.reindex(connection, content["id"])
        from . import work_ai
        work_ai.enqueue_automatic(connection, content["id"])
