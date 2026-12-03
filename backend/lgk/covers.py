import json
from hashlib import sha256
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import httpx

from . import db, jobs, platforms


FORMATS = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
AVATAR_HOSTS = {
    "bilibili": "hdslb.com", "xhs": "xhscdn.com",
    "x": "twimg.com", "youtube": "googleusercontent.com",
}


def local_image(folder, key):
    for extension, mime in FORMATS.items():
        path = db.DATA / folder / f"{key}.{extension}"
        if path.is_file():
            return path, mime
    return None


def local_cover(content_id):
    return local_image("covers", content_id)


def avatar_key(url):
    return sha256(url.encode()).hexdigest()


def cached_avatar_url(url):
    key = avatar_key(url) if url else None
    return f"/api/v1/avatars/{key}" if key and local_image("avatars", key) else None


def with_local_images(content):
    if (content["platform"] == "douyin" or (content["platform"] == "bilibili" and content["kind"] == "video")) and local_cover(content["id"]):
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
    content = db.one("""SELECT id,url,external_id,cover,author_avatar,platform,card_only,kind FROM contents
                     WHERE id=? AND (platform='douyin' OR (platform='bilibili' AND kind='video'))""",
                     (payload["id"],))
    if not content:
        return
    key = content["id"]
    if content["platform"] == "bilibili":
        if local_cover(key):
            return
        jobs.progress(job_id, "获取 B 站封面")
        url = platforms.bilibili_image(content["cover"])
        referer = "https://www.bilibili.com/"
        if url and await download("covers", key, url, referer):
            return
        post = await platforms.get_content(content["url"])
        url = platforms.bilibili_image(post.cover)
        if not url or not await download("covers", key, url, referer):
            raise jobs.JobError("COVER_UNAVAILABLE", "暂时无法获取 B 站封面。", retry=True)
        with db.connect(write=True) as connection:
            connection.execute("UPDATE contents SET cover=? WHERE id=?", (url, key))
        return
    url = platforms.douyin_image(content["cover"])
    avatar = content["author_avatar"]
    jobs.progress(job_id, "获取作品图片")
    cached_cover = local_cover(key) or (url and await download("covers", key, url, "https://www.douyin.com/"))
    if content["card_only"] or content["kind"] != "video":
        if not cached_cover:
            raise jobs.JobError("COVER_UNAVAILABLE", "抖音暂未返回可用的作品封面。", retry=True)
        return
    if not cached_cover or not avatar:
        post = await platforms.douyin_page(content["url"], content["external_id"])
        avatar = post.author_avatar or avatar
        if not cached_cover:
            url = platforms.douyin_image(post.cover)
            cached_cover = url and await download("covers", key, url, "https://www.douyin.com/")
    await cache_avatar("douyin", avatar)
    with db.connect(write=True) as connection:
        connection.execute("UPDATE contents SET cover=coalesce(?,cover),author_avatar=coalesce(?,author_avatar) WHERE id=?",
                           (url if cached_cover else None, avatar, key))
    if not cached_cover:
        raise jobs.JobError("COVER_UNAVAILABLE", "抖音暂未返回可用的作品封面。")


async def download(folder_name, key, url, referer=None):
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            async with client.stream("GET", url, headers={"Referer": referer} if referer else None) as response:
                if not response.is_success:
                    return False
                mime = response.headers.get("content-type", "").split(";", 1)[0]
                extension = next((ext for ext, value in FORMATS.items() if value == mime), None)
                if not extension:
                    return False
                folder = db.DATA / folder_name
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
                        target.hardlink_to(temp.name)
                        return True
    except (httpx.HTTPError, FileExistsError):
        return bool(local_image(folder_name, key))
    return False
