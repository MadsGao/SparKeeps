import asyncio
import json
import re
import sys
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit
from weakref import WeakValueDictionary
from xml.etree import ElementTree

import httpx
import keyring
from playwright.async_api import Error as BrowserError, TimeoutError as BrowserTimeout, async_playwright

from . import components, db, jobs

NAMES = {"bilibili": "B 站", "douyin": "抖音", "xhs": "小红书", "x": "X", "youtube": "YouTube"}
DOMAINS = {
    "bilibili": ("bilibili.com", "b23.tv"),
    "douyin": ("douyin.com", "iesdouyin.com"),
    "xhs": ("xiaohongshu.com", "xhslink.com", "xhslink.cn", "rednote.com"),
    "x": ("x.com", "twitter.com", "t.co"),
    "youtube": ("youtube.com", "youtu.be"),
}
HOME = {
    "bilibili": ("https://www.bilibili.com/", "https://member.bilibili.com/platform/home"),
    "douyin": ("https://www.douyin.com/", "https://creator.douyin.com/creator-micro/home"),
    "xhs": ("https://www.xiaohongshu.com/explore", "https://creator.xiaohongshu.com/"),
    "x": ("https://x.com/home", "https://x.com/home"),
}
COOKIE_NAMES = {
    "bilibili": {"SESSDATA"},
    "douyin": {"sessionid", "sessionid_ss"},
    "xhs": {"web_session", "galaxy_creator_session_id"},
    "x": {"auth_token"},
}
PATTERNS = {
    "bilibili": r"/video/((?:BV|av)[A-Za-z0-9]+)",
    "douyin": r"/(?:video|note)/([0-9]+)",
    "xhs": r"/(?:explore|discovery/item)/([a-f0-9]{24})",
    "x": r"/status/([0-9]+)",
}
POST_LINKS = {
    "bilibili": 'a[href*="/video/BV"], a[href*="/video/av"]',
    "xhs": 'a[href*="/explore/"], a[href*="/discovery/item/"]',
    "x": 'article[data-testid="tweet"] a[href*="/status/"]:has(time)',
}
BrowserLock = asyncio.Lock()
MediaLocks = WeakValueDictionary()
LoginWindows = set()


@dataclass
class Content:
    platform: str
    external_id: str
    url: str
    title: str
    author: str
    kind: str
    description: str = ""
    body: str = ""
    cover: str | None = None
    images: list = field(default_factory=list)
    published: str | None = None
    author_avatar: str | None = None
    article: dict | None = None


def identify(url):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if parsed.scheme in {"http", "https"} and host and not parsed.username and parsed.port in {None, 80, 443}:
            for key, domains in DOMAINS.items():
                if any(host == domain or host.endswith("." + domain) for domain in domains):
                    return key
    except ValueError:
        pass
    raise jobs.JobError("UNSUPPORTED_LINK", "请输入五个平台支持的作品或主页链接。")


def content_id(platform, url):
    parsed = urlsplit(url)
    if platform == "youtube":
        if parsed.hostname == "youtu.be":
            value = parsed.path.strip("/")
        else:
            value = parse_qs(parsed.query).get("v", [""])[0]
            if not value:
                match = re.match(r"/(?:shorts|live|embed)/([^/]+)", parsed.path)
                value = match[1] if match else ""
        return value if re.fullmatch(r"[\w-]{11}", value) else None
    match = re.search(PATTERNS[platform], parsed.path)
    return match[1] if match else None


def cdn_image(value, domain):
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
        if (parts.scheme in {"", "http", "https"} and parts.hostname
                and parts.hostname.endswith("." + domain) and not parts.username
                and parts.port in {None, 443}):
            return parts._replace(scheme="https").geturl()
    except ValueError:
        pass
    return None


def bilibili_image(value):
    return cdn_image(value, "hdslb.com")


def safe_media(value):
    try:
        parsed = urlsplit(value) if isinstance(value, str) else None
        return value if parsed and parsed.scheme == "https" and parsed.hostname and not parsed.username else None
    except ValueError:
        return None


async def expand(url, *, creator_link=False):
    original = identify(url)
    def resolved(link):
        return content_id(original, link) or (
            creator_link and original == "xhs"
            and re.fullmatch(r"/user/profile/[a-f0-9]+/?", urlsplit(link).path)
        )

    if resolved(url):
        return url
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            for _ in range(6):
                async with client.stream("GET", url, headers={"User-Agent": "Mozilla/5.0"}) as response:
                    location = response.headers.get("location")
                    if not response.is_redirect or not location:
                        return url
                    url = urljoin(url, location)
                    if identify(url) != original:
                        break
                    if resolved(url):
                        return url
    except httpx.HTTPError as exc:
        raise jobs.JobError("LINK_UNAVAILABLE", "分享链接暂时无法打开。", retry=True) from exc
    raise jobs.JobError("LINK_UNAVAILABLE", "分享链接跳转超出对应平台。")


async def ytdlp(*args):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
        "--socket-timeout", "15", "--retries", "1", "--fragment-retries", "1", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=300)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode:
        if any(word in stderr.lower() for word in (b"sign in", b"captcha", b"not a bot")):
            raise jobs.JobError("PLATFORM_VERIFICATION", "平台要求登录或验证，请打开原链接检查访问状态。")
        raise jobs.JobError("PLATFORM_FETCH", "下载器无法读取该作品，请检查作品是否公开。")
    return stdout


def profile_dir(platform, role):
    return db.DATA / "browser" / platform / role


def record_account(platform, role, state, identity=None, name=None, error=None):
    with db.connect(write=True) as connection:
        connection.execute(
            """INSERT INTO accounts VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(platform,role) DO UPDATE SET state=excluded.state,
                   identity=coalesce(excluded.identity,accounts.identity),
                   name=coalesce(excluded.name,accounts.name),
                   last_success=coalesce(excluded.last_success,accounts.last_success), error=excluded.error""",
            (platform, role, identity, name, state, time.time() if state == "ok" else None, error),
        )


def x_chrome_path():
    for apps in (Path("/Applications"), Path.home() / "Applications"):
        executable = apps / "Google Chrome.app/Contents/MacOS/Google Chrome"
        if executable.is_file():
            return executable
    raise jobs.JobError("BROWSER_UNAVAILABLE", "请先安装 Google Chrome，再打开 X 登录。")


async def open_context(playwright, platform, role, headless, *, verify_chrome=False):
    folder = profile_dir(platform, role)
    folder.mkdir(parents=True, exist_ok=True)
    options = {"headless": headless, "channel": "chromium", "locale": "zh-CN", "timeout": 20000}
    chrome_folder = folder.with_name(role + "-chrome")
    use_chrome = platform == "x" and (verify_chrome or (chrome_folder / ".lgk-connected").exists())
    if use_chrome:
        folder = chrome_folder
        options.update(executable_path=str(x_chrome_path()), channel="chrome", chromium_sandbox=True,
                       ignore_default_args=["--use-mock-keychain", "--password-store=basic"])
    try:
        return await playwright.chromium.launch_persistent_context(folder, **options)
    except BrowserError as exc:
        if use_chrome:
            raise jobs.JobError("BROWSER_UNAVAILABLE", "请退出灵感库打开的专用 Chrome，再重试。") from exc
        raise jobs.JobError("BROWSER_UNAVAILABLE", "无法启动内置浏览器，请检查安装或关闭同一账号的登录窗口。") from exc


async def visit(page, url):
    await page.goto(url, wait_until="domcontentloaded", timeout=25000)
    await page.locator("body").wait_for(timeout=10000)
    path = urlsplit(page.url).path.lower()
    if any(fragment in path for fragment in ("captcha", "secverify", "/account/access")):
        raise jobs.JobError("CHALLENGE", "平台要求完成验证，请从设置打开登录窗口。")
    if path in {"/login", "/i/flow/login"} or (
        path == "/i/jf/onboarding/web" and parse_qs(urlsplit(page.url).query).get("mode") == ["login"]
    ):
        raise jobs.JobError("LOGIN_REQUIRED", "当前平台页面需要登录。")


def require_browser(platform, role, *, login=False):
    if not components.manifest:
        return
    chrome = platform == "x" and (login or (profile_dir(platform, role).with_name(role + "-chrome") / ".lgk-connected").exists())
    if chrome:
        x_chrome_path()
    components.require("driver" if chrome else "capture")
    import os
    os.environ["LGK_DRIVER_PATH"] = str(components.path("driver") / "driver")
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(components.path("browser"))


async def on_page(platform, role, url, read):
    require_browser(platform, role)
    if (platform, role) in LoginWindows:
        raise jobs.JobError("LOGIN_IN_PROGRESS", "账号正在登录，请完成登录后重试。", retry=True)
    async with BrowserLock, async_playwright() as playwright:
        context = await open_context(playwright, platform, role, True)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            if url:
                await visit(page, url)
            return await read(page)
        except BrowserError as exc:
            raise jobs.JobError("PLATFORM_PAGE", "平台页面未加载或结构已变化，可打开原站检查。", retry=True) from exc
        finally:
            await context.close()


async def login_x_in_chrome(job_id, role):
    folder = profile_dir("x", role).with_name(role + "-chrome")
    folder.mkdir(parents=True, exist_ok=True)
    jobs.progress(job_id, "请在专用 Chrome 登录 X，看到 X 主页后，点左上角红色按钮关闭登录窗口。")
    chrome = str(x_chrome_path())
    # A service restart can leave this role's login window open.
    pid = None
    lock = folder / "SingletonLock"
    if lock.is_symlink():
        candidate = str(lock.readlink()).rsplit("-", 1)[-1]
        if candidate.isdigit():
            ps = await asyncio.create_subprocess_exec(
                "/bin/ps", "-p", candidate, "-o", "command=", stdout=asyncio.subprocess.PIPE,
            )
            command, _ = await ps.communicate()
            if command.decode().strip().startswith(f"{chrome} --user-data-dir={folder} --no-first-run "):
                pid = candidate
    process = None
    if pid is None:
        process = await asyncio.create_subprocess_exec(
            chrome, f"--user-data-dir={folder}", "--no-first-run", "--no-default-browser-check",
            "--disable-background-mode", "--new-window", HOME["x"][0],
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        pid = str(process.pid)
    watcher = await asyncio.create_subprocess_exec(
        "/usr/bin/osascript", "-l", "JavaScript",
        str(Path(__file__).with_name("wait_chrome_close.js")), pid,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        if await watcher.wait():
            raise jobs.JobError("BROWSER_UNAVAILABLE", "无法检测 Chrome 登录窗口，请重新打开登录。")
        if process:
            await process.wait()
    finally:
        if watcher.returncode is None:
            watcher.terminate()
            await watcher.wait()
    jobs.progress(job_id, "正在检查 X 登录状态")
    async with BrowserLock, async_playwright() as playwright:
        context = await open_context(playwright, "x", role, True, verify_chrome=True)
        try:
            if not any(cookie["name"] == "auth_token" and cookie["value"]
                       for cookie in await context.cookies("https://x.com")):
                raise jobs.JobError("LOGIN_REQUIRED", "专用 Chrome 中尚未完成 X 登录，请重新打开。")
        finally:
            await context.close()
    (folder / ".lgk-connected").touch()
    record_account("x", role, "signed_in")
    if role == "scout":
        for creator in db.rows("SELECT id FROM creators WHERE platform='x' AND paused=0"):
            jobs.submit("monitor", {"id": creator["id"], "manual": True}, f"monitor:{creator['id']}")
    return {"platform": "x", "role": role}


async def login(job_id, payload):
    platform, role = payload["platform"], payload["role"]
    require_browser(platform, role, login=True)
    key = platform, role
    jobs.progress(job_id, "等待在浏览器完成登录")
    LoginWindows.add(key)
    try:
        if platform == "x" and sys.platform == "darwin":
            return await login_x_in_chrome(job_id, role)
        async with async_playwright() as playwright:
            context = await open_context(playwright, platform, role, False)
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                known = {cookie["name"]: cookie["value"] for cookie in await context.cookies()
                         if cookie["name"] in COOKIE_NAMES[platform]}
                await page.goto(HOME[platform][role == "owner"], wait_until="domcontentloaded", timeout=25000)
                authenticated = bool(known)
                if known:
                    jobs.progress(job_id, "可在窗口切换账号，完成后关闭")
                for _ in range(120):
                    if page.is_closed():
                        break
                    cookies = {cookie["name"]: cookie["value"] for cookie in await context.cookies()
                               if cookie["name"] in COOKIE_NAMES[platform]}
                    authenticated = bool(cookies)
                    if authenticated and cookies != known:
                        break
                    await asyncio.sleep(2)
                if authenticated:
                    record_account(platform, role, "signed_in")
                    return {"platform": platform, "role": role}
                raise jobs.JobError("LOGIN_REQUIRED", "登录窗口已关闭或超时，请重新打开。")
            finally:
                await context.close()
    except BrowserError as exc:
        raise jobs.JobError("LOGIN_REQUIRED", "登录窗口已关闭或页面无法打开。") from exc
    finally:
        LoginWindows.discard(key)


XHS_STATE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S)
JS_UNDEFINED = re.compile(r'"(?:[^"\\]|\\.)*"|\bundefined\b')


def xhs_note(html, key):
    match = XHS_STATE.search(html)
    if not match:
        return None
    try:
        source = JS_UNDEFINED.sub(lambda part: "null" if part[0] == "undefined" else part[0], match[1])
        state = json.loads(source)
        mobile = ((state.get("noteData") or {}).get("data") or {}).get("noteData")
        desktop = (((state.get("note") or {}).get("noteDetailMap") or {}).get(key) or {}).get("note")
        note = desktop or mobile
        if note and str(note.get("noteId") or key) == key and note.get("type") in {"normal", "video"}:
            return note
    except (AttributeError, ValueError):
        pass
    return None


async def public_xhs_note(url, key):
    parsed = urlsplit(url)
    if not parse_qs(parsed.query).get("xsec_token"):
        return None
    mobile_url = urlunsplit(("https", "www.xiaohongshu.com", "/discovery/item/" + key, parsed.query, ""))
    headers = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1",
        "Accept": "text/html",
        "Referer": "https://www.xiaohongshu.com/",
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(mobile_url, headers=headers)
        if response.status_code in {429, 461, 471}:
            raise jobs.JobError("CHALLENGE", "小红书要求完成访问验证，请从设置打开账号登录。")
        return xhs_note(response.text, key) if response.is_success else None
    except httpx.HTTPError:
        return None


def xhs_published(milliseconds):
    if isinstance(milliseconds, int) and 10**12 <= milliseconds < 10**13:
        return str(milliseconds // 1000)
    return None


def xhs_content(note, url, key):
    images = []
    for image in note.get("imageList") or []:
        if not isinstance(image, dict):
            continue
        options = [image.get("urlDefault"), image.get("url"), image.get("urlPre")]
        options.extend(item.get("url") for item in image.get("infoList") or [] if isinstance(item, dict))
        url_https = next(filter(None, (cdn_image(item, "xhscdn.com") or safe_media(item) for item in options)), None)
        if url_https:
            images.append(url_https)
    body = note.get("desc") or ""
    author = note.get("user") or {}
    return Content(
        "xhs", key, url, note.get("title") or body[:64] or "小红书笔记",
        author.get("nickname") or "",
        "video" if note["type"] == "video" else "image",
        body=body, images=images, cover=images[0] if images else None, published=xhs_published(note.get("time")),
        author_avatar=safe_media(author.get("avatar") or author.get("image")),
    )


def xhs_video_urls(note):
    streams = ((note.get("video") or {}).get("media") or {}).get("stream") or {}
    return [url for codec in ("h264", "h265", "av1") for item in (streams.get(codec) or [])
            for url in [item.get("masterUrl"), *(item.get("backupUrls") or [])] if url]


async def page_content(platform, url, key):
    async def read(page):
        if platform == "x":
            selector = f'article[data-testid="tweet"]:has(a[href*="/status/{key}"]:has(time))'
            article = page.locator(selector).first
            await article.wait_for(timeout=10000)
            body = await article.locator('[data-testid="tweetText"]').all_text_contents()
            author = await article.locator('[data-testid="User-Name"]').all_text_contents()
            images = await article.locator('[data-testid="tweetPhoto"] img').evaluate_all(
                "items => items.map(img => img.src)"
            )
            video = await article.locator("video").count()
            avatars = await article.locator('[data-testid^="UserAvatar-Container"] img').evaluate_all(
                "images => images.map(img => img.currentSrc || img.src)"
            )
            time = await article.locator("time").first.get_attribute("datetime")
            text = "\n".join(body).strip()
            if not (text or images or video):
                raise jobs.JobError("CONTENT_UNAVAILABLE", "帖子正文和媒体不可见。")
            return Content(platform, key, url, text[:64] or "X 帖子", author[0].split("\n")[0] if author else "",
                           "video" if video else "image" if images else "text", body=text,
                           images=[item for item in map(safe_media, images) if item], published=time,
                           author_avatar=next(filter(None, map(safe_media, avatars)), None))
        if platform == "xhs":
            embedded = xhs_note(await page.content(), key)
            if embedded:
                return xhs_content(embedded, url, key)
            if "/404" in page.url:
                raise jobs.JobError("CONTENT_UNAVAILABLE", "小红书提示作品不可见，请用 App 的分享链接或登录后重试。")
            await page.locator("#detail-title, #detail-desc, .note-content").first.wait_for(timeout=12000)
            title = await page.locator("#detail-title").all_text_contents()
            body = await page.locator("#detail-desc").all_text_contents()
            author = await page.locator(".author-container .username").all_text_contents()
            avatars = await page.locator(".author-container img").evaluate_all(
                "images => images.map(img => img.currentSrc || img.src)"
            )
            images = await page.locator(".media-container img, .note-slider-img").evaluate_all(
                "items => items.map(img => img.currentSrc || img.src)"
            )
            images = list(dict.fromkeys(item for item in map(safe_media, images) if item))
            video = await page.locator(".media-container video, video").count()
            text = "\n".join(body)
            return Content(platform, key, url, title[0] if title else text[:64] or "小红书笔记",
                           author[0] if author else "", "video" if video else "image",
                           body=text, images=images, cover=images[0] if images else None,
                           author_avatar=next(filter(None, map(safe_media, avatars)), None))
        raise jobs.JobError("CONTENT_UNAVAILABLE", "平台未返回可读的作品内容。")
    return await on_page(platform, "scout", url, read)


class EmbedText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_paragraph = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "p":
            self.in_paragraph = True
        elif tag == "br" and self.in_paragraph:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "p":
            self.in_paragraph = False

    def handle_data(self, data):
        if self.in_paragraph:
            self.parts.append(data)


async def public_x_content(url, key):
    if not key.isdigit():
        return None
    try:
        process = await asyncio.create_subprocess_exec(
            "curl", "--silent", "--fail", "--max-time", "10", "--max-filesize", "8388608",
            f"https://api.fxtwitter.com/status/{key}", stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        output, _ = await process.communicate()
        if process.returncode:
            return None
        tweet = json.loads(output)["tweet"]
        article = tweet.get("article")
        if not article and str(tweet["id"]) == key:
            target = next((f.get("replacement", "") for f in (tweet.get("raw_text") or {}).get("facets", [])
                           if re.fullmatch(r"https://x\.com/i/article/\d+", f.get("replacement", ""))), None)
            if target:
                intro = re.sub(r"https://t\.co/\w+\s*$", "", tweet.get("text", "")).strip()
                return Content("x", key, url, intro or "X 文章", tweet["author"]["name"], "text",
                               article={"url": target, "intro": intro, "blocks": []})
            media = tweet.get("media") or {}
            body = (tweet.get("text") or "").strip()
            if body and not media.get("videos") and not tweet.get("quote"):
                author = tweet["author"]
                images = [source for photo in media.get("photos", []) if (source := safe_media(photo.get("url")))]
                handle = author.get("screen_name", "")
                canonical = f"https://x.com/{handle}/status/{key}" if re.fullmatch(r"[A-Za-z0-9_]+", handle) else url
                return Content("x", key, canonical, body.splitlines()[0][:100], author["name"], "text",
                               body=body, images=images, cover=images[0] if images else None,
                               published=str(tweet.get("created_timestamp") or ""),
                               author_avatar=safe_media(author.get("avatar_url")))
        if not article or str(tweet["id"]) != key:
            return None
        content = article.get("content") or {}
        entities = {str(e["key"]): e["value"]["data"] for e in content.get("entityMap", [])}
        media = {str(m["media_id"]): m["media_info"] for m in article.get("media_entities", [])}
        blocks = []
        for block in content.get("blocks", []):
            if block["type"] == "atomic":
                for ref in block["entityRanges"]:
                    for item in entities.get(str(ref["key"]), {}).get("mediaItems", []):
                        info = media.get(str(item["mediaId"]), {})
                        variants = [v for v in info.get("variants", []) if v.get("content_type") == "video/mp4" and safe_media(v.get("url"))]
                        if variants:
                            video = max(variants, key=lambda v: v.get("bit_rate", 0))
                            blocks.append({"type": "video", "url": video["url"], "poster": safe_media(info.get("preview_image", {}).get("original_img_url"))})
                        elif image := safe_media(info.get("original_img_url")):
                            blocks.append({"type": "image", "url": image})
            elif block.get("text", "").strip():
                links = [{**r, "url": target} for r in block.get("entityRanges", [])
                         if (target := safe_media(entities.get(str(r["key"]), {}).get("url")))]
                blocks.append({"type": block["type"], "text": block["text"], "styles": block.get("inlineStyleRanges", []), "links": links})
        author = tweet["author"]
        body = "\n".join(b["text"] for b in blocks if "text" in b)
        return Content("x", key, url, article["title"], author["name"], "text", body=body,
                       cover=safe_media((article.get("cover_media") or {}).get("media_info", {}).get("original_img_url")),
                       description=article.get("preview_text") or body[:150], author_avatar=safe_media(author.get("avatar_url")),
                       article={"url": "https://x.com/i/article/" + str(article["id"]), "blocks": blocks,
                                "intro": re.sub(r"https://t\.co/\w+\s*$", "", tweet.get("text", "")).strip()})
    except (OSError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None


async def x_embed(url, key):
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.get("https://publish.x.com/oembed", params={
                "url": url, "omit_script": "true", "dnt": "true",
            })
            response.raise_for_status()
            result = response.json()
        parser = EmbedText()
        parser.feed(result["html"])
        text = "".join(parser.parts).strip()
        if text:
            return Content("x", key, url, text.splitlines()[0][:100], result.get("author_name") or "",
                           "text", body=text)
    except (httpx.HTTPError, KeyError, ValueError):
        pass
    raise jobs.JobError("CONTENT_UNAVAILABLE", "X 未返回可读的公开正文，请在账号登录中连接后重试。")


async def douyin_detail(page, url, key):
    try:
        async with page.expect_response(
            lambda response: response.ok and urlsplit(response.url).hostname == "www.douyin.com"
            and urlsplit(response.url).path == "/aweme/v1/web/aweme/detail/"
            and parse_qs(urlsplit(response.url).query).get("aweme_id") == [key],
            timeout=8000,
        ) as detail:
            await visit(page, url)
        item = (await (await detail.value).json()).get("aweme_detail") or {}
        if str(item.get("aweme_id")) == key:
            return item
    except (BrowserTimeout, ValueError):
        pass
    return {}


async def douyin_page(url, key):
    async def read(page):
        is_note = "/note/" in urlsplit(url).path
        item = {}
        if is_note:
            await visit(page, url)
        else:
            item = await douyin_detail(page, url, key)
        cover = douyin_cover(item, key)
        author = item.get("author") or {}
        heading = page.locator("h1").first
        await heading.wait_for(timeout=12000)
        title = (await heading.inner_text()).strip()
        if not title:
            raise jobs.JobError("CONTENT_UNAVAILABLE", "抖音页面还未返回作品信息。")
        authors = await page.locator('a[href*="/user/MS4"]').all_text_contents()
        video = page.locator('video:not([src*="douyinstatic.com"])').first
        if not cover and await video.count():
            cover = await video.get_attribute("poster")
        images = await page.locator('main img').evaluate_all("images => images.map(image => image.currentSrc)")
        return Content("douyin", key, url, item.get("item_title") or title,
                       author.get("nickname") or next((a.strip() for a in authors if a.strip()), ""),
                       "image" if is_note else "video", description=item.get("desc") or title,
                       cover=safe_media(cover), images=[item for item in map(safe_media, images) if item]
                       if is_note else [], author_avatar=douyin_avatar(author))

    return await on_page("douyin", "scout", None, read)


def douyin_avatar(author):
    for field in ("avatar_thumb", "avatar_medium", "avatar_larger"):
        urls = (author.get(field) or {}).get("url_list") or []
        for url in urls:
            if douyin_image(url):
                return url
    return None


def douyin_image(url):
    if not safe_media(url):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.port in {None, 443} and any(
            parsed.hostname.endswith("." + domain) for domain in ("douyinpic.com", "byteimg.com", "douyincdn.com")
        ):
            return url
    except ValueError:
        pass
    return None


def douyin_cover(item, key):
    if str(item.get("aweme_id")) != key:
        return None
    video = item.get("video") or {}
    for name in ("cover", "origin_cover", "cover_original_scale"):
        urls = (video.get(name) or {}).get("url_list") or []
        for url in urls:
            if douyin_image(url):
                return url
    return None


async def public_video_avatar(platform, key):
    if platform == "bilibili":
        url = f"https://www.bilibili.com/video/{key}"
        marker = r"window\.__INITIAL_STATE__\s*=\s*"
    else:
        url = f"https://www.youtube.com/watch?v={key}"
        marker = r'"videoOwnerRenderer"\s*:\s*'
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
            response.raise_for_status()
        match = re.search(marker, response.text)
        if not match:
            return None
        data, _ = json.JSONDecoder().raw_decode(response.text, match.end())
        if platform == "bilibili":
            video = data.get("videoData") or {}
            return safe_media((video.get("owner") or {}).get("face")) if video.get("bvid") == key else None
        thumbnails = (data.get("thumbnail") or {}).get("thumbnails") or []
        return next(filter(None, (safe_media(thumb.get("url")) for thumb in thumbnails)), None)
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


async def get_content(url):
    url = await expand(url)
    platform = identify(url)
    key = content_id(platform, url)
    if not key:
        if platform == "xhs" and urlsplit(url).path in {"/login", "/404", "/explore"}:
            raise jobs.JobError("CONTENT_UNAVAILABLE", "当前小红书分享链接没有返回作品，请在 App 里重新复制分享链接。")
        raise jobs.JobError("INVALID_CONTENT", "该链接未指向可识别的单条作品。")
    if platform == "xhs":
        note = await public_xhs_note(url, key)
        return xhs_content(note, url, key) if note else await page_content(platform, url, key)
    if platform == "x":
        article = await public_x_content(url, key)
        if article:
            return article
        account = db.one("SELECT state FROM accounts WHERE platform='x' AND role='scout'")
        if account and account["state"] in {"signed_in", "ok"}:
            try:
                return await page_content(platform, url, key)
            except jobs.JobError as exc:
                if exc.code == "CHALLENGE":
                    raise
        return await x_embed(url, key)
    try:
        result = json.loads(await ytdlp("--skip-download", "--dump-single-json", "--", url))
        title = result["title"]
    except jobs.JobError:
        if platform == "douyin":
            return await douyin_page(url, key)
        if platform != "youtube":
            raise
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"})
        if not response.is_success:
            raise
        result = response.json()
        title = result["title"]
    if platform == "bilibili" and str(result.get("id", "")).startswith("BV"):
        key = result["id"]
    avatar = safe_media(result.get("uploader_avatar") or result.get("channel_avatar"))
    if not avatar and platform in {"bilibili", "youtube"}:
        avatar = await public_video_avatar(platform, key)
    return Content(platform, key, url, title, result.get("uploader") or result.get("author_name", ""), "video",
                   description=result.get("description") or "",
                   cover=(bilibili_image(result.get("thumbnail")) if platform == "bilibili" else
                          safe_media(result.get("thumbnail") or result.get("thumbnail_url"))),
                   published=result.get("upload_date"),
                   author_avatar=avatar)


def creator_share_url(text):
    for match in re.finditer(r"""https?://[^\s<>"'`，。；、！？：）】》」』]+""", text, re.IGNORECASE):
        url = match.group().rstrip(".,;!?)]")
        try:
            identify(url)
        except jobs.JobError:
            continue
        return url
    raise jobs.JobError("CREATOR_LINK", "请粘贴博主主页链接，或完整复制平台的分享文案。")


async def creator(share):
    url = creator_share_url(share)
    platform = identify(url)
    url = await expand(url, creator_link=True)
    if content_id(platform, url):
        raise jobs.JobError("CREATOR_LINK", "这条分享链接指向作品，请从博主主页复制分享链接。")
    path = urlsplit(url).path.strip("/")
    if platform == "youtube":
        match = re.match(r"channel/(UC[\w-]{22})(?:/|$)", path)
        if match:
            return platform, match[1], url
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(url)
        match = re.search(r'<meta\s+itemprop="channelId"\s+content="(UC[\w-]{22})"', response.text)
        if not match:
            match = re.search(r'"externalId"\s*:\s*"(UC[\w-]{22})"', response.text)
        if match:
            return platform, match[1], f"https://www.youtube.com/channel/{match[1]}"
    else:
        patterns = {"bilibili": r"([0-9]+)(?:/|$)", "douyin": r"(?:share/)?user/([\w-][\w.-]*)(?:/|$)",
                    "xhs": r"user/profile/([a-f0-9]+)(?:/|$)", "x": r"([A-Za-z0-9_]{1,15})(?:/|$)"}
        match = re.match(patterns[platform], path)
        if match:
            identity = match[1]
            if platform == "bilibili":
                url = f"https://space.bilibili.com/{identity}/video"
            if platform == "douyin":
                url = f"https://www.douyin.com/user/{identity}"
            if platform == "x":
                identity = identity.lower()
                url = f"https://x.com/{identity}"
            return platform, identity, url
    raise jobs.JobError("CREATOR_LINK", "未识别到博主主页，请打开主页后复制完整链接。")


def douyin_profile_cards(payload, identity):
    cards = {}
    for item in payload["aweme_list"]:
        author = item.get("author") or {}
        key = str(item.get("aweme_id", ""))
        if author.get("sec_uid") != identity or not re.fullmatch(r"[0-9]+", key):
            continue
        photos = [
            url for image in item.get("images") or []
            if (url := next((url for url in image.get("url_list") or [] if douyin_image(url)), None))
        ]
        kind = "image" if item.get("images") else "video"
        path = "note" if kind == "image" else "video"
        description = item.get("desc") or ""
        published = item.get("create_time")
        cards[key] = Content(
            "douyin", key, f"https://www.douyin.com/{path}/{key}",
            item.get("item_title") or description or f"作品 {key}", author.get("nickname") or "",
            kind, description=description, cover=douyin_cover(item, key) or next(iter(photos), None),
            images=photos, published=str(published) if published else None, author_avatar=douyin_avatar(author),
        )
    return list(cards.values())[:20]


async def douyin_creator_posts(identity, url):
    def matches(response):
        target = urlsplit(response.url)
        return (response.ok and target.hostname == "www.douyin.com"
                and target.path.rstrip("/") == "/aweme/v1/web/aweme/post"
                and parse_qs(target.query).get("sec_user_id") == [identity])

    async def read(page):
        profile_response = asyncio.get_running_loop().create_future()

        def remember_profile(response):
            target = urlsplit(response.url)
            if (not profile_response.done() and response.ok and target.hostname == "www.douyin.com"
                    and target.path.rstrip("/") == "/aweme/v1/web/user/profile/other"
                    and parse_qs(target.query).get("sec_user_id") == [identity]):
                profile_response.set_result(response)

        page.on("response", remember_profile)
        try:
            async with page.expect_response(matches, timeout=12000) as posts:
                await visit(page, url)
            payload = await (await posts.value).json()
            if payload.get("status_code") == 0 and isinstance(payload.get("aweme_list"), list):
                cards = douyin_profile_cards(payload, identity)
                heading = await page.locator("h1").first.text_content(timeout=3000)
                name = next((card.author for card in cards if card.author), None) or (heading or "").strip() or identity
                if cards or (not payload["aweme_list"] and payload.get("has_more") == 0):
                    author = next((v.get("author") or {} for v in payload["aweme_list"]
                                   if (v.get("author") or {}).get("sec_uid") == identity), {})
                    try:
                        response = await asyncio.wait_for(profile_response, timeout=3)
                        profile = (await response.json()).get("user") or {}
                        if profile.get("sec_uid") == identity:
                            author = {**author, **profile}
                    except (TimeoutError, BrowserError, ValueError):
                        pass
                    bio = author.get("signature") or await page.evaluate(
                        """() => document.querySelector('[data-e2e="user-signature"]')?.innerText"""
                    )
                    return name, cards, bio, douyin_avatar(author)
        except (BrowserTimeout, ValueError):
            pass
        cookies = await page.context.cookies("https://www.douyin.com/")
        if not any(cookie["name"] in COOKIE_NAMES["douyin"] for cookie in cookies):
            raise jobs.JobError("CREDENTIAL_MISSING", "未检测到抖音浏览账号的登录凭据。")
        raise jobs.JobError("MONITOR_EMPTY", "抖音暂未返回能核对作者的作品，请稍后重试。", retry=True)

    return await on_page("douyin", "scout", None, read)


async def bilibili_creator_posts(identity, url):
    def matches(response, path):
        target = urlsplit(response.url)
        return (response.ok and target.hostname == "api.bilibili.com" and target.path == path
                and parse_qs(target.query).get("mid") == [identity])

    async def read(page):
        async with page.expect_response(lambda r: matches(r, "/x/space/wbi/arc/search")) as videos:
            async with page.expect_response(lambda r: matches(r, "/x/space/wbi/acc/info")) as account:
                await visit(page, url)
        profile = (await (await account.value).json()).get("data") or {}
        payload = await (await videos.value).json()
        entries = ((payload.get("data") or {}).get("list") or {}).get("vlist")
        if not isinstance(entries, list) or str(profile.get("mid")) != identity:
            raise jobs.JobError("MONITOR_EMPTY", "B 站暂未返回可核对的博主资料和投稿。", retry=True)
        name = profile.get("name") or identity
        avatar = bilibili_image(profile.get("face"))
        posts = []
        for entry in entries:
            key = entry.get("bvid") or ""
            if str(entry.get("mid")) != identity or not re.fullmatch(r"BV[0-9A-Za-z]+", key):
                continue
            posts.append(Content("bilibili", key, f"https://www.bilibili.com/video/{key}/",
                                 entry.get("title") or key, name, "video", cover=bilibili_image(entry.get("pic")),
                                 published=str(entry["created"]) if entry.get("created") else None,
                                 author_avatar=avatar))
        return name, posts[:20], profile.get("sign"), avatar

    return await on_page("bilibili", "scout", None, read)


def x_api_token():
    return keyring.get_password("lingganku", db.credential_key("x-api"))


async def x_api_read(client, path, params):
    try:
        response = await client.get(path, params=params)
        if response.is_error:
            message = {
                401: "X API 令牌无效，请在设置中更新 Bearer Token。",
                402: "X API 额度不足，请检查开发者账户余额。",
                403: "X API 拒绝读取，请检查应用权限及账号可见性。",
                404: "X API 找不到这个博主，请检查用户名。",
                429: "X API 已达到频率限制，请稍后重试。",
            }.get(response.status_code, f"X API 读取失败（{response.status_code}）。")
            raise jobs.JobError("X_API_INVALID" if response.status_code == 401 else "X_API_ERROR", message,
                                retry=response.status_code == 429 or response.status_code >= 500)
        result = response.json()
        if result.get("errors") and not result.get("data"):
            raise jobs.JobError("X_API_ERROR", "X API 未返回可读取的数据，请检查账号及应用权限。")
        return result
    except (httpx.HTTPError, ValueError) as exc:
        raise jobs.JobError("X_API_ERROR", "暂时无法读取 X API，请稍后重试。", retry=True) from exc


def x_api_client(token):
    return httpx.AsyncClient(base_url="https://api.x.com/2/", timeout=15,
                             headers={"Authorization": f"Bearer {token}"})


async def x_api_creator_posts(identity, token):
    async with x_api_client(token) as client:
        lookup = await x_api_read(client, f"users/by/username/{identity}", {"user.fields": "description,profile_image_url"})
        user = lookup.get("data") or {}
        if not user.get("id") or not user.get("username"):
            raise jobs.JobError("X_API_ERROR", "X API 未返回博主资料。")
        result = await x_api_read(client, f"users/{user['id']}/tweets", {
            "max_results": 20, "exclude": "retweets,replies", "tweet.fields": "created_at,note_tweet,attachments",
            "expansions": "attachments.media_keys", "media.fields": "type,url,preview_image_url",
        })
    name = user.get("name") or user["username"]
    avatar = safe_media(user.get("profile_image_url"))
    media = {m["media_key"]: m for m in result.get("includes", {}).get("media", [])}
    posts = []
    for tweet in result.get("data", []):
        body = (tweet.get("note_tweet") or {}).get("text") or tweet.get("text") or ""
        attached = [media[k] for k in tweet.get("attachments", {}).get("media_keys", []) if k in media]
        images = [url for m in attached if m["type"] == "photo" and (url := safe_media(m.get("url")))]
        video = next((m for m in attached if m["type"] in {"video", "animated_gif"}), None)
        cover = safe_media(video.get("preview_image_url")) if video else next(iter(images), None)
        key = tweet["id"]
        posts.append(Content("x", key, f"https://x.com/{user['username']}/status/{key}",
                             body.splitlines()[0][:100] if body else "X 帖子", name, "video" if video else "text",
                             body=body, images=images, cover=cover, published=tweet.get("created_at"), author_avatar=avatar))
    return name, posts, user.get("description"), avatar


async def creator_posts(platform, identity, url):
    if platform == "x":
        token = await asyncio.to_thread(x_api_token)
        if not token:
            raise jobs.JobError("X_API_REQUIRED", "请在设置中配置 X API 以同步博主。")
        return await x_api_creator_posts(identity, token)
    if platform == "bilibili":
        return await bilibili_creator_posts(identity, url)
    if platform == "douyin":
        return await douyin_creator_posts(identity, url)
    if platform == "youtube":
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                response = await client.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": identity})
                response.raise_for_status()
            root = ElementTree.fromstring(response.content)
        except (httpx.HTTPError, ElementTree.ParseError) as exc:
            raise jobs.JobError("FEED_UNAVAILABLE", "YouTube 频道订阅源暂不可读。", retry=True) from exc
        name = root.findtext("a:title", identity, ns)
        items = []
        for entry in root.findall("a:entry", ns):
            key = entry.findtext("yt:videoId", namespaces=ns)
            title = entry.findtext("a:title", namespaces=ns)

            if key and title:
                items.append(Content(
                    platform, key, f"https://www.youtube.com/watch?v={key}", title, name, "video",
                    cover=f"https://i.ytimg.com/vi/{key}/hqdefault.jpg",
                    published=entry.findtext("a:published", namespaces=ns),
                ))
        return name, items, None, None

    async def read(page):
        if platform == "x":
            try:
                await visit(page, url)
                await page.locator(POST_LINKS[platform]).first.wait_for(timeout=15000)
            except BrowserError as exc:
                if "ERR_HTTP_RESPONSE_CODE_FAILURE" in str(exc):
                    error_page = await page.locator("body").inner_text(timeout=2000)
                    if "HTTP ERROR 403" in error_page:
                        raise jobs.JobError("PLATFORM_DENIED", "X 拒绝了本次后台读取（403），本次未同步。") from exc
                cookies = await page.context.cookies(url)
                if not any(cookie["name"] in COOKIE_NAMES["x"] for cookie in cookies):
                    raise jobs.JobError("CREDENTIAL_MISSING", "未检测到 X 浏览账号的登录凭据。") from exc
                raise
        name = (await page.title()).split(" - ")[0].strip()
        bio = None
        avatar = None
        if platform == "xhs":
            cards = page.locator("section.note-item")
            await cards.first.wait_for(timeout=15000)
            bio = await page.evaluate("() => document.querySelector('.user-desc')?.textContent?.trim()")
            elements = await cards.evaluate_all(
                """cards => cards.slice(0, 100).flatMap(card => {
                    const link = card.querySelector('a[href*="/explore/"]');
                    if (!link) return [];
                    const cover = card.querySelector('a.cover');
                    const url = new URL(link.href);
                    if (cover?.href && !url.search) url.search = new URL(cover.href).search;
                    return [{url: url.href, title: card.querySelector('.title')?.textContent?.trim() || '',
                             cover: cover?.querySelector('img')?.currentSrc,
                             authorPath: card.querySelector('a.author')?.pathname,
                             avatar: card.querySelector('a.author img.author-avatar')?.currentSrc}];
                })"""
            )
            elements = [e for e in elements if (e.get("authorPath") or "").rstrip("/") == f"/user/profile/{identity}"]
        else:
            bio = await page.evaluate("""() => document.querySelector('[data-testid="UserDescription"]')?.innerText""")
            avatar = safe_media(await page.evaluate("""() => document.querySelector('a[href$="/photo"] img')?.currentSrc"""))
            elements = await page.locator(POST_LINKS[platform]).evaluate_all(
                """items => items.slice(0, 100).map(a => ({
                    url: a.href, title: a.title || a.getAttribute('aria-label') || a.innerText || '',
                    cover: a.querySelector('img')?.currentSrc, published: a.querySelector('time')?.dateTime,
                    body: a.closest('article')?.querySelector('[data-testid="tweetText"]')?.innerText
                }))"""
            )
        items = {}
        for element in elements:
            link = element["url"]
            key = content_id(platform, link)
            if not key or key in items:
                continue
            if platform == "x" and link.split("/")[3].lower() != identity:
                continue
            text = element.get("body") or ""
            title = element["title"].strip() if platform != "x" else text[:64]
            kind = "text" if platform == "x" else "image" if platform == "xhs" or "/note/" in link else "video"
            items[key] = Content(platform, key, link, title or f"作品 {key}", name, kind,
                                 body=text, cover=safe_media(element.get("cover")), published=element.get("published"),
                                 author_avatar=cdn_image(element.get("avatar"), "xhscdn.com") if platform == "xhs" else avatar)
        if not items:
            raise jobs.JobError("MONITOR_EMPTY", "页面已打开，但未取得可核对的作品。", retry=True)
        posts = list(items.values())[:20]
        if platform == "xhs":
            for post in posts:
                saved = db.one("SELECT published FROM contents WHERE platform='xhs' AND external_id=?",
                               (post.external_id,))
                if saved and saved["published"]:
                    post.published = saved["published"]
                    continue
                # The profile grid omits publication time. Read only the timestamp
                # from the note, leaving media and transcription for later.
                try:
                    await page.goto(post.url, wait_until="domcontentloaded", timeout=12000)
                    milliseconds = await page.evaluate(
                        "id => window.__INITIAL_STATE__?.note?.noteDetailMap?.[id]?.note?.time",
                        post.external_id,
                    )
                    post.published = xhs_published(milliseconds)
                except BrowserError:
                    pass
        return name, posts, bio, next((p.author_avatar for p in posts if p.author_avatar), avatar)

    result = await on_page(platform, "scout", None if platform == "x" else url, read)
    if platform == "x":
        record_account(platform, "scout", "ok")
    return result


async def browser_media(content, directory):
    platform = content["platform"]
    media_domains = {
        "douyin": ("douyinvod.com",),
        "xhs": ("xhscdn.com", "xiaohongshu.com"),
        "x": ("twimg.com",),
    }
    if platform not in media_domains:
        raise jobs.JobError("MEDIA_UNAVAILABLE", "平台未返回可下载的音视频。")

    domains = media_domains[platform]

    def allowed(url):
        if not safe_media(url):
            return False
        host = urlsplit(url).hostname or ""
        return any(host == domain or host.endswith("." + domain) for domain in domains)

    async def source(page):
        handle = await page.wait_for_function(
            """domains => Array.from(document.querySelectorAll('video'))
              .flatMap(video => [video.currentSrc, video.src, ...Array.from(video.querySelectorAll('source'), el => el.src)])
              .find(src => {
                  if (!src || !src.startsWith('https://')) return false;
                  const host = new URL(src).hostname;
                  return domains.some(domain => host === domain || host.endsWith('.' + domain));
              })""", arg=domains, timeout=16000
        )
        return await handle.json_value()

    urls = []
    if platform == "douyin":
        key = content_id(platform, content["url"])

        async def playback(page):
            item = await douyin_detail(page, content["url"], key)
            video = item.get("video") or {}
            for field in ("play_addr_h264", "play_addr"):
                address = video.get(field) or {}
                candidates = [url for url in address.get("url_list") or [] if allowed(url)]
                if candidates:
                    return candidates
            try:
                return [await source(page)]
            except BrowserTimeout:
                return []

        urls = await on_page(platform, "scout", None, playback)
    if platform == "xhs":
        key = content_id(platform, content["url"])
        note = await public_xhs_note(content["url"], key)
        if note:
            urls = [src for src in xhs_video_urls(note) if allowed(src)]
    if not urls and platform != "douyin":
        url = await on_page(platform, "scout", content["url"], source)
        if allowed(url):
            urls = [url]
    if not urls:
        raise jobs.JobError("MEDIA_UNAVAILABLE", "当前作品页面未返回可用的媒体地址。")
    for url in dict.fromkeys(urls[:3]):
        try:
            return await download_video(url, content["url"], directory)
        except jobs.JobError as exc:
            if exc.code != "MEDIA_UNAVAILABLE":
                raise
    raise jobs.JobError("MEDIA_UNAVAILABLE", "平台视频未能加载，请打开原链接查看或稍后重试。")


async def download_video(url, referer, directory):
    part = directory / "video.browser-part"
    try:
        async with httpx.AsyncClient(timeout=35) as client:
            async with client.stream("GET", url, headers={"Referer": referer}) as response:
                response.raise_for_status()
                mime = response.headers.get("content-type", "")
                if not (mime.startswith("video/") or mime == "application/octet-stream"):
                    raise jobs.JobError("MEDIA_UNAVAILABLE", "平台媒体未返回可播放的视频文件。")
                size = 0
                with part.open("wb") as stream:
                    async for chunk in response.aiter_bytes(65536):
                        size += len(chunk)
                        if size > 1024**3:
                            raise jobs.JobError("MEDIA_LIMIT", "作品的媒体文件超过 1 GB。")
                        stream.write(chunk)
        if not size:
            raise jobs.JobError("MEDIA_UNAVAILABLE", "平台媒体文件为空。")
        target = directory / "video.mp4"
        part.replace(target)
        return target
    except httpx.HTTPError as exc:
        raise jobs.JobError("MEDIA_UNAVAILABLE", "平台媒体暂不可访问。") from exc
    finally:
        part.unlink(missing_ok=True)


async def prepare_video(job_id, content, *, audio_only=False):
    key = content["id"]
    lock = MediaLocks.setdefault(key, asyncio.Lock())
    async with lock:
        return await prepare_media(job_id, content, audio_only)


async def prepare_media(job_id, content, audio_only):
    base = db.DATA / "media" / content["id"]
    base.mkdir(parents=True, exist_ok=True)
    media = base / "video.mp4"
    audio = base / "audio.m4a"
    if media.is_file() and media.stat().st_size:
        return media
    if audio_only and audio.is_file() and audio.stat().st_size:
        return audio
    jobs.progress(job_id, "获取音轨" if audio_only else "获取视频")
    if content["platform"] == "douyin" and not audio_only:
        return await browser_media(content, base)
    args = ["-f", "ba", "--extract-audio", "--audio-format", "m4a"] if audio_only else [
        "-f", "bv*+ba/b", "--merge-output-format", "mp4", "--remux-video", "mp4",
    ]
    output = "audio.%(ext)s" if audio_only else "video.%(ext)s"
    try:
        await ytdlp(*args, "-o", str(base / output), "--", content["url"])
    except jobs.JobError as exc:
        if content["platform"] in {"douyin", "xhs", "x"}:
            return await browser_media(content, base)
        raise jobs.JobError("MEDIA_UNAVAILABLE", exc.message) from exc
    result = audio if audio_only else media
    if not result.is_file() or not result.stat().st_size:
        raise jobs.JobError("MEDIA_UNAVAILABLE", "平台未返回可转写的音视频。")
    return result


def read_vtt(path):
    text = path.read_text()
    segments = []
    for block in re.split(r"\n\s*\n", text):
        match = re.search(r"([\d:.]+)\s+-->\s+([\d:.]+)[^\n]*\n(.+)", block, re.S)
        if not match:
            continue
        def seconds(value):
            return sum(float(part) * 60**i for i, part in enumerate(reversed(value.split(":"))))
        caption = " ".join(re.sub(r"<[^>]*>", "", match[3]).split())
        start, end = seconds(match[1]), seconds(match[2])
        if caption and start < end and (not segments or segments[-1]["text"] != caption):
            segments.append({"start": start, "end": end, "text": caption})
    return segments


async def subtitles(content):
    directory = db.DATA / "media" / content["id"]
    directory.mkdir(parents=True, exist_ok=True)
    try:
        await ytdlp("--skip-download", "--write-subs", "--sub-langs", "zh.*,en.*",
                    "--sub-format", "vtt/best", "--convert-subs", "vtt",
                    "-o", str(directory / "source.%(ext)s"), "--", content["url"])
    except jobs.JobError:
        return []
    matches = sorted(directory.glob("source.*.vtt"), key=lambda p: (".zh" not in p.name, p.name))
    return read_vtt(matches[0]) if matches else []
