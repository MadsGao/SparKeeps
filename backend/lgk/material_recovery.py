"""Transactional snapshots for explicit material deletion."""
import json
import sqlite3

from fastapi import HTTPException

from . import cloud_host, db, library

DEPENDENTS = (
    "subscription_arrivals", "sources", "briefs", "transcripts", "polished",
    "analyses", "obsidian_sync", "work_ai_documents", "image_transcripts",
    "douyin_transcription_grants", "hidden_subscription_posts",
)
RELATED = "content_id=? OR analysis_id IN (SELECT id FROM analyses WHERE content_id=?)"


def capture(conn, work):
    cid = work["id"]
    rows = {
        table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} WHERE content_id=?", (cid,))]
        for table in DEPENDENTS
    }
    for table in ("ideas", "approvals"):
        rows[table] = [dict(row) for row in conn.execute(f"SELECT * FROM {table} WHERE {RELATED}", (cid, cid))]
    rows["work_ai_turns"] = [
        dict(row) for row in conn.execute("SELECT id, content_id FROM work_ai_turns WHERE content_id=?", (cid,))
    ]
    rows["submissions"] = [
        dict(row) for row in conn.execute(
            "SELECT s.* FROM submissions s JOIN sources r ON s.receipt=r.id WHERE r.content_id=?", (cid,)
        )
    ]
    profile = cloud_host.current.get()
    if profile:
        client = cloud_host.Desktop.attach(conn, profile.account, profile.library)
        key = "post:" + cid
        if item := client.rows.get(key):
            if item["local"] is None or item["flight"] or item["remote"] or item["error"]:
                raise HTTPException(409, "同步状态已变化，请核对后删除。")
            if client.dependents(key):
                raise HTTPException(409, "请先在云同步中核对这条作品的关联删除范围。")
            rows["cloud"] = {"key": key, "id": item["id"], "epoch": client.epoch}
            client._remove(key, [])
    return db.pack(dict(work)), db.pack(rows)


def insert(conn, table, row):
    columns = ",".join(row)
    params = ",".join("?" for _ in row)
    conn.execute(f"INSERT INTO {table}({columns}) VALUES({params})", tuple(row.values()))


def restore(conn, token):
    row = conn.execute("SELECT content,sources FROM local_recovery WHERE token=?", (token,)).fetchone()
    if not row:
        raise HTTPException(404, "已恢复或找不到该作品。")
    work, related = map(json.loads, row)
    cid = work["id"]
    # Preserve access to recovery receipts created by the first candidate.
    if isinstance(related, list):
        related = {"sources": [{**source, "id": db.uid(), "content_id": cid} for source in related]}
    if binding := related.get("cloud"):
        profile = cloud_host.require_profile()
        client = cloud_host.Desktop.attach(conn, profile.account, profile.library)
        item = client.rows.get(binding["key"])
        if client.epoch != binding["epoch"] or not item or item["id"] != binding["id"]:
            raise HTTPException(409, "云端状态已变化，恢复记录仍保留。")
        if item["rev"] != "0" and item["base"] is None and item["local"] is None:
            try:
                client.restore_deleted(binding["key"], project=False)
            except ValueError:
                raise HTTPException(409, "云端状态已变化，恢复记录仍保留。") from None
        else:
            if (item.get("delete_group") != item["key"] or item["flight"] or item.get("batch_sent")
                    or item["remote"] or item["error"]):
                raise HTTPException(409, "云端状态已变化，恢复记录仍保留。")
            item["local"] = item.pop("before_delete")
            item.pop("delete_group", None)
            item.pop("batch", None)
            client.put(item)
    try:
        insert(conn, "contents", work)
        if "receipt_seq" in work:
            conn.execute("UPDATE contents SET receipt_seq=? WHERE id=?", (work["receipt_seq"], cid))
        for table in (*DEPENDENTS, "submissions"):
            for record in related.get(table, ()):
                insert(conn, table, record)
        for idea in related.get("ideas", ()):
            conn.execute(
                """UPDATE ideas SET content_id=coalesce(content_id,?), analysis_id=coalesce(analysis_id,?)
                   WHERE id=? AND (content_id IS NULL OR content_id IS ?) AND (analysis_id IS NULL OR analysis_id IS ?)""",
                (idea["content_id"], idea["analysis_id"], idea["id"], idea["content_id"], idea["analysis_id"]),
            )
        for approval in related.get("approvals", ()):
            if approval["state"] == "pending":
                insert(conn, "approvals", approval)
            else:
                conn.execute(
                    "UPDATE approvals SET content_id=?,analysis_id=? WHERE id=? AND content_id IS NULL AND analysis_id IS NULL",
                    (approval["content_id"], approval["analysis_id"], approval["id"]),
                )
        for turn in related.get("work_ai_turns", ()):
            conn.execute("UPDATE work_ai_turns SET content_id=? WHERE id=? AND content_id IS NULL", (cid, turn["id"]))
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "原作品或关联已变化，请核对后重试。") from exc
    conn.execute("DELETE FROM removed_links WHERE platform=? AND external_id=?", (work["platform"], work["external_id"]))
    if conn.execute("DELETE FROM retired_video_cache WHERE content_id=? RETURNING content_id", (cid,)).fetchone() is None:
        conn.execute("UPDATE contents SET media=NULL,media_expires=NULL WHERE id=? AND media='video.mp4'", (cid,))
    conn.execute("DELETE FROM local_recovery WHERE token=?", (token,))
    library.reindex(conn, cid)
    return {"id": cid}
