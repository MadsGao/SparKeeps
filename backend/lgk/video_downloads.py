"""Video jobs own their cache metadata. Only the service's event loop owns scratch files."""
import asyncio
import errno
import json
import logging
import re
import os
import stat
import sqlite3
import shutil
import time
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from threading import RLock

import httpx

from . import db, jobs, platforms

DAY = 86400
RESERVE = 512 * 1024**2
_lock = RLock()
_users = Counter()
_playing = {}
_transfers = {}
current = ContextVar("video_transfer", default=None)


def setting(conn, key, default):
    from . import cloud_host
    if cloud_host.current.get() and key in db.DEVICE_KEYS:
        return db.setting(key,default)
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def retention(conn):
    return setting(conn, "video_cache_days", setting(conn, "cache_days", 3))


def target(cid):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", cid):
        return None
    root = db.profile_data() / "media"
    path = root / cid / "video.mp4"
    if root.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        return None
    return path


def cached(card):
    path = target(card["id"]) if card["media"] == "video.mp4" else None
    try:
        if path and path.is_file() and path.stat().st_size:
            return path
    except OSError:
        pass


def latest(conn, cid):
    return conn.execute("SELECT * FROM jobs WHERE dedupe=? ORDER BY created DESC,rowid DESC LIMIT 1",
                        ("video:" + cid,)).fetchone()


def enqueue(conn, cid, manual=True):
    from . import library
    card = conn.execute("SELECT * FROM contents WHERE id=?", (cid,)).fetchone()
    if not card or card["kind"] != "video":
        raise jobs.JobError("NOT_VIDEO", "这条素材不包含视频。")
    row = latest(conn, cid)
    if cached(card) and row and row["state"] == "done":
        if manual:
            conn.execute("UPDATE jobs SET payload=json_set(payload,'$.manual',1) WHERE id=?", (row["id"],))
        return row["id"]
    jid = library.enqueue_content(conn, "video", cid)
    if manual:
        conn.execute("""UPDATE jobs SET payload=json_set(payload,'$.manual',1),
            state=CASE WHEN state='waiting' AND error_code='DISK_FULL' THEN 'queued' ELSE state END,
            due=0 WHERE id=?""", (jid,))
    elif not row or row["id"] != jid:
        conn.execute("UPDATE jobs SET payload=json_set(payload,'$.manual',0) WHERE id=?", (jid,))
    if card["link_pending"]:
        conn.execute("""UPDATE jobs SET state='waiting',error_code='INFO_PENDING',error='等待补全作品信息'
            WHERE id=? AND state='queued'""", (jid,))
    return jid


def resolved(conn, cid, kind):
    if kind == "video":
        conn.execute("""UPDATE jobs SET state='queued',error_code=NULL,error=NULL
            WHERE dedupe=? AND state='waiting' AND error_code='INFO_PENDING'""", ("video:"+cid,))
    else:
        conn.execute("""UPDATE jobs SET state='failed',error_code='NOT_VIDEO',error='作品不包含视频'
            WHERE dedupe=? AND state='waiting' AND error_code='INFO_PENDING'""", ("video:"+cid,))


def cancel(cid):
    with db.connect(write=True) as conn:
        conn.execute("""UPDATE jobs SET state='failed',error_code='CANCELLED',error='已取消下载',step=NULL
                        WHERE dedupe=? AND state IN ('queued','running','waiting')""", ("video:" + cid,))


def status(cid=None):
    rows = db.rows("""SELECT c.id,c.media,c.title,j.id job_id,j.payload,j.state,j.error_code,j.error,j.step
        FROM contents c LEFT JOIN jobs j ON j.id=(SELECT id FROM jobs WHERE dedupe='video:'||c.id
        ORDER BY created DESC,rowid DESC LIMIT 1)
        WHERE c.kind='video' AND (c.id=? OR (? IS NULL AND (j.id IS NOT NULL OR c.media IS NOT NULL)))
        ORDER BY j.created DESC""", (cid, cid))
    items = []
    for row in rows:
        path = cached(row)
        state = row["state"] or "idle"
        if state == "done" and not path:
            state = "idle"
        if path:
            state = "done"
        elif row["error_code"] == "CANCELLED":
            state = "cancelled"
        if cid is None and state == "idle":
            continue
        payload = json.loads(row["payload"] or "{}")
        size, total = payload.get("bytes", 0), payload.get("total")
        if path:
            try:
                size = total = path.stat().st_size
            except OSError:
                continue
        progress = 100 if path else min(99, int(size * 100 / total)) if total else None
        items.append({**{k: row[k] for k in ("title", "job_id", "error", "error_code", "step")},
                      "content_id": row["id"], "state": state, "bytes": size, "total": total,
                      "manual": bool(payload.get("manual", True)), "progress": progress,
                      "media": f"/api/v1/contents/{row['id']}/media" if path else None})
    if cid is None:
        return items
    if not items:
        raise jobs.JobError("NOT_FOUND", "找不到这条视频。")
    return items[0]


def watched(cid, finished=False, active=False):
    if active:
        with _lock:
            _playing[cid] = time.monotonic() + 90
    with db.connect(write=True) as conn:
        row = latest(conn, cid)
        now = time.time()
        if not row and conn.execute("SELECT 1 FROM contents WHERE id=? AND media='video.mp4'", (cid,)).fetchone():
            # Attach watch history to a pre-upgrade cache without enqueueing network work.
            conn.execute("""INSERT INTO jobs(id,kind,payload,dedupe,state,due,created)
                VALUES (?,'video',?,?,'done',0,?)""",
                (db.uid(), db.pack({"id": cid, "manual": True}), "video:"+cid, now))
            row = latest(conn, cid)
        if row and row["state"] == "done":
            conn.execute("""UPDATE jobs SET payload=json_set(payload,'$.watched',?,'$.finished',
                CASE WHEN ? THEN ? ELSE json_extract(payload,'$.finished') END) WHERE id=?""",
                         (now, finished, now, row["id"]))


@contextmanager
def lease(cid):
    with _lock:
        _users[cid] += 1
    try:
        yield
    finally:
        with _lock:
            _users[cid] -= 1
            last = not _users[cid]
            if last:
                del _users[cid]
        if last:
            reclaim_removed(cid)


@asynccontextmanager
async def borrow(content):
    cid = content["id"]
    with lease(cid):
        while True:
            with db.connect() as conn:
                row = latest(conn, cid)
                card = conn.execute("SELECT id,media FROM contents WHERE id=?", (cid,)).fetchone()
            if not row or row["state"] not in ("queued", "running"):
                break
            await asyncio.sleep(.25)
        if not card:
            raise jobs.JobError("REMOVED", "作品已删除。")
        path = cached(card)
        if path and not await asyncio.to_thread(platforms.usable_track, path, True):
            path = None
        yield path


async def for_transcription(content):
    """Use the same queue, transfer, and cache publication as video downloads."""
    cid = content["id"]
    with db.connect(write=True) as conn:
        jobs.require_content(conn, cid)
        card = conn.execute("SELECT * FROM contents WHERE id=?", (cid,)).fetchone()
        if path := cached(card):
            return path
        row = latest(conn, cid)
        if row and row["state"] == "failed" and row["error_code"] in {
            "CANCELLED", "PLATFORM_DENIED", "DOWNLOAD_RESTRICTED", "LOGIN_REQUIRED",
            "CHALLENGE", "PLATFORM_RATE_LIMIT", "PLATFORM_VERIFICATION",
        }:
            raise jobs.JobError(row["error_code"], row["error"] or "视频下载受限。")
        jid = enqueue(conn, cid, manual=False)
    while True:
        row = db.one("SELECT state,error_code,error FROM jobs WHERE id=?", (jid,))
        if not row:
            raise jobs.JobError("REMOVED", "作品已删除。")
        if row["state"] == "done":
            card = db.one("SELECT id,media FROM contents WHERE id=?", (cid,))
            if card and (path := cached(card)):
                return path
            raise jobs.JobError("MEDIA_UNAVAILABLE", "视频下载完成，但缓存文件不可用。")
        if row["state"] in {"waiting", "failed"}:
            raise jobs.JobError(row["error_code"] or "MEDIA_UNAVAILABLE",
                                row["error"] or "视频下载未完成。")
        await asyncio.sleep(.25)


def in_use(conn, cid):
    if _playing.get(cid, 0) > time.monotonic():
        return True
    _playing.pop(cid, None)
    return _users[cid] or conn.execute("""SELECT 1 FROM jobs WHERE dedupe IN (?,?)
        AND state IN ('queued','running')""", ("process:"+cid, "video:"+cid)).fetchone()


def owned_file(path, meta):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return None
    if "identity" in meta and meta["identity"] != [info.st_dev, info.st_ino, info.st_mtime_ns]:
        return None
    if meta.get("changed_ns") is not None and meta["changed_ns"] != info.st_ctime_ns:
        return None
    return info


def unlink_owned(path, info):
    # Never follow a swapped directory while opening the cache for removal.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.open(db.profile_data() / "media", flags)
    try:
        folder = os.open(path.parent.name, flags, dir_fd=root)
        try:
            current_info = os.stat("video.mp4", dir_fd=folder, follow_symlinks=False)
            if (not os.path.samestat(info, current_info) or current_info.st_nlink != 1
                    or current_info.st_mtime_ns != info.st_mtime_ns
                    or current_info.st_size != info.st_size or current_info.st_ctime_ns != info.st_ctime_ns):
                return False
            os.unlink("video.mp4", dir_fd=folder)
            return True
        finally:
            os.close(folder)
    finally:
        os.close(root)


def eligible(card, meta, info, days, clear_read, now, manual):
    if not days:
        return False
    if manual and not meta.get("manual", True):
        return True
    if not meta.get("downloaded") and card["kind"] != "video":
        return card["media_expires"] is not None and card["media_expires"] <= now
    base = max(meta.get("downloaded", info.st_mtime), meta.get("watched", 0))
    expiry = base + days * DAY
    read = max(card["read_at"] or 0, meta.get("finished") or 0)
    if read and not meta.get("manual", True) and clear_read:
        expiry = min(expiry, read + DAY)
    return expiry <= now


def retired_file(row):
    path = target(row["content_id"])
    if not path:
        return None
    info = owned_file(path, {"identity": json.loads(row["identity"]), "changed_ns": row["changed_ns"]})
    if info and info.st_size == row["size"]:
        return path, info


def retired_due(row, now, days):
    # Explicit deletion retires automatic copies even when ageing is disabled.
    # A manually requested copy still follows its normal last-use TTL.
    return not row["manual"] or bool(days and row["last_use"] + days * DAY <= now)


def reclaim_removed(cid=None, *, now=None):
    # Called only after commit, on last lease release, and at startup/cleanup.
    # A busy DB or transient filesystem error leaves a durable retry, never a
    # failed DELETE response for a card that has already been committed.
    now = time.time() if now is None else now
    cleared = 0
    try:
        with db.connect() as conn:
            days = retention(conn)
            rows = conn.execute("SELECT * FROM retired_video_cache" +
                                (" WHERE content_id=?" if cid is not None else ""),
                                () if cid is None else (cid,)).fetchall()
        for item in rows:
            if not retired_due(item, now, days):
                continue
            key = item["content_id"]
            with db.connect(write=True) as conn, _lock:
                row = conn.execute("""SELECT * FROM retired_video_cache WHERE content_id=? AND job_id=?
                    AND NOT EXISTS(SELECT 1 FROM contents WHERE id=?)""", (key, item["job_id"], key)).fetchone()
                if not row or in_use(conn, key) or not retired_due(row, now, retention(conn)):
                    continue
                try:
                    candidate = retired_file(row)
                    if not candidate or not unlink_owned(*candidate):
                        continue
                    cleared += candidate[1].st_size
                except FileNotFoundError:
                    pass  # Includes a restart between unlink and receipt removal.
                except OSError:
                    continue
                conn.execute("DELETE FROM retired_video_cache WHERE content_id=?", (key,))
    except sqlite3.OperationalError:
        logging.getLogger(__name__).warning("Video cache reclamation deferred", exc_info=True)
    return cleared


def scan(now, manual, *, include_retired=True):
    total, candidates = 0, []
    with db.connect() as conn:
        days = retention(conn)
        if not days and not manual:
            return total, candidates
        if manual and include_retired:
            for row in conn.execute("""SELECT * FROM retired_video_cache r
                    WHERE NOT EXISTS(SELECT 1 FROM contents c WHERE c.id=r.content_id)"""):
                try:
                    candidate = retired_file(row)
                except OSError:
                    continue
                if candidate:
                    total += candidate[1].st_size
                    with _lock:
                        if retired_due(row, now, days) and not in_use(conn, row["content_id"]):
                            candidates.append((row["content_id"], candidate[1]))
        clear_read = setting(conn, "clear_read_videos", True)
        rows = conn.execute("""SELECT c.id,c.kind,c.media,c.media_expires,c.read_at,j.payload
            FROM contents c LEFT JOIN jobs j ON j.id=(SELECT id FROM jobs WHERE dedupe='video:'||c.id
            ORDER BY created DESC,rowid DESC LIMIT 1) WHERE c.media IS NOT NULL""")
        for card in rows:
            cid = card["id"]
            path = target(cid)
            if not path:
                continue
            if card["media"] != path.name:
                if not manual and card["media_expires"] is not None and card["media_expires"] <= now and not path.parent.exists():
                    candidates.append((cid, None))
                continue
            meta = json.loads(card["payload"] or "{}")
            try:
                info = owned_file(path, meta)
            except OSError:
                continue
            if not info:
                continue
            total += info.st_size
            if eligible(card, meta, info, days, clear_read, now, manual):
                with _lock:
                    if not in_use(conn, cid):
                        candidates.append((cid, info))
    return total, candidates


def cleanup(now, manual=False):
    # Only candidates take a write lock. Recheck both policy and file identity
    # so a new watch, manual promotion or replacement wins over a stale scan.
    cleared = reclaim_removed(now=now)
    for cid, original in scan(now, manual, include_retired=False)[1]:
        with db.connect(write=True) as conn, _lock:
            days = retention(conn)
            if not days or in_use(conn, cid):
                continue
            card = conn.execute("SELECT * FROM contents WHERE id=?", (cid,)).fetchone()
            path = target(cid)
            if not card or not card["media"] or not path:
                continue
            if not original:
                if card["media"] != path.name and not path.parent.exists() and (card["media_expires"] or 0) <= now:
                    conn.execute("UPDATE contents SET media=NULL,media_expires=NULL WHERE id=?", (cid,))
                continue
            if card["media"] != path.name:
                continue
            row = latest(conn, cid)
            meta = json.loads(row["payload"]) if row else {}
            try:
                info = owned_file(path, meta)
                if not info or not os.path.samestat(original, info) or original.st_mtime_ns != info.st_mtime_ns:
                    continue
                if not eligible(card, meta, info, days, setting(conn, "clear_read_videos", True), now, manual):
                    continue
                if not unlink_owned(path, info):
                    continue
            except OSError:
                continue
            cleared += info.st_size
            conn.execute("UPDATE contents SET media=NULL,media_expires=NULL WHERE id=?", (cid,))
    return cleared


def usage(clear=False):
    now = time.time()
    cleared = cleanup(now, manual=True) if clear else 0
    total, candidates = scan(now, manual=True)
    return {"bytes": total, "clearable_bytes": sum(info.st_size for _, info in candidates),
            "cleared_bytes": cleared}


def low_space():
    return shutil.disk_usage(db.DATA).free < RESERVE


def schedule():
    with db.connect(write=True) as conn:
        if low_space():
            conn.execute("""UPDATE jobs SET state='waiting',error_code='DISK_FULL',error='磁盘空间不足，等待恢复'
                WHERE kind='video' AND state='queued' AND json_extract(payload,'$.manual')=0""")
        else:
            conn.execute("""UPDATE jobs SET state='queued',error_code=NULL,error=NULL,due=?
                WHERE kind='video' AND state='waiting' AND error_code='DISK_FULL'""", (time.time(),))
    for jid, transfer in list(_transfers.items()):
        if transfer.paused and not db.one("SELECT 1 FROM jobs WHERE id=? AND state IN ('queued','running','waiting')", (jid,)):
            transfer.close()


class Transfer:
    def __init__(self, jid):
        self.jid = jid
        self.workspace = platforms.capture_workspace()
        self.folder = self.workspace.__enter__()
        self.total = self.etag = None
        self.received = 0
        self.resumable = False
        self.paused = False
        _transfers[jid] = self

    def close(self):
        if _transfers.pop(self.jid, None):
            self.workspace.__exit__(None, None, None)

    async def stream(self, url, referer):
        part = self.folder / "video.browser-part"
        offset = part.stat().st_size if self.resumable and part.exists() else 0
        headers = {"Referer": referer, "Range": f"bytes={offset}-", "Accept-Encoding": "identity"}
        if offset:
            headers["If-Range"] = self.etag
        self.resumable = False
        try:
            async with httpx.AsyncClient(timeout=35) as client:
                async with client.stream("GET", url, headers=headers) as response:
                    platforms.check_access(response.status_code)
                    response.raise_for_status()
                    mime = response.headers.get("content-type", "").split(";")[0]
                    if not (mime.startswith("video/") or mime == "application/octet-stream"):
                        raise jobs.JobError("MEDIA_UNAVAILABLE", "平台未返回视频。")
                    etag = response.headers.get("etag", "")
                    if response.status_code == 206:
                        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""))
                        if not match or int(match[1]) != offset or int(match[2])+1 != int(match[3]) or (
                                offset and (etag != self.etag or int(match[3]) != self.total)):
                            raise jobs.JobError("MEDIA_UNAVAILABLE", "视频分段不一致，请重新下载。")
                        self.total = int(match[3])
                        self.resumable = etag.startswith('"') and etag.endswith('"')
                    else:
                        offset = 0
                        self.total = int(response.headers.get("content-length") or 0) or None
                    self.etag = etag
                    self.received = offset
                    with part.open("ab" if offset else "wb") as output:
                        async for chunk in response.aiter_bytes(65536):
                            self.received += len(chunk)
                            if self.received > 1024**3:
                                raise jobs.JobError("MEDIA_LIMIT", "作品的媒体文件超过 1 GB。")
                            output.write(chunk)
                    self.resumable = False
                    if not self.received or self.total and self.received != self.total:
                        raise jobs.JobError("MEDIA_UNAVAILABLE", "视频文件不完整。")
            path = self.folder / "video.mp4"
            part.replace(path)
            return path
        except (httpx.HTTPError, ValueError) as exc:
            self.resumable = False
            raise jobs.JobError("MEDIA_UNAVAILABLE", "平台媒体暂不可访问。") from exc

    def checkpoint(self):
        if self.resumable and jobs.paused():
            raise jobs.JobError("VIDEO_YIELD", "更新后继续下载")
        row = db.one("SELECT state,payload,error_code FROM jobs WHERE id=?", (self.jid,))
        if not row or row["state"] != "running":
            raise jobs.JobError((row or {}).get("error_code") or "CANCELLED", "下载已停止。")
        payload = json.loads(row["payload"])
        auto = not payload.get("manual", True)
        if auto and low_space():
            raise jobs.JobError("DISK_FULL", "磁盘空间不足，等待恢复", wait=True)
        if auto and self.resumable and db.one("""SELECT 1 FROM jobs WHERE kind='video' AND state='queued'
                AND due<=? AND coalesce(json_extract(payload,'$.manual'),1)=1
                AND (SELECT count(*) FROM jobs WHERE kind='video' AND state='running')>=3""", (time.time(),)):
            raise jobs.JobError("VIDEO_YIELD", "优先处理手动下载")
        try:
            size = self.received or sum(p.stat().st_size for p in self.folder.glob("video.*") if p.is_file())
        except FileNotFoundError:  # Concurrent remux/rename.
            return
        if size != payload.get("bytes") or self.total != payload.get("total"):
            with db.connect(write=True) as conn:
                conn.execute("""UPDATE jobs SET payload=json_set(payload,'$.bytes',?,'$.total',?)
                    WHERE id=? AND state='running'""", (size, self.total, self.jid))


async def run(jid, content):
    # The delete trigger retires active jobs immediately. Keep the independent
    # lease until the actual writer has stopped and released its workspace.
    with lease(content["id"]):
        return await _run(jid, content)


async def _run(jid, content):
    transfer = _transfers.get(jid) or Transfer(jid)
    transfer.paused = False
    token = current.set(transfer)
    keep = False
    task = None
    try:
        transfer.checkpoint()
        task = asyncio.create_task(platforms.prepare_video(jid, content))
        while not (await asyncio.wait([task], timeout=.3))[0]:
            transfer.checkpoint()
        path = await task
        publish(jid, content["id"], path)
        return {"content_id": content["id"]}
    except jobs.JobError as exc:
        keep = exc.code in ("VIDEO_YIELD", "DISK_FULL") and transfer.resumable
        if exc.code in ("PLATFORM_FETCH", "MEDIA_UNAVAILABLE") and low_space():
            raise jobs.JobError("DISK_FULL", "磁盘空间不足，等待恢复", wait=True) from exc
        raise
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise jobs.JobError("DISK_FULL", "磁盘空间不足，等待恢复", wait=True) from exc
        raise
    finally:
        current.reset(token)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        transfer.paused = keep
        if not keep:
            transfer.close()


def publish(jid, cid, path):
    with db.connect(write=True) as conn, _lock:
        jobs.require_content(conn, cid)
        row = conn.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row or row["state"] != "running":
            raise jobs.JobError("CANCELLED", "已取消下载")
        media = target(cid)
        if not media or path.is_symlink() or (media.exists() and media != path):
            raise jobs.JobError("CACHE_CONFLICT", "本地文件已存在，未覆盖。")
        media.parent.mkdir(parents=True, exist_ok=True)
        if media != path:
            path.replace(media)
        info = media.stat()
        identity = db.pack([info.st_dev, info.st_ino, info.st_mtime_ns])
        now = time.time()
        days = retention(conn)
        conn.execute("UPDATE contents SET media=?,media_expires=? WHERE id=?",
                     (media.name, now + days * DAY if days else None, cid))
        conn.execute("""UPDATE jobs SET state='done',step=NULL,result=?,payload=json_set(payload,
            '$.downloaded',?, '$.identity',json(?),'$.changed_ns',?,'$.bytes',?,'$.total',?) WHERE id=?""",
                     (db.pack({"content_id": cid}), now, identity, info.st_ctime_ns, info.st_size, info.st_size, jid))
