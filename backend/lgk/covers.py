import json
import subprocess
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import httpx

from . import db, jobs, platforms


FORMATS = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
AVATAR_HOSTS = {
    "bilibili": "hdslb.com", "xhs": "xhscdn.com",
    "x": "twimg.com", "youtube": "googleusercontent.com",
}


@lru_cache(maxsize=2048)
def decoded(path, fingerprint):
    try:
        raw = path.read_bytes()
        if not (raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or
                (raw.startswith(b"RIFF") and raw[8:12] == b"WEBP")):
            return False
        probe = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                                "-protocol_whitelist", "file,pipe", "-f", "image2pipe", "-i", "pipe:0",
                                "-frames:v", "1", "-vf", "scale=1:1", "-f", "rawvideo", "-"],
                               input=raw, capture_output=True, timeout=5)
        return not probe.returncode and bool(probe.stdout)
    except (OSError, subprocess.TimeoutExpired):
        return False


def valid_image(path):
    try:
        info = path.stat()
        return 0 < info.st_size <= 4 * 1024**2 and decoded(path, (info.st_ino, info.st_size, info.st_mtime_ns))
    except OSError:
        return False


def local_image(folder, key):
    for extension, mime in FORMATS.items():
        path = db.profile_data() / folder / f"{key}.{extension}"
        if path.is_file() and (folder != "covers" or valid_image(path)):
            return path, mime
    return None


def local_cover(content_id, *, binding=None):
    image = local_image("covers", content_id)
    if not image:
        return None
    if binding is None:
        from . import cloud_host, account_cache
        binding = account_cache.binding(content_id) if cloud_host.current.get() else {}
    if slot := binding:
        try:
            if slot["digest"] != sha256(image[0].read_bytes()).hexdigest():
                return None
        except OSError:
            return None
    return image


def avatar_key(url):
    return sha256(url.encode()).hexdigest()


def cached_avatar_url(url):
    key = avatar_key(url) if url else None
    return f"/api/v1/avatars/{key}" if key and local_image("avatars", key) else None


def with_local_images(content, *, binding=None):
    from . import cloud_host, account_cache
    if binding is None:
        binding = account_cache.binding(content["id"]) if cloud_host.current.get() else {}
    if binding:
        content["cover"] = None
    if local_cover(content["id"], binding=binding or {}):
        content["cover"] = f"/api/v1/contents/{content['id']}/cover"
    if content["platform"] == "xhs" and content["kind"] == "image":
        def cached(url):
            if url:
                key = avatar_key(url)
                if local_image("gallery", key):
                    return f"/api/v1/gallery/{key}"
            return url
        content["cover"] = cached(content["cover"])
        if "images" in content:
            content["images"] = [cached(url) for url in content["images"]]
    content["author_avatar"] = cached_avatar_url(content["author_avatar"])
    return content


async def cache_avatar(platform, url):
    url = platforms.safe_media(url)
    if not url:
        return
    if platform == "douyin":
        if not platforms.douyin_image(url):
            return
    else:
        domain = AVATAR_HOSTS[platform]
        parsed = urlsplit(url)
        try:
            if parsed.port not in {None, 443} or not parsed.hostname.endswith("." + domain):
                return
        except ValueError:
            return
    key = avatar_key(url)
    if not local_image("avatars", key):
        await download("avatars", key, url, "https://www.douyin.com/" if platform == "douyin" else None)


async def gallery(job_id, payload):
    row = db.one("SELECT id,url,images FROM contents WHERE id=? AND platform='xhs' AND kind='image'", (payload["id"],))
    if not row:
        return
    images = json.loads(row["images"])
    if not images:
        jobs.progress(job_id, "读取小红书图集")
        post = await platforms.get_content(row["url"])
        images = post.images
        if not images:
            raise jobs.JobError("GALLERY_UNAVAILABLE", "暂时无法读取小红书图集。", retry=True)
        with db.connect(write=True) as connection:
            connection.execute("UPDATE contents SET images=?,cover=? WHERE id=?", (db.pack(images), images[0], row["id"]))
    missing = False
    for index, url in enumerate(images, 1):
        source = platforms.cdn_image(url, "xhscdn.com")
        if source and not local_image("gallery", avatar_key(url)):
            jobs.progress(job_id, f"缓存图集 {index}/{len(images)}")
            if not await download("gallery", avatar_key(url), source, "https://www.xiaohongshu.com/"):
                missing = True
    if missing:
        raise jobs.JobError("GALLERY_UNAVAILABLE", "部分图集图片暂未缓存。", retry=True)


async def fetch(job_id, payload):
    content = db.one("SELECT * FROM contents WHERE id=?", (payload["id"],))
    if not content:
        return
    from . import media_identity, cloud_host
    content = media_identity.resolve(content)
    key, platform = content["id"], content["platform"]
    if payload.get("avatar"):
        post = await platforms.douyin_page(content["url"], content["external_id"])
        if not db.one("SELECT 1 FROM contents WHERE id=?", (key,)):
            return
        await cache_avatar(platform, post.author_avatar)
        with db.connect(write=True) as connection:
            connection.execute("UPDATE contents SET author_avatar=coalesce(author_avatar,?) WHERE id=?",
                               (post.author_avatar, key))
        return
    if local_cover(key):
        return
    if cloud_host.current.get():
        if payload.get("authorized_missing") and (job := db.one(
            "SELECT attempts FROM jobs WHERE id=?", (job_id,)
        )) and job["attempts"] > 3:
            raise jobs.JobError("COVER_UNAVAILABLE", "已达到封面自动补抓次数。")
        import asyncio
        from .account_cache import restore
        if await asyncio.to_thread(restore,key):
            return
        from .account_cache import confirm_missing
        if not await asyncio.to_thread(confirm_missing, key):
            if await asyncio.to_thread(restore, key) or local_cover(key):
                return
            raise jobs.JobError("COVER_PRIVATE", "封面来源需重新确认。", wait=True)
        if platform not in platforms.DOMAINS:
            raise jobs.JobError("COVER_SOURCE","请先核对原帖地址。",wait=True)
    jobs.progress(job_id, "缓存封面")
    domains = {"youtube": "ytimg.com", "bilibili": "hdslb.com", "xhs": "xhscdn.com", "x": "twimg.com"}
    referer = "https://www." + platforms.DOMAINS[platform][0] + "/"
    source = content["cover"]
    for attempt in range(2):
        if attempt:
            if not db.one("SELECT 1 FROM contents WHERE id=?", (key,)):
                return
            if content["card_only"]:
                break
            post = (await platforms.douyin_page(content["url"], content["external_id"])
                    if platform == "douyin" else await platforms.get_content(content["url"]))
            if not db.one("SELECT 1 FROM contents WHERE id=?", (key,)):
                return
            if post.external_id != content["external_id"]:
                break
            source = post.cover
        url = (platforms.douyin_image(source) if platform == "douyin"
               else platforms.cdn_image(source, domains[platform]))
        if url and await download("covers", key, url, referer):
            with db.connect(write=True) as connection:
                connection.execute("UPDATE contents SET cover=? WHERE id=?", (url, key))
            return
    raise jobs.JobError("COVER_UNAVAILABLE", "暂未获得可解码的作品封面。", retry=True)


async def download(folder_name, key, url, referer=None):
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            async with client.stream("GET", url, headers={"Referer": referer} if referer else None) as response:
                if folder_name == "covers":
                    platforms.check_access(response.status_code)
                if not response.is_success:
                    return False
                mime = response.headers.get("content-type", "").split(";", 1)[0]
                extension = next((ext for ext, value in FORMATS.items() if value == mime), None)
                if not extension:
                    return False
                folder = db.profile_data() / folder_name
                folder.mkdir(mode=0o700, exist_ok=True)
                with NamedTemporaryFile(dir=folder, delete_on_close=False) as temp:
                    size = 0
                    async for chunk in response.aiter_bytes(64 * 1024):
                        size += len(chunk)
                        if size > 4 * 1024**2:
                            return False
                        temp.write(chunk)
                    if size:
                        temp.close()
                        target = folder / f"{key}.{extension}"
                        if folder_name == "covers":
                            incoming = Path(temp.name)
                            if not valid_image(incoming):
                                return False
                            with db.connect(write=True) as connection:
                                jobs.require_content(connection, key)
                                if not local_cover(key):
                                    target.unlink(missing_ok=True)
                                    target.hardlink_to(incoming)
                        else:
                            target.hardlink_to(temp.name)
                        return True
    except (httpx.HTTPError, FileExistsError):
        return bool(local_image(folder_name, key))
    return False
