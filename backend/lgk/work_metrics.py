"""Per-publication observations, scoped to a platform and its current owner."""
import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import db


def publication(work_id, title, published, day, kind, **counts):
    return {"id": str(work_id) if work_id else None, "title": title, "published": published,
            "day": day, "kind": kind, **{k: v for k, v in counts.items() if type(v) is int and v >= 0}}


def owner(platform, snapshot):
    return snapshot.get("user_id") if platform == "x" else snapshot.get("identity")


def record(connection, platform, snapshot):
    captured = snapshot["captured_at"]
    identity = owner(platform, snapshot)
    if not identity:
        return
    for work in snapshot.get("works", []):
        if not work.get("id"):
            continue
        counts = {key: work[key] for key in ("views", "likes", "comments", "shares", "saves", "coins")
                  if type(work.get(key)) is int and work[key] >= 0}
        connection.execute(
            """INSERT OR IGNORE INTO work_samples(platform,identity,work_id,captured,day,published,title,kind,stats)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (platform, identity, work["id"], captured, work["day"],
             work.get("published"), work["title"], work["kind"], db.pack(counts)))


def recent(platform, identity, snapshot, days, today):
    start = (today - timedelta(days=days - 1)).isoformat()
    end = today.isoformat()
    rows = db.rows("""SELECT work_id, captured, day, published, title, kind, stats FROM work_samples
                      WHERE platform=? AND identity=? AND day BETWEEN ? AND ? ORDER BY captured""",
                   (platform, identity, start, end))
    works = {}
    for row in rows:
        key = row["work_id"]
        stats = json.loads(row["stats"])
        history = works[key]["history"] if key in works else []
        if "views" in stats:
            history.append([row["captured"], stats["views"]])
        works[key] = {"id": key, "title": row["title"], "day": row["day"], "kind": row["kind"],
                      "published": row["published"], "captured": row["captured"], "history": history, **stats}

    # Older snapshots lack native IDs. Show each row as a single observation,
    # without attaching a same-title observation to a native work's history.
    known = {(w["day"], w["title"]) for w in works.values()}
    result = list(works.values())
    for work in (snapshot or {}).get("works", []):
        if work.get("id") or not start <= work["day"] <= end or (work["day"], work["title"]) in known:
            continue
        captured = snapshot.get("captured_at")
        history = [[captured, work["views"]]] if captured and type(work.get("views")) is int else []
        result.append({**work, "captured": captured, "history": history})
    return result


def growth(platform, identity, days, today):
    start = datetime.combine(today - timedelta(days=days - 1), time.min, ZoneInfo("Asia/Shanghai")).timestamp()
    # Use the preceding observation even when it falls before the selected window.
    rows = db.rows("""WITH latest AS (
                         SELECT work_id,MAX(captured) AS captured FROM work_samples
                         WHERE platform=? AND identity=? AND captured>=? GROUP BY work_id)
                      SELECT w.*, p.captured AS previous_at, json_extract(p.stats,'$.views') AS previous_views
                      FROM latest l JOIN work_samples w ON w.platform=? AND w.identity=?
                          AND w.work_id=l.work_id AND w.captured=l.captured
                      LEFT JOIN work_samples p ON p.platform=w.platform AND p.identity=w.identity AND p.work_id=w.work_id
                          AND p.captured=(SELECT MAX(h.captured) FROM work_samples h WHERE h.platform=w.platform
                              AND h.identity=w.identity AND h.work_id=w.work_id AND h.captured<w.captured
                              AND json_extract(h.stats,'$.views') IS NOT NULL)""",
                   (platform, identity, start, platform, identity))
    works = []
    comparable = 0
    for row in rows:
        stats = json.loads(row["stats"])
        previous, current = row["previous_views"], stats.get("views")
        if current is None or previous is None:
            continue
        comparable += 1
        if current > previous:
            works.append({"id": row["work_id"], "day": row["day"], "published": row["published"],
                          "title": row["title"], "kind": row["kind"], "captured": row["captured"], **stats,
                          "history": [[row["previous_at"], previous], [row["captured"], current]]})
    return {"tracked": len(rows), "comparable": comparable, "works": works}
