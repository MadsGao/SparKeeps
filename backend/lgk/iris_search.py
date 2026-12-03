"""Read-only retrieval of saved ideas and bookmarked works for an Iris turn."""
from datetime import datetime, timedelta
import json
import re
from dataclasses import dataclass

from . import covers, iris_index


def month_range(question):
    now = datetime.now()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if re.search("上个?月", question):
        return (start - timedelta(days=1)).replace(day=1).timestamp(), start.timestamp()
    if re.search("[本这]个?月", question):
        return start.timestamp(), now.timestamp()
    if "最近一周" in question or "近七天" in question:
        return (now - timedelta(days=7)).timestamp(), now.timestamp()
    return 0, now.timestamp()


def terms(question):
    quoted = re.findall(r'[「“《"]([^」”》"]+)[」”》"]', question)
    if quoted:
        return quoted
    question = re.sub(r"AI\s*(?:分析|摘要|整理稿|译文)|作者原话|作者原文|原始转写|好像|一篇|一条|这一段|那一段|的那段|那条|(?:我)?当时|不同意(?:作者)?|不认同(?:作者)?|反对(?:作者)?|两个都|一起|帮我把|翻出来|找出来|提[到过]|里[面边]?|讲[过的]?|谈[到过]?|观点卡片?|观点|批注|高亮|摘录|写下|记得|我收藏|收藏过", lambda m: "收藏" if "收藏" in m[0] else " ", question)
    stripped = re.sub(r"灵感库[里中]?|有哪些|文章|资料|上个?月|[这本]个?月|最近一周|近七天|之前|以前|最近|过去|所有|相关|关于|有没有|哪些|哪几[个条篇]|看看|帮我|请你|找[一找下]*|搜[索一下]*|查[查看一下]*|翻[找一翻下]*|列出|给我|显示|收藏[过的]*|(?:写|存|记|保存|记录)[下过的]*|在这[部篇条]|这[部篇条]|当前|作品|想法|灵感|笔记|素材|视频|图文|帖子|随手记|我|的|[几一两三四五六七八九十\d]+[条篇个部]", " ", question)
    return re.findall(r"[\u3400-\u9fff]{2,}|[A-Za-z\d][A-Za-z\d-]+", stripped.lower())


def relevance(words, text):
    text = text.casefold()
    score = 0
    for word in words:
        word = word.casefold()
        if word in text:
            score += len(word) * 4
        elif len(word) > 3 and not word.isascii():
            pairs = {word[i:i+2] for i in range(len(word) - 1)}
            matches = sum(pair in text for pair in pairs)
            if matches >= max(2, len(pairs) / 2):
                score += matches
    return score


LABELS = {"title": "作品标题", "author": "作品作者", "description": "作品简介", "article": "作者原文",
          "transcript": "视频转写", "note": "我的笔记", "adopted": "采纳的 AI 灵感", "highlight": "我的摘录",
          "analysis": "AI 分析", "brief": "作品摘要", "edited": "AI 整理稿", "polished": "AI 整理稿",
          "translation": "AI 译文", "edited_zh": "AI 整理稿译文"}
NOTE = r"观点卡|笔记|批注|摘录|高亮|想法|随手记|灵感(?!库)|我.{0,6}(?:写|记|存)过|我.{0,6}(?:不同意|反对|不认同)|我的观点"
WORK = r"作品|文章|视频|素材|图文|帖子"
REQUEST = r"找|搜|查|翻|哪些|有没有|列出|看看|回顾|收藏的|记过的|给我看"
AI_SOURCES = ("analysis", "brief", "polished", "edited", "edited_zh", "translation")


@dataclass(frozen=True)
class Scope:
    group: str
    favorite: bool
    kind: str | None
    current: str | None
    start: float
    end: float
    mixed: bool
    author: str | None = None
    sources: tuple = ()


def scope(question, current_id):
    note = re.search(NOTE, question)
    work = re.search(WORK, question)
    compare = re.search(r"对照|对比|反对|不同意|不认同|一起|作者.{0,8}我|我.{0,8}作者", question)
    mixed = bool(note and (compare or (work and "收藏" in question)))
    group = "works" if mixed else "notes" if note else "works" if work or "收藏" in question else "all"
    kind = next((value for word, value in (("视频", "video"), ("图文", "image"), ("文章", "text"))
                 if word in question), None)
    current = current_id if re.search(r"当前|本篇|这[条篇部]|这个作品", question) else None
    sources = ()
    if not mixed and re.search(r"AI\s*(分析|摘要|整理稿|译文)|整理后的文稿", question, re.I):
        sources = AI_SOURCES
    elif not note and re.search(r"作者原话|作者原文|原始转写", question):
        sources = ("article", "transcript")
    return Scope(group, "收藏" in question, kind, current, *month_range(question), mixed, sources=sources)


def listing(question):
    """Only a plain browse request can skip the language model."""
    return bool(re.fullmatch(r"(?:帮我|请|给我|我的|我|在|灵感库里|最近|上个月|本月|这个月|近七天|刚刚|收藏过的|收藏的|收藏|记过的|保存的|的|找找|看看|有哪些|列出|显示|作品|文章|视频|图文|观点卡片?|灵感|笔记|[？?。！\s])+", question)
                and re.search(REQUEST, question))


SELECT = """SELECT p.*,c.title,c.kind,c.cover,c.discovered,c.favorited_at,i.created AS noted_at,i.starred_at,i.anchor
            FROM iris_passages p LEFT JOIN contents c ON c.id=p.content_id LEFT JOIN ideas i ON i.id=p.idea_id"""


def card(row, words=(), length=280, offset=None):
    text = row["text"]
    match = next((text.lower().find(w.lower()) for w in sorted(words, key=len, reverse=True)
                  if w.lower() in text.lower()), 0)
    offset = max(0, match - 65) if offset is None else max(0, min(offset, len(text)))
    result = {"id": row["idea_id"] or row["content_id"], "content_id": row["content_id"],
              "kind": "idea" if row["idea_id"] else row["kind"], "title": row["title"] or "独立灵感",
              "source": row["source"], "label": LABELS[row["source"]], "ref": row["ref"],
              "index": row["position"], "start": row["start"], "offset": offset, "length": len(text),
              "excerpt": text[offset:offset+length], "created": row["noted_at"] or row["discovered"]}
    if row["anchor"]:
        result["anchor"] = json.loads(row["anchor"])
    if not row["idea_id"]:
        result["cover"] = (f"/api/v1/contents/{row['content_id']}/cover"
                           if covers.local_cover(row["content_id"]) else row["cover"])
    return result


def search(words, filters, *, limit=8):
    conditions, args = [], []
    if filters.group != "all":
        conditions.append("p.idea_id IS " + ("NOT NULL" if filters.group == "notes" else "NULL"))
    if filters.current:
        conditions.append("p.content_id=?")
        args.append(filters.current)
    if filters.sources:
        conditions.append("p.source IN (" + ",".join("?" for _ in filters.sources) + ")")
        args.extend(filters.sources)
    if filters.author:
        conditions.append("c.author=? COLLATE NOCASE")
        args.append(filters.author)
    if filters.kind:
        conditions.append("c.kind=?")
        args.append(filters.kind)
    if filters.favorite:
        conditions.append("(CASE WHEN p.idea_id IS NULL THEN c.favorite ELSE i.starred END)=1")
    date = ("CASE WHEN p.idea_id IS NULL THEN c.favorited_at ELSE i.starred_at END" if filters.favorite
            else "coalesce(i.created,c.discovered)")
    if filters.start:
        conditions.append(f"({date})>=? AND ({date})<?")
        args.extend([filters.start, filters.end])
    words = list(dict.fromkeys(words))[:10]
    if words:
        long = [w for w in words if len(w) >= 3]
        short = [w for w in words if 0 < len(w) < 3]
        # UNION keeps two-character Chinese queries available without disabling FTS for longer words.
        selects = []
        if long:
            selects.append("SELECT rowid FROM iris_fts WHERE iris_fts MATCH ?")
            args.append(" OR ".join('"' + w.replace('"', '""') + '"' for w in long))
        for w in short:
            selects.append("SELECT id FROM iris_passages WHERE instr(lower(text),lower(?))>0")
            args.append(w)
        match = "p.id IN (" + " UNION ".join(selects) + ")"
        if filters.group == "notes":
            title_match = " OR ".join("instr(lower(c.title),lower(?))>0" for _ in words)
            match = f"({match} OR ({title_match}))"
            args.extend(words)
        conditions.append(match)
    elif not filters.sources:
        conditions.append("p.source IN ('title','note','adopted','highlight')")
    where = " AND ".join(conditions)
    # Rank matched passages before limiting works so a large work cannot crowd out other results.
    score = "+".join("CASE WHEN instr(lower(p.text),lower(?))>0 THEN ? ELSE 0 END" for _ in words) or "0"
    scores = [value for word in words for value in (word, len(word)*5)]
    priority = """CASE p.source WHEN 'article' THEN 4 WHEN 'transcript' THEN 4 WHEN 'note' THEN 4
                  WHEN 'adopted' THEN 4 WHEN 'highlight' THEN 3 WHEN 'title' THEN 2 ELSE 0 END"""
    query = f"""WITH hits AS ({SELECT} WHERE {where}), ranked AS (
        SELECT p.*,({score})+({priority}) AS score FROM hits p), winners AS (
        SELECT *,row_number() OVER(PARTITION BY owner ORDER BY score DESC,position,ref) AS place FROM ranked)
        SELECT * FROM winners WHERE place=1 ORDER BY {'score DESC,' if words else ''}
        {'coalesce(starred_at,favorited_at,noted_at,discovered)' if filters.favorite else 'coalesce(noted_at,discovered)'} DESC,ref LIMIT ?"""
    hits = []
    for row in iris_index.rows(query, (*args, *scores, limit)):
        hit = card(row, words)
        if filters.favorite:
            hit["created"] = row["starred_at"] if row["idea_id"] else row["favorited_at"]
        hits.append(hit)
    return hits


def related(hit, offset=0):
    """Follow the saved foreign key even when the note shares no words with the work."""
    if not hit["content_id"]:
        return []
    criterion = "p.idea_id IS NOT NULL" if hit["kind"] != "idea" else "p.source IN ('article','transcript','description','title')"
    rows = iris_index.rows(SELECT + f""" WHERE p.content_id=? AND {criterion}
                   ORDER BY i.created DESC,p.idea_id,CASE p.source WHEN 'note' THEN 0 WHEN 'adopted' THEN 0
                   WHEN 'article' THEN 0 WHEN 'transcript' THEN 0 ELSE 1 END,p.position LIMIT 8 OFFSET ?""",
                   (hit["content_id"], offset))
    return [card(r) for r in rows]


def read(ref, offset=0, neighbors=False):
    found = iris_index.rows(SELECT + " WHERE p.ref=?", (ref,))
    if not found:
        return []
    row = found[0]
    result = [card(row, length=2400, offset=offset)]
    if neighbors and not row["idea_id"]:
        adjacent = iris_index.rows(SELECT + """ WHERE p.owner=? AND p.source=? AND p.record=?
                           AND p.position IN (?,?) ORDER BY p.position""",
                           (row["owner"], row["source"], row["record"], row["position"]-1, row["position"]+1))
        result.extend(card(r, length=1000) for r in adjacent)
    return result


def find_cards(question, current_id):
    settings = scope(question, current_id)
    if current_id and not settings.mixed and not (re.search(REQUEST, question) and
                           (settings.group == "notes" or settings.favorite or settings.mixed
                            or re.search("全库|灵感库|其他作品|其它作品", question))):
        return None
    if not re.search(REQUEST, question) and settings.group == "all":
        return None
    hits = search(terms(question), settings)
    if settings.mixed:
        # Keep complete pairs together instead of truncating the notes after all works.
        combined = []
        for hit in hits[:4]:
            combined.append(hit)
            combined.extend(related(hit)[:3])
        return combined
    return hits


def related_works(question):
    return search(terms(question), scope(question, None)) if terms(question) else []
