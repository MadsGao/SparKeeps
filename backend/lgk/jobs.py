import asyncio
import json
import logging
import time
import sqlite3
from threading import Lock
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass

from . import db

logger = logging.getLogger(__name__)
previews = {}
current_job = ContextVar("current_job", default=None)


def remember_failure(code):
    if code not in {"YTDLP_TIMEOUT","YTDLP_RATE_LIMIT","YTDLP_NETWORK","YTDLP_VERIFICATION",
                    "YTDLP_DENIED","YTDLP_AUDIO_DETAIL_403","YTDLP_LOGIN","YTDLP_COOKIES","YTDLP_FETCH",
                    "PLATFORM_FETCH","PLATFORM_VERIFICATION"}:
        code = "YTDLP_FETCH"
    if job_id := current_job.get():
        with db.connect(write=True) as connection:
            connection.execute("UPDATE jobs SET first_error=coalesce(first_error,?) WHERE id=? AND state='running'", (code,job_id))


def retry_due(connection, job, error_code, delay):
    # Stagger only retries with the same platform and cause. First attempts
    # and unrelated work always retain their own due time.
    due = time.time() + delay
    if not delay or job["kind"] != "submit":
        return due
    latest = connection.execute("""SELECT max(other.due) FROM jobs other
        JOIN contents card ON card.id=json_extract(other.payload,'$.id')
        JOIN contents current ON current.id=json_extract(?,'$.id')
        WHERE other.kind='submit' AND other.state='queued' AND other.error_code=?
        AND card.platform=current.platform AND other.first_error IS
          (SELECT first_error FROM jobs WHERE id=?)""", (job["payload"],error_code,job["id"])).fetchone()[0]
    return max(due, (latest or 0) + 2)

model_preferences = ContextVar("model_preferences", default=None)


@dataclass
class JobError(Exception):
    code: str
    message: str
    retry: bool = False
    wait: bool = False


def require_content(connection, content_id):
    if not connection.execute("SELECT 1 FROM contents WHERE id=?", (content_id,)).fetchone():
        raise JobError("REMOVED", "作品已删除。")


def enqueue(connection, kind, payload, dedupe=None):
    job_id = db.uid()
    now = time.time()
    row = connection.execute(
        """INSERT INTO jobs(id,kind,payload,dedupe,state,due,created)
           VALUES (?,?,?,?,'queued',?,?) ON CONFLICT DO NOTHING RETURNING id""",
        (job_id, kind, db.pack(payload), dedupe, now, now),
    ).fetchone()
    if row:
        if current_job.get():
            from .delivery_guard import inherit
            inherit(connection,current_job.get(),row["id"],payload.get("id"))
        return row["id"]
    return connection.execute(
        "SELECT id FROM jobs WHERE dedupe=? AND state IN ('queued','running','waiting')",
        (dedupe,),
    ).fetchone()["id"]


def submit(kind, payload, dedupe=None):
    with db.connect(write=True, enqueue=True) as connection:
        return enqueue(connection, kind, payload, dedupe)


def finish_inactive_details(connection):
    # Retire only the subscription's automatic request. Manual reads and
    # independent process/share jobs on the same card keep their own lifetime.
    connection.execute("""UPDATE jobs SET state='done', result='{"skipped":"inactive_subscription"}',
            step=NULL,error=NULL,error_code=NULL,wait_account=NULL
        WHERE kind='monitor_detail' AND state IN ('waiting','queued','running')
          AND NOT coalesce(json_extract(payload,'$.manual'),0)
          AND NOT EXISTS (SELECT 1 FROM active_monitor_cards WHERE id=json_extract(jobs.payload,'$.id'))""")


def resume_account(platform, role):
    with db.connect(write=True) as connection:
        finish_inactive_details(connection)
        connection.execute("""UPDATE jobs SET state='queued',due=0,error=NULL,error_code=NULL,wait_account=NULL
            WHERE state='waiting' AND error_code IN ('LOGIN_REQUIRED','CHALLENGE')
            AND wait_account=? AND (kind!='submit' OR EXISTS(SELECT 1 FROM submissions WHERE job_id=jobs.id))
            AND (kind!='monitor' OR EXISTS(SELECT 1 FROM creators WHERE id=json_extract(jobs.payload,'$.id') AND paused=0))""", (platform + ":" + role,))


def wake(connection, code):
    connection.execute(
        "UPDATE jobs SET state='queued',due=?,error=NULL,error_code=NULL "
        "WHERE state='waiting' AND error_code=?", (time.time(), code)
    )


# The updater stops the entire process. Track claimed databases even after
# logout, but never open a stale profile for writes or scan unrelated files.
_restart_lock = Lock()
_claims_in_progress = 0
_executing = set()
_claimed_paths = set()
_update_pause_until = 0.0
_restart_ticket = None


_draining = False
_reason = ""
_writers = 0


def paused():
    return _draining or time.monotonic() < _update_pause_until


from contextlib import contextmanager


@contextmanager
def transaction(*, enqueue=False):
    global _writers
    from fastapi import HTTPException
    with _restart_lock:
        if not enqueue and time.monotonic() < _update_pause_until:
            raise HTTPException(409, "正在准备更新，取消更新或等待 30 秒后再保存。")
        _writers += 1
    try:
        yield
    finally:
        with _restart_lock:
            _writers -= 1


async def drain():
    global _draining
    with _restart_lock:
        if paused():
            return dict(ready=False, ticket=None, reason="已有更新检查，取消更新或等待 30 秒后重试。")
        _draining = True
    try:
        for _ in range(6):
            ticket = await asyncio.to_thread(reserve_desktop_restart)
            if ticket or _reason not in ("claim", "worker", "writer", "sync"):
                break
            await asyncio.sleep(.06)
        reason = {
            "claim": "任务领取尚未结束",
            "worker": "后台任务正在执行，正在等待安全停止点",
            "writer": "资料正在写入",
            "sync": "正在保存账户同步进度",
            "running": "有未结束的任务记录，请重新打开应用恢复任务",
            "database": "暂时无法检查资料库",
            "reserved": "上次更新检查仍有效，最多等待 30 秒",
        }.get(_reason, "暂时无法确认更新状态")
        return dict(ready=bool(ticket), ticket=ticket, reason=None if ticket else reason + "。任务已恢复，可再次点击「重启并更新」。")
    finally:
        _draining = False


def reserve_desktop_restart():
    from . import cloud_host
    global _reason
    if not cloud_host.lock.acquire(blocking=False):
        _reason = "sync"
        return None
    try:
        return _reserve()
    finally:
        cloud_host.lock.release()


def _reserve():
    global _reason
    from . import cloud_host
    global _update_pause_until, _restart_ticket
    with _restart_lock:
        if _claims_in_progress or _executing or _writers or time.monotonic() < _update_pause_until:
            _reason = "writer" if _writers else "worker" if _executing else "claim" if _claims_in_progress else "reserved"
            return None
        paths = {db.DATA / "library.sqlite3"}
        for profile in (cloud_host.active, cloud_host.current.get()):
            if profile:
                paths.add(profile.path)
        paths.update(path for path in _claimed_paths if path.parent == db.DATA)
        try:
            for path in paths:
                with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if conn.execute("SELECT 1 FROM jobs WHERE state='running' LIMIT 1").fetchone():
                        _reason = "running"
                        return None
                _claimed_paths.discard(path)
        except sqlite3.Error as error:
            _reason = "writer" if getattr(error, "sqlite_errorcode", 0) & 255 in (5,6) else "database"
            return None
        _restart_ticket = db.uid()
        _update_pause_until = time.monotonic() + 30
        return _restart_ticket


def prepare_desktop_restart():
    return reserve_desktop_restart() is not None


def cancel_desktop_restart(ticket):
    global _update_pause_until, _restart_ticket
    with _restart_lock:
        if ticket and ticket == _restart_ticket:
            _update_pause_until = 0.0
            _restart_ticket = None
            return True
        return False


def claim(kinds, *, worker=None):
    from . import cloud_host
    global _claims_in_progress
    profile = cloud_host.current.get()
    # Never hold the gate while waiting on a cloud lock or a write transaction.
    with _restart_lock:
        if paused():
            return None
        _claims_in_progress += 1
    try:
        job = _claim(kinds)
        if job:
            with _restart_lock:
                if profile:
                    _claimed_paths.add(profile.path)
                if worker is not None:
                    _executing.add(worker)
        return job
    finally:
        with _restart_lock:
            _claims_in_progress -= 1


def _claim(kinds):
    order = "due,created"
    if set(kinds) == {"video"}:
        order = "coalesce(json_extract(payload,'$.manual'),1) DESC,due,created"
    placeholders = ','.join('?' for _ in kinds)
    # An idle worker does not need a writer lock. Recheck inside the atomic
    # UPDATE so concurrent claims still have a single winner.
    args = (time.time(), *kinds)
    with db.connect() as connection:
        if not connection.execute(
            f"SELECT 1 FROM jobs WHERE state='queued' AND due<=? AND kind IN ({placeholders}) LIMIT 1", args
        ).fetchone():
            return None
    with db.connect(write=True) as connection:
        row = connection.execute(
            f"""UPDATE jobs SET state='running',attempts=attempts+1,error=NULL,error_code=NULL,step=NULL
               WHERE id=(SELECT id FROM jobs WHERE state='queued' AND due<=?
                   AND kind IN ({placeholders}) ORDER BY {order},rowid LIMIT 1)
               RETURNING *""", args
        ).fetchone()
    return dict(row) if row else None


def progress(job_id, step):
    with db.connect(write=True) as connection:
        connection.execute("UPDATE jobs SET step=? WHERE id=? AND state='running'", (step, job_id))


def public(job):
    return {
        "id": job["id"], "kind": job["kind"], "state": job["state"],
        "step": job["step"], "error_code": job["error_code"], "error": job["error"],
        "result": json.loads(job["result"]) if job["result"] else None,
        "created": job["created"],
        **({"saved": True, "content_id": job["content_id"]} if job.get("content_id") else {}),
        **({"first_error": job["first_error"]} if job.get("first_error") else {}),
    }


# Retain a bounded number of partial translations across a failed poll.
_translation_previews = {}


def translation_preview(job_id, preview):
    key = (db.profile_data(), job_id)
    _translation_previews[key] = preview
    if len(_translation_previews) > 16:
        _translation_previews.pop(next(iter(_translation_previews)), None)


def with_preview(job):
    result = public(job)
    if job["state"] == "running" and (preview := previews.get(job["id"])):
        result["preview"] = preview
    if job["kind"] == "work_document" and job["state"] in ("queued", "running", "failed", "waiting"):
        partial = _translation_previews.get((db.profile_data(), job["id"]))
        if partial:
            result["preview"] = partial
    return result


def _retire_claim(path, job):
    # The old session cannot use db.connect. Only transition its exact claim,
    # never commit a late result, replay a request or touch a new profile.
    from . import delivery_guard
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        unknown = conn.execute(
            "SELECT 1 FROM delivery_calls WHERE job=? AND result IS NULL", (job["id"],)
        ).fetchone()
        code, message = ("MODEL_CONFIRM", delivery_guard.CONFIRM) if unknown else (
            "PROFILE_INTERRUPTED", "账户已切换，任务已停止。请核对后再决定是否重试。")
        conn.execute("""UPDATE jobs SET state='waiting', error_code=?, error=?, step=NULL,
                        wait_account=NULL WHERE id=? AND state='running' AND attempts=? AND created=?""",
                     (code, message, job["id"], job["attempts"], job["created"]))


def _return_unstarted_claim(path, job):
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("""UPDATE jobs SET state='queued', step=NULL, attempts=max(0,attempts-1)
                        WHERE id=? AND state='running' AND attempts=? AND created=?""",
                     (job["id"], job["attempts"], job["created"]))


async def work(handlers, schedule=None, *, stop=None):
    from . import cloud_host
    profile = cloud_host.current.get()
    worker = object()
    next_schedule = 0
    while (stop is None or not stop.is_set()) and (not profile or profile is cloud_host.active):
        if paused():
            await asyncio.sleep(.2)
            continue
        if schedule and time.monotonic() >= next_schedule:
            try:
                await asyncio.to_thread(schedule)
            except Exception as exc:
                logger.error("Scheduling failed (%s)", type(exc).__name__)
            next_schedule = time.monotonic() + 15
        # Do not block the event loop waiting for an in-flight cloud request.
        pending_claim = asyncio.create_task(asyncio.to_thread(claim, handlers, worker=worker))
        try:
            job = await asyncio.shield(pending_claim)
        except asyncio.CancelledError:
            # Cancelling the await does not stop the SQLite claim thread.
            # Wait for its decision before releasing its in-memory reservation.
            job = await pending_claim
            try:
                if job:
                    path = profile.path if profile else db.DATA / "library.sqlite3"
                    await asyncio.to_thread(_return_unstarted_claim, path, job)
            finally:
                with _restart_lock:
                    _executing.discard(worker)
            raise
        if job is None:
            await asyncio.sleep(0.5)
            continue
        try:
            if not profile or profile is cloud_host.active:
                await _execute(handlers, job)
        finally:
            if profile and profile is not cloud_host.active:
                while True:
                    try:
                        await asyncio.to_thread(_retire_claim, profile.path, job)
                        break
                    except sqlite3.OperationalError as exc:
                        if getattr(exc, "sqlite_errorcode", 0) & 255 not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                            raise
                        await asyncio.sleep(.25)
            with _restart_lock:
                _executing.discard(worker)


async def _execute(handlers, job):
    from . import cloud_host
    state, error_code, error, result, delay = "done", None, None, None, 0
    payload = json.loads(job["payload"])
    account = None
    task_token = current_job.set(job["id"])
    token = model_preferences.set({"default_only": payload.get("default_api", False)})
    try:
        if cloud_host.current.get() and payload.get('id'):
            from .web_delivery import authorize_job
            await asyncio.to_thread(authorize_job,cloud_host.current.get(),payload['id'],job['id'])
        if cloud_host.current.get() and cloud_host.current.get() is not cloud_host.active:
            return
        if paused() and job["kind"] in ("cover","gallery","monitor_detail"):
            raise JobError("UPDATE_PAUSE","更新后继续")
        result = await handlers[job["kind"]](job["id"], payload)
    except JobError as exc:
        error_code, error = exc.code, exc.message
        state = "waiting" if exc.wait else "failed"
        if exc.code in {"LOGIN_REQUIRED","CHALLENGE"} and job["kind"] not in {"login","youtube_login"}:
            owner = payload.get("platform")
            if not owner and payload.get("id"):
                table = "creators" if job["kind"] == "monitor" else "contents"
                owner = (db.one(f"SELECT platform FROM {table} WHERE id=?", (payload["id"],)) or {}).get("platform")
            if owner:
                account = owner + (":owner" if job["kind"] == "metrics" else ":scout")
                state = "waiting"
        if exc.code == "DELIVERY_OFFLINE":
            state, delay = "queued", 10
        if exc.code in ("VIDEO_YIELD","UPDATE_PAUSE"):
            state = "queued"
        if exc.retry and job["attempts"] < 3:
            state, delay = "queued", 5 * 2 ** job["attempts"]
    except Exception as exc:
        logger.error("Task %s failed (%s)", job["kind"], type(exc).__name__)
        state, error_code, error = "failed", "TASK_FAILED", "任务执行失败，请重试。"
    finally:
        current_job.reset(task_token)
        model_preferences.reset(token)
        previews.pop(job["id"], None)
        if state == "done":
            _translation_previews.pop((db.profile_data(), job["id"]), None)
    if cloud_host.current.get() and cloud_host.current.get() is not cloud_host.active:
        return
    with db.connect(write=True) as connection:
        connection.execute(
            """UPDATE jobs SET state=?,error_code=?,error=?,result=?,due=?,wait_account=?,
                      attempts=CASE WHEN ? THEN attempts-1 ELSE attempts END
               WHERE id=? AND state='running'""",
            (state, error_code, error, db.pack(result), retry_due(connection, job, error_code, delay), account,
             state == "waiting" or error_code in ("VIDEO_YIELD","DELIVERY_OFFLINE","UPDATE_PAUSE"), job["id"]),
        )
        if state == "done" and cloud_host.current.get() and job["kind"] in {"analyze","brief","work_document"}:
            connection.execute("DELETE FROM delivery_calls WHERE job=?", (job["id"],))


def reset_interrupted():
    with db.connect(write=True) as connection:
        finish_inactive_details(connection)
        from .delivery_guard import interrupted
        interrupted(connection)
        # A monitor can commit its feed before work() gets to its final UPDATE.
        connection.execute("""UPDATE jobs SET state='done',error_code=NULL,error=NULL,wait_account=NULL,
                result=json_object('new_count',r.new_count)
            FROM monitor_runs r WHERE jobs.kind='monitor' AND jobs.state='running'
                AND jobs.id=r.id AND r.error IS NULL""")
        connection.execute(
            """UPDATE jobs SET state='queued',due=?,attempts=CASE
                     WHEN kind='cover' AND json_extract(payload,'$.authorized_missing')=1
                     THEN attempts ELSE max(attempts-1,0) END WHERE state='running'""",
            (time.time(),),
        )
