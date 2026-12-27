"""Versioned, allowlisted reading data for a stable synchronized work."""

import hashlib
import json
import math

from .core import encode


def source_key(kind, blocks):
    if kind == "transcript":
        blocks = [
            {"text": part["text"].strip(), "start": float(part["start"]), "end": float(part["end"])}
            for part in blocks
        ]
    return hashlib.sha256(encode([kind, blocks]).encode()).hexdigest()


def dimensions(width, height):
    if all(type(value) is int and 0 < value <= 65536 for value in (width, height)):
        return [width, height]


def structured(row, edited, *, checked):
    from lgk.work_ai import source, version_of

    transcript = json.loads(row["transcript"] or "[]")
    content = {"kind": row["kind"], "body": row["body"], "description": row["description"]}
    kind, blocks = source(content, {"segments": transcript})
    version = version_of(kind, blocks)
    payload = {}
    if transcript:
        payload["segments"] = [
            {"text": checked(part["text"], 4096, "原稿"),
             "start": part["start"], "end": part["end"]}
            for part in transcript
            if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip()
            and all(type(part.get(k)) in (float, int) and math.isfinite(part[k]) for k in ("start", "end"))
            and 0 <= part["start"] < part["end"]
        ]
        if len(payload["segments"]) != len(transcript):
            payload.pop("segments")
    analysis = json.loads(row["analysis"] or "{}")
    if analysis.get("version") == version and analysis.get("summary"):
        overview = {"summary": checked(analysis["summary"], 16384, "摘要")}
        overview["topics"] = [
            checked(topic, 180, "问题") for topic in analysis.get("topics", [])[:3]
        ]
        overview["points"] = []
        for point in analysis.get("points", [])[:5]:
            item = {"text": checked(point["text"], 1000, "观点"),
                    "quote": checked(point["quote"], 500, "引文"),
                    "source": point["source"], "index": point["index"]}
            if point.get("end_index") is not None:
                item["end_index"] = point["end_index"]
            if point.get("start") is not None:
                item["start"] = point["start"]
            item["explanation"] = checked(point.get("explanation"), 600, "解释") or ""
            overview["points"].append(item)
        payload["overview"] = overview
    if edited:
        payload["edited"] = [
            {"text": checked(part["text"], 12000, "整理稿"),
             "heading": checked(part.get("heading"), 150, "小标题") or "",
             "index": part["index"], "end_index": part["end_index"], "start": part.get("start")}
            for part in json.loads(edited)
        ]
    if payload:
        if "segments" in payload:
            blocks = payload["segments"]
        payload.update(schema=1, source=source_key(kind, blocks))
    return payload


def read(db, content_id):
    """Read only the active account's work binding, with legacy web fallback."""
    row = db.execute(
        """SELECT coalesce(d.pending,d.body) FROM sync_objects o
           JOIN light_docs d ON d.k='meta:'||json_extract(o.data,'$.id')
           WHERE o.key=? AND json_type(o.data,'$.local')='object'""",
        ("post:" + content_id,),
    ).fetchone()
    if row is None:
        row = db.execute(
            """SELECT coalesce(d.pending,d.body) FROM sources s
               JOIN light_docs d ON d.k='meta:'||substr(s.id,5)
               WHERE s.id LIKE 'web:%' AND s.content_id=?""", (content_id,),
        ).fetchone()
    return json.loads(row[0] or "null") or {} if row else {}
