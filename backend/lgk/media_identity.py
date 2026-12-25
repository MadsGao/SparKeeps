"""Public player identity is independent of the immutable synchronization key."""
import re
from urllib.parse import urlsplit
from uuid import UUID

PATTERNS = {
    "douyin": ({"www.douyin.com","douyin.com","www.iesdouyin.com"}, r"[0-9]{18,20}"),
    "bilibili": ({"www.bilibili.com","bilibili.com","m.bilibili.com"}, r"BV[A-Za-z0-9]{10}|av[1-9][0-9]*"),
}


def resolve(row):
    pair = PATTERNS.get(row.get("platform"))
    if not pair or row.get("kind") != "video":
        return row
    hosts, pattern = pair
    key = row.get("external_id")
    if isinstance(key, str) and re.fullmatch(pattern, key):
        return row
    try:
        if key and str(UUID(str(key))) != key:
            return row
        url = urlsplit(row.get("url") or "")
        if url.scheme != "https" or url.netloc not in hosts:
            return row
        match = re.fullmatch(r"/(?:share/)?video/("+pattern+r")/?",url.path)
        if match:
            return {**row,"external_id":match[1]}
    except (ValueError,TypeError):
        pass
    return row
