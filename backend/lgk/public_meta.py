"""Anonymous metadata for public SparKeeps import links."""

from dataclasses import dataclass
from html.parser import HTMLParser
import http.client
import io
import ipaddress
import json
from queue import Empty, Queue
import re
import socket
import ssl
from threading import BoundedSemaphore, Thread
from time import monotonic
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit


_PLATFORM_HOSTS = {
    "bilibili": {"bilibili.com", "www.bilibili.com", "m.bilibili.com",
                 "space.bilibili.com", "b23.tv", "bili2233.cn"},
    "youtube": {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"},
    "douyin": {"douyin.com", "www.douyin.com", "v.douyin.com",
               "iesdouyin.com", "www.iesdouyin.com"},
    "x": {"x.com", "www.x.com", "mobile.x.com", "twitter.com",
          "www.twitter.com", "mobile.twitter.com", "t.co"},
    "xiaohongshu": {"xiaohongshu.com", "www.xiaohongshu.com",
                    "m.xiaohongshu.com", "xhslink.com", "www.xhslink.com",
                    "rednote.com", "www.rednote.com"},
}
_HOST_PLATFORM = {host: platform for platform, hosts in _PLATFORM_HOSTS.items()
                  for host in hosts}
_SHORT_PATHS = {
    "b23.tv": r"/[A-Za-z0-9]{1,64}", "bili2233.cn": r"/[A-Za-z0-9]{1,64}",
    "v.douyin.com": r"/[A-Za-z0-9_-]{1,64}", "t.co": r"/[A-Za-z0-9]{1,32}",
    "xhslink.com": r"/(?:(?:a|m)/)?[A-Za-z0-9]{1,64}",
    "www.xhslink.com": r"/(?:(?:a|m)/)?[A-Za-z0-9]{1,64}",
}
_X_RESERVED = set("""
    about account accounts communities compose download explore followers following
    hasher help home i intent jobs lists login logout messages notifications oauth
    privacy search settings share signup tos verified who_to_follow widgets
    api cdn challenge redirect robots static web
""".split())
_VIDEO_ID = r"[A-Za-z0-9_-]{11}"
_NUMBER = r"[1-9][0-9]{0,23}"
_XHS_ID = r"[a-fA-F0-9]{24}"
_MAX_SECONDS = 5.0
_MAX_BODY = 2 * 1024 * 1024
_MAX_WIRE = _MAX_BODY + 64 * 1024
_MAX_REDIRECTS = 4
_DNS_SLOTS = BoundedSemaphore(8)
_TLS = ssl.create_default_context()
_RESTRICTED_IPV4 = tuple(map(ipaddress.IPv4Network, ("192.0.0.0/24", "192.88.99.0/24")))
_GLOBAL_IPV6 = ipaddress.IPv6Network("2000::/3")
_RESTRICTED_IPV6 = tuple(map(ipaddress.IPv6Network, ("2001::/23", "3fff::/20")))


@dataclass(frozen=True)
class _Link:
    platform: str
    kind: str
    url: str
    short: bool = False
    page: str = ""

    def fields(self):
        return dict(kind=self.kind, url=self.url, title="", cover="", author="",
                    avatar="", description="", platform=self.platform)


def _split_https(raw):
    if (not isinstance(raw, str) or len(raw) > 2048
            or not re.fullmatch(r"https://[!-~]+", raw, re.IGNORECASE)
            or "\\" in raw):
        raise ValueError("invalid public URL")
    parsed = urlsplit(raw)
    if not re.fullmatch(r"[a-z0-9.-]+", parsed.netloc, re.IGNORECASE):
        raise ValueError("invalid public URL host")
    return parsed


def _link(raw):
    parsed = _split_https(raw)
    host, path = parsed.netloc.lower(), parsed.path.removesuffix("/")
    platform = _HOST_PLATFORM.get(host)
    if not platform:
        raise ValueError("unsupported public platform")
    if host in _SHORT_PATHS:
        if re.fullmatch(_SHORT_PATHS[host], path):
            return _Link(platform, "item", "https://" + host + path, short=True)
        raise ValueError("unsupported short URL")

    if platform == "youtube":
        video_id = ""
        if host == "youtu.be":
            video_id = path[1:]
        elif path == "/watch":
            keys = parse_qs(parsed.query, max_num_fields=32).get("v", [])
            video_id = keys[0] if len(keys) == 1 else ""
        elif re.fullmatch(r"/(?:shorts|live|embed)/" + _VIDEO_ID, path):
            video_id = path.split("/")[-1]
        if re.fullmatch(_VIDEO_ID, video_id):
            return _Link(platform, "item", "https://youtu.be/" + video_id,
                         page="https://www.youtube.com/watch?v=" + video_id)
        if host != "youtu.be" and re.fullmatch(
            r"/(?:@[A-Za-z0-9_.%~-]{1,100}|channel/UC[A-Za-z0-9_-]{22}"
            r"|(?:c|user)/[A-Za-z0-9_.%~-]{1,100})(?:/(?:featured|videos|shorts|streams|about|playlists|community))?", path
        ):
            route = "/" + "/".join(path[1:].split("/")[:1 if path.startswith("/@") else 2])
            name = unquote(route.rsplit("/", 1)[-1]).removeprefix("@")
            if name and name not in {".", ".."} and all(c.isalnum() or c in "_.~-" for c in name):
                return _Link(platform, "creator", "https://www.youtube.com" + route)

    if platform == "bilibili":
        if host != "space.bilibili.com" and re.fullmatch(r"/video/(?:BV[A-Za-z0-9]{10}|av" + _NUMBER + ")", path):
            return _Link(platform, "item", "https://www.bilibili.com" + path)
        if host == "space.bilibili.com":
            creator = re.fullmatch(r"/(" + _NUMBER + r")(?:/(?:video|dynamic|upload|lists))?", path)
            if creator:
                return _Link(platform, "creator", "https://space.bilibili.com/" + creator[1])

    if platform == "douyin":
        share_host = host in {"iesdouyin.com", "www.iesdouyin.com"}
        route = path.removeprefix("/share") if share_host else path
        if re.fullmatch(r"/(?:video|note)/" + _NUMBER, route):
            return _Link(platform, "item", "https://www.douyin.com" + route,
                         page="https://" + host + path if share_host else "")
        if re.fullmatch(r"/user/(?:[A-Za-z0-9_-]{1,160})", route):
            return _Link(platform, "creator", "https://www.douyin.com" + route,
                         page="https://" + host + path if share_host else "")

    if platform == "x":
        item = re.fullmatch(r"/([A-Za-z0-9_]{1,15}|i/web)/status/(" + _NUMBER + r")(?:/(?:photo|video)/[1-9][0-9]?)?", path)
        if item:
            return _Link(platform, "item", "https://x.com/" + item[1] + "/status/" + item[2])
        creator = re.fullmatch(r"/@?([A-Za-z0-9_]{1,15})(?:/(?:with_replies|media|likes))?", path)
        if creator and creator[1].lower() not in _X_RESERVED:
            return _Link(platform, "creator", "https://x.com/" + creator[1])

    if platform == "xiaohongshu":
        item = re.fullmatch(r"/(?:explore|discovery/item)/(" + _XHS_ID + ")", path)
        creator = re.fullmatch(r"/user/profile/(" + _XHS_ID + ")", path)
        if item or creator:
            route = ("/explore/" if item else "/user/profile/") + (item or creator)[1].lower()
            page = "https://" + host + path
            return _Link(platform, "item" if item else "creator",
                         "https://www.xiaohongshu.com" + route, page=page)
    raise ValueError("unsupported public URL route")


def classify(url):
    """Return eight string fields without network I/O, or raise ValueError."""
    return _link(url).fields()


def _remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError("metadata deadline")
    return seconds


def _public_ip(raw):
    ip = ipaddress.ip_address(raw)
    if isinstance(ip, ipaddress.IPv6Address):
        # Restrict IPv6 to native unicast and reject common transition prefixes.
        if ip not in _GLOBAL_IPV6 or ip.sixtofour or any(ip in net for net in _RESTRICTED_IPV6):
            return False
    elif any(ip in net for net in _RESTRICTED_IPV4):
        return False
    return ip.is_global and not (ip.is_private or ip.is_loopback or ip.is_link_local
                                 or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _lookup(host, deadline):
    # getaddrinfo has no portable per-call timeout. Bound the caller and cap
    # outstanding native DNS calls even if the system resolver stalls.
    if not _DNS_SLOTS.acquire(blocking=False):
        raise TimeoutError("metadata DNS busy")
    answer = Queue(maxsize=1)

    def query():
        try:
            answer.put(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM,
                                          proto=socket.IPPROTO_TCP))
        except OSError as exc:
            answer.put(exc)
        finally:
            _DNS_SLOTS.release()

    try:
        Thread(target=query, daemon=True).start()
    except RuntimeError:
        _DNS_SLOTS.release()
        raise OSError("could not start metadata DNS query")
    try:
        addresses = answer.get(timeout=_remaining(deadline))
    except Empty as exc:
        raise TimeoutError("metadata DNS deadline") from exc
    if isinstance(addresses, OSError):
        raise addresses
    if not addresses or len(addresses) > 32 or not all(
        family in {socket.AF_INET, socket.AF_INET6} and _public_ip(address[0])
        and (family != socket.AF_INET6 or address[3] == 0)
        for family, _, _, _, address in addresses
    ):
        raise OSError("metadata DNS returned a non-public or unsupported address")
    return addresses


def _connect(host, deadline):
    addresses = _lookup(host, deadline)
    # Prefer IPv4 where both families are available. Connect to the checked
    # numeric sockaddr and pass the original name only to TLS and HTTP.
    for family, socktype, proto, _, address in sorted(addresses, key=lambda row: row[0] != socket.AF_INET)[:4]:
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(min(0.85, _remaining(deadline)))
            sock.connect(address)
            sock.settimeout(min(1.5, _remaining(deadline)))
            return _TLS.wrap_socket(sock, server_hostname=host)
        except OSError:
            sock.close()
    raise OSError("metadata TLS connection failed")


class _DeadlineReader(io.RawIOBase):
    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline
        self.left = _MAX_WIRE

    def readable(self):
        return True

    def readinto(self, buffer):
        if self.left <= 0:
            raise OSError("metadata wire limit")
        self.sock.settimeout(_remaining(self.deadline))
        size = self.sock.recv_into(memoryview(buffer)[:self.left])
        self.left -= size
        return size

    def makefile(self, mode):
        return io.BufferedReader(self)


def _get(url, deadline, *, json_host=None):
    parsed = _split_https(url)
    host = parsed.netloc.lower()
    if json_host:
        allowed_paths = {
            "api.bilibili.com": {"/x/web-interface/view", "/x/space/acc/info"},
            "www.youtube.com": {"/oembed"},
            "open.douyin.com": {"/api/douyin/v1/video/get_iframe_by_video"},
            "publish.x.com": {"/oembed"},
        }
        if host != json_host or parsed.path not in allowed_paths.get(host, ()):
            raise ValueError("unsupported public metadata API")
    else:
        _link(url)
    target = parsed.path + ("?" + parsed.query if parsed.query else "")
    request = (
        f"GET {target} HTTP/1.1\r\nHost: {host}\r\n"
        "User-Agent: Mozilla/5.0 (compatible; SparKeepsPublicMetadata/1.0)\r\n"
        "Accept: text/html,application/json\r\nAccept-Encoding: identity\r\n"
        "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    with _connect(host, deadline) as sock:
        sock.settimeout(_remaining(deadline))
        sock.sendall(request)
        with http.client.HTTPResponse(_DeadlineReader(sock, deadline)) as response:
            response.begin()
            if response.status in {301, 302, 303, 307, 308}:
                locations = response.headers.get_all("Location", [])
                return (locations[0] if len(locations) == 1 else ""), ""
            mime = response.headers.get_content_type()
            if (response.status != 200
                    or mime not in {"application/json", "text/html", "application/xhtml+xml"}
                    or response.headers.get("Content-Encoding", "identity").lower() != "identity"
                    or (response.length is not None and response.length > _MAX_BODY)):
                return "", ""
            body = response.read(_MAX_BODY + 1)
            if len(body) > _MAX_BODY or response.length:
                return "", ""
            return "", body.decode("utf-8", errors="replace")


_FETCH_ERRORS = (OSError, ValueError, http.client.HTTPException, RecursionError)


def _page(link, deadline):
    """Expand only same-platform resource routes, retaining a concrete target on failure."""
    current = best = link
    visited = set()
    for _ in range(_MAX_REDIRECTS + 1):
        target = current.page or current.url
        if target in visited:
            break
        visited.add(target)
        try:
            location, body = _get(target, deadline)
            if not location:
                return best, body if not current.short else ""
            if (len(location) > 2048 or not re.fullmatch(r"[!-~]+", location)
                    or "\\" in location):
                break
            candidate = _link(urljoin(target, location))
        except _FETCH_ERRORS:
            break
        if candidate.platform != link.platform:
            break
        if not best.short and (candidate.short or candidate.url != best.url):
            break
        current = candidate
        if not candidate.short:
            best = candidate
    return best, ""


def _api(host, path, deadline, **query):
    try:
        _, body = _get("https://" + host + path + "?" + urlencode(query),
                       deadline, json_host=host)
        data = json.loads(body)
        return _mapping(data)
    except _FETCH_ERRORS:
        return {}


class _Markup(HTMLParser):
    def __init__(self, body):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.title = []
        self.paragraph = []
        self.in_title = self.in_paragraph = self.found_paragraph = False
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "meta":
            key = fields.get("property") or fields.get("name") or fields.get("itemprop")
            if key:
                self.meta.setdefault(key.lower(), fields.get("content") or "")
        elif tag == "title":
            self.in_title = True
        elif tag == "p" and not self.found_paragraph:
            self.in_paragraph = self.found_paragraph = True
        elif tag == "br" and self.in_paragraph:
            self.paragraph.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "p":
            self.in_paragraph = False

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.in_paragraph:
            self.paragraph.append(data)


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _text(value, limit):
    if isinstance(value, str):
        clean = re.sub(r"[\x00-\x08\x0e-\x1f\x7f\ud800-\udfff]", "", value)
        return " ".join(clean.split())[:limit]
    return ""


_IMAGE_DOMAINS = {
    "bilibili": {"hdslb.com", "biliimg.com", "bilivideo.com"},
    "youtube": {"ytimg.com", "googleusercontent.com", "ggpht.com"},
    "douyin": {"douyinpic.com", "douyinstatic.com", "byteimg.com", "douyincdn.com"},
    "x": {"twimg.com"},
    "xiaohongshu": {"xhscdn.com", "xiaohongshu.com"},
}


def _image(value, platform):
    if not isinstance(value, str):
        return ""
    if value.startswith("//"):
        value = "https:" + value
    elif value.startswith("http://"):
        value = "https:" + value[7:]
    try:
        parsed = _split_https(value)
    except ValueError:
        return ""
    host = parsed.netloc.lower()
    if parsed.path and not parsed.fragment and any(
        host == root or host.endswith("." + root) for root in _IMAGE_DOMAINS[platform]
    ) and not re.search(r"(?:favicon|logo|default[_-]avatar)", parsed.path, re.IGNORECASE):
        return value
    return ""


def _fill(result, **fields):
    if result["kind"] == "item":
        from .capture_topics import fields as caption_fields
        fields = caption_fields(dict(fields, platform=result["platform"]), captured=True)
        fields.pop("platform")
    for key, value in fields.items():
        if result[key]:
            continue
        if key in {"cover", "avatar"}:
            result[key] = _image(value, result["platform"])
        else:
            result[key] = _text(value, 2000 if key == "description" else 240)


def _script_json(body, key):
    match = re.search(r"(?:\bvar\s+|\bwindow\.)?" + re.escape(key) + r"\s*=\s*({)", body)
    if match:
        try:
            return _mapping(json.JSONDecoder().raw_decode(body, match.start(1))[0])
        except (ValueError, RecursionError):
            pass
    return {}


def _thumbnail(container):
    entries = _mapping(container).get("thumbnails")
    return _mapping(entries[-1]).get("url") if isinstance(entries, list) and entries else ""


def _youtube(link, body, result, deadline):
    if link.kind == "creator":
        data = _script_json(body, "ytInitialData")
        channel = _mapping(_mapping(data.get("metadata")).get("channelMetadataRenderer"))
        if re.fullmatch(r"UC[A-Za-z0-9_-]{22}", _text(channel.get("externalId"), 30)):
            route = urlsplit(link.url).path
            if route.startswith("/channel/") and route.rsplit("/", 1)[-1] != channel["externalId"]:
                return
            _fill(result, title=channel.get("title"), author=channel.get("title"),
                  description=channel.get("description"), avatar=_thumbnail(channel.get("avatar")))
        return
    video_id = link.url.rsplit("/", 1)[-1]
    player = _script_json(body, "ytInitialPlayerResponse")
    video = _mapping(player.get("videoDetails"))
    public = video.get("videoId") == video_id and not video.get("isPrivate")
    if public:
        _fill(result, title=video.get("title"), author=video.get("author"),
              description=video.get("shortDescription"), cover=_thumbnail(video.get("thumbnail")))
    if not video.get("isPrivate") and not (result["title"] and result["author"] and result["cover"]):
        embed = _api("www.youtube.com", "/oembed", deadline, url=link.page, format="json")
        player_url = r'https://www\.youtube\.com/embed/' + re.escape(video_id) + r'(?=[?"\x27\s])'
        if (embed.get("type") == "video" and embed.get("provider_name") == "YouTube"
                and isinstance(embed.get("html"), str) and re.search(player_url, embed["html"])):
            public = True
            _fill(result, title=embed.get("title"), author=embed.get("author_name"),
                  cover=embed.get("thumbnail_url"))
    if not public:
        return
    data = _script_json(body, "ytInitialData")
    watch = _mapping(_mapping(data.get("currentVideoEndpoint")).get("watchEndpoint"))
    if watch.get("videoId") != video_id:
        return
    metadata = data.get("contents", {})
    for key in ("twoColumnWatchNextResults", "results", "results", "contents"):
        metadata = _mapping(metadata).get(key)
    for entry in metadata if isinstance(metadata, list) else ():
        secondary = _mapping(_mapping(entry).get("videoSecondaryInfoRenderer"))
        owner = _mapping(_mapping(secondary.get("owner")).get("videoOwnerRenderer"))
        attributed = _mapping(secondary.get("attributedDescription"))
        _fill(result, description=attributed.get("content"), avatar=_thumbnail(owner.get("thumbnail")))


def _bilibili(link, result, deadline):
    key = link.url.rsplit("/", 1)[-1]
    if link.kind == "item":
        query = {"bvid": key} if key.startswith("BV") else {"aid": key[2:]}
        response = _api("api.bilibili.com", "/x/web-interface/view", deadline, **query)
        video = _mapping(response.get("data"))
        matched = video.get("bvid") == key if key.startswith("BV") else str(video.get("aid")) == key[2:]
        if response.get("code") == 0 and matched:
            owner = _mapping(video.get("owner"))
            _fill(result, title=video.get("title"), description=video.get("desc"),
                  cover=video.get("pic"), author=owner.get("name"), avatar=owner.get("face"))
            return
    else:
        response = _api("api.bilibili.com", "/x/space/acc/info", deadline, mid=key)
        owner = _mapping(response.get("data"))
        if response.get("code") == 0 and str(owner.get("mid")) == key:
            _fill(result, title=owner.get("name"), author=owner.get("name"),
                  description=owner.get("sign"), avatar=owner.get("face"))
            return


def _douyin(link, result, deadline):
    if link.kind != "item" or "/video/" not in link.url:
        return
    key = link.url.rsplit("/", 1)[-1]
    response = _api("open.douyin.com", "/api/douyin/v1/video/get_iframe_by_video",
                    deadline, video_id=key)
    data = _mapping(response.get("data"))
    if response.get("err_no") == 0:
        _fill(result, title=data.get("video_title"))


def _x_post(link, result, deadline):
    if link.kind != "item":
        return
    response = _api("publish.x.com", "/oembed", deadline, url=link.url,
                    omit_script="true", dnt="true")
    try:
        target = _link(response.get("url"))
    except ValueError:
        return
    if target.platform == "x" and target.kind == "item" and target.url.rsplit("/", 1)[-1] == link.url.rsplit("/", 1)[-1]:
        markup = response.get("html")
        if isinstance(markup, str):
            _fill(result, author=response.get("author_name"),
                  description="".join(_Markup(markup).paragraph))


_XHS_STATE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", re.DOTALL)
_JS_UNDEFINED = re.compile(r'"(?:[^"\\]|\\.)*"|\bundefined\b')


def _xiaohongshu(link, body, result):
    if link.kind != "item" or not body:
        return
    match = _XHS_STATE.search(body)
    if not match:
        return
    try:
        source = _JS_UNDEFINED.sub(lambda token: "null" if token[0] == "undefined" else token[0], match[1])
        state = _mapping(json.loads(source))
    except (ValueError, RecursionError):
        return
    key = link.url.rsplit("/", 1)[-1]
    detail = _mapping(_mapping(state.get("note")).get("noteDetailMap"))
    desktop = _mapping(_mapping(detail.get(key)).get("note"))
    mobile = _mapping(_mapping(_mapping(state.get("noteData")).get("data")).get("noteData"))
    note = desktop or mobile
    if note.get("noteId", key if desktop else None) != key or note.get("type") not in ("normal", "video"):
        return
    user = _mapping(note.get("user"))
    images = note.get("imageList")
    cover = _mapping(images[0]) if isinstance(images, list) and images else {}
    _fill(result, title=note.get("title"), description=note.get("desc"),
          author=user.get("nickname") or user.get("nickName"),
          avatar=user.get("avatar") or user.get("image"),
          cover=cover.get("urlDefault") or cover.get("url") or cover.get("urlPre"))


def _page_meta(link, body, result):
    if not body:
        return
    html = _Markup(body)
    if link.platform == "bilibili" and link.kind == "creator":
        title = "".join(html.title)
        name = re.fullmatch(r"(.{1,100})的个人空间(?:[-_－—].*)?", title.strip())
        if name:
            _fill(result, title=name[1], author=name[1])
    try:
        target = _link(html.meta.get("og:url"))
    except ValueError:
        return
    if target.url != link.url:
        return
    title = html.meta.get("og:title") or "".join(html.title)
    if not title or re.fullmatch(
        r"\s*(?:X|Twitter|小红书|小紅書|RedNote|抖音|哔哩哔哩|YouTube)(?:\s*[-–—_|].*)?\s*"
        r"|.*(?:页面不见了|页面不存在|登录后查看|请先登录|访问受限|just a moment|access denied).*",
        title, re.IGNORECASE,
    ):
        return
    if link.kind == "creator":
        _fill(result, title=title, author=html.meta.get("author") or title,
              avatar=html.meta.get("og:image"), description=html.meta.get("og:description"))
    else:
        _fill(result, title=title, author=html.meta.get("author"),
              cover=html.meta.get("og:image"), description=html.meta.get("og:description"))


def resolve(url):
    """Resolve a supported public URL, degrading to structured link fields on failure."""
    link = _link(url)
    deadline = monotonic() + _MAX_SECONDS
    body = ""
    fetched_page = link.short or link.platform == "youtube"
    if fetched_page:
        link, body = _page(link, deadline)
    result = link.fields()
    if link.short:
        return result
    try:
        if link.platform == "youtube":
            _youtube(link, body, result, deadline)
            return result
        if link.platform == "bilibili":
            _bilibili(link, result, deadline)
        elif link.platform == "douyin":
            _douyin(link, result, deadline)
        elif link.platform == "x" and link.kind == "item":
            _x_post(link, result, deadline)
            return result
        if not fetched_page and not (result["title"] and (result["cover"] or result["avatar"])):
            _, body = _page(link, deadline)
        if link.platform == "xiaohongshu":
            _xiaohongshu(link, body, result)
        _page_meta(link, body, result)
    except _FETCH_ERRORS:
        pass
    return result
