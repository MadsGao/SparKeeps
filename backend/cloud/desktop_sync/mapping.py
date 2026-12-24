"""Offline mapping example. No filesystem, network, or database writes."""

import json
import re


def pick(row, *keys):
    return {key: row[key] for key in keys if key in row}


def anchor(raw):
    value = json.loads(raw) if raw else {}
    result = {
        k: v for k, v in value.items() if k in ("start", "paragraph", "image") and type(v) in (int, float)
    }
    if value.get("layer") in ("author", "ai"):
        result["layer"] = value["layer"]
    result["fragments"] = [
        pick(f, "source", "offset", "text")
        for f in value.get("fragments", [])
        if re.fullmatch(
            r"title|description|image-text:[0-9]+:[0-9]+|(original|translation|edited|edited_zh|article|image-edited):[0-9]+",
            f.get("source", ""),
        )
        and type(f.get("offset")) is int
        and isinstance(f.get("text"), str)
    ]
    return result


def snapshot(connection, card_parents=None):
    """Caller supplies a consistent SQLite snapshot and optional comment -> card IDs."""

    def rows(query):
        cursor = connection.execute(query)
        keys = [col[0] for col in cursor.description]
        for row in cursor:
            yield dict(zip(keys, row))

    records, deleted = {}, set()
    for row in rows("""SELECT id,creator_id,favorite,bookmark_explicit,read_at,ignored,cloud_monitor,
                              EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share') AS shared,
                              EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor') AS monitored,title,author,platform,external_id,kind,body,description,article,
                              coalesce((SELECT min(stamp) FROM (
                                SELECT created AS stamp FROM sources WHERE content_id=contents.id AND kind='share'
                                UNION ALL SELECT favorited_at WHERE favorite=1)),discovered) AS recent
                       FROM contents WHERE cloud_member=1 OR (favorite=1 AND creator_id IS NULL AND NOT EXISTS(
        SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor')) OR EXISTS (
                           SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share')"""):
        article = json.loads(row.pop("article") or "{}")
        row["paragraphs"] = [
            b["text"]
            for b in article.get("blocks", [])
            if b.get("type") not in ("image", "video") and isinstance(b.get("text"), str)
        ]
        records["post:" + row.pop("id")] = row
    for row in rows("SELECT content_id,pages FROM image_transcripts"):
        post = records.get("post:" + row["content_id"])
        if post is not None:
            post["pages"] = [["\n".join(lines) for lines in page] for page in json.loads(row["pages"])]
    for table in ("transcripts", "polished"):
        clause = " WHERE kind='full'" if table == "transcripts" else ""
        for row in rows(f"SELECT content_id,segments FROM {table}" + clause):
            post = records.get("post:" + row["content_id"])
            if post is not None:
                post[table] = [pick(seg, "start", "end", "text") for seg in json.loads(row["segments"])]
    for row in rows("""SELECT id,content_id,kind,text,quote,anchor,analysis_id,
                              work_turn_id,starred,created,deleted FROM ideas"""):
        uid = row["id"]
        parent = "post:" + row["content_id"] if row["content_id"] else None
        if uid in (card_parents or {}):
            kind, parent = "comment", "card:" + card_parents[uid]
        elif row["kind"] == "highlight":
            kind = "highlight"
        elif parent and not (row["quote"] or row["analysis_id"] or row["work_turn_id"]):
            kind = "comment"
        else:
            kind = "card"
        key = kind + ":" + uid
        if row["deleted"] is not None:
            deleted.add(key)
            continue
        records[key] = dict(
            pick(row, "text", "quote", "starred"),
            recent=row["created"],
            parent=parent,
            anchor=anchor(row["anchor"]),
        )
    return records, deleted


def relocate(quote, units):
    """Single excerpt after revision change. DOM offsets use UTF-16 units."""
    if not quote:
        return None
    match = None
    for source, text in units.items():
        index = text.find(quote)
        if index < 0:
            continue
        if match or text.find(quote, index + 1) >= 0:
            return None
        match = dict(source=source, offset=len(text[:index].encode("utf-16-le")) // 2, text=quote)
    return match
