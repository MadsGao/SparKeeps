"""Normalize platform captions only. Never pass manuscripts, notes or account edits here."""
import re

PLATFORMS = {"x", "xhs", "xiaohongshu", "douyin", "youtube", "bilibili"}
# Walk backwards, so a hashtag in the middle never consumes the following prose.
_TOKEN = re.compile(r"(?:[#＃]\]题话\[([^#＃\r\n]{1,100})|([\w\u0300-\u036f]+))[#＃]")
_LINK = re.compile(r"(?:[a-z][\w+.-]*://|www\.|[\w-]+\.\w+/|[/@\\]|\]\()", re.I)


def strip_topics(value):
    if not isinstance(value, str) or not ("#" in value or "＃" in value):
        return value
    reverse = value.rstrip()[::-1]
    end = len(reverse)
    pos = boundary = 0
    while match := _TOKEN.match(reverse, pos):
        word = match[2]
        if word and (word.isdecimal() or not any(c.isalpha() for c in word)):
            break
        start = end - match.end()
        if start and value[start-1] in "#＃\\" and not value.endswith(("[话题]#", "[话题]＃"), 0, start):
            break
        if start and value[start-1] in "Cc" and (start == 1 or not value[start-2].isascii() or not value[start-2].isalnum()):
            break
        pos = match.end()
        if pos < end and reverse[pos].isspace():
            while pos < end and reverse[pos].isspace():
                pos += 1
            boundary = pos
    if not pos:
        return value
    prefix = value[:end-pos]
    # Keep fragments, code and Markdown references intact.
    if prefix and not reverse[pos-1].isspace() and _LINK.search(prefix.split()[-1]):
        prefix = value[:end-boundary] if boundary else value
    if prefix.count("```") % 2 or prefix.rsplit("\n", 1)[-1].count("`") % 2:
        return value
    return prefix


def fields(row, *, captured=False):
    """Return a copy. Cloud body can be a transcript, so only trust fresh captures there."""
    data = dict(row)
    if data.get("platform") not in PLATFORMS or data.get("article") or data.get("article_url") or data.get("is_article"):
        return data
    title = data.get("title") or ""
    if not captured and data.get("cloud_member") and data.get("kind") == "video":
        # Clean the display title independently, never infer it from text.
        data["title"] = title = strip_topics(title)
    for key in ("description", "post_description", "body", "post_body"):
        raw = data.get(key)
        if not isinstance(raw, str) or not raw:
            continue
        clean = strip_topics(raw)
        if "body" in key and not captured and data.get("cloud_member") and data.get("kind") == "video":
            # The shared text slot has no provenance. It cannot certify a
            # caption or shorten the title, even with an exact title prefix.
            continue
        if raw == clean:
            continue
        data[key] = clean
        if isinstance(title, str) and title and raw.startswith(title) and len(title) > len(clean):
            data["title"] = clean
        if data.get("summary") == raw:
            data["summary"] = clean
    return data
