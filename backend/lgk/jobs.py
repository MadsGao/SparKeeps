import asyncio
import json
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass

from . import db

logger = logging.getLogger(__name__)
previews = {}
model_preferences = ContextVar("model_preferences", default=None)


@dataclass
class JobError(Exception):
    code: str
    message: str
    retry: bool = False
    wait: bool = False


def enqueue(connection, kind, payload, dedupe=None):
    job_id = db.uid()
    now = time.time()
    row = connection.execute(
        """INSERT INTO jobs(id,kind,payload,dedupe,state,due,created)
           VALUES (?,?,?,?,'queued',?,?) ON CONFLICT DO NOTHING RETURNING id""",
        (job_id, kind, db.pack(payload), dedupe, now, now),
    ).fetchone()
    if row:
        return row["id"]
    return connection.execute(
        "SELECT id FROM jobs WHERE dedupe=? AND state IN ('queued','running','waiting')",
        (dedupe,),
    ).fetchone()["id"]


def submit(kind, payload, dedupe=None):
    with db.connect(write=True) as connection:
        return enqueue(connection, kind, payload, dedupe)


def wake(connection, code):
    connection.execute(
        "UPDATE jobs SET state='queued',due=?,error=NULL,error_code=NULL "
        "WHERE state='waiting' AND error_code=?", (time.time(), code)
    )


# A short lease prevents another worker from starting while the desktop exits.
_update_pause_until = 0.0


def prepare_desktop_restart():
    global _update_pause_until
    _update_pause_until = time.monotonic() + 30
    return db.one("SELECT 1 FROM jobs WHERE state='running' LIMIT 1") is None


def claim(kinds):
    if time.monotonic() < _update_pause_until:
        return None
    placeholders = ','.join('?' for _ in kinds)
    with db.connect(write=True) as connection:
        row = connection.execute(
            f"""UPDATE jobs SET state='running',attempts=attempts+1,error=NULL,error_code=NULL,step=NULL
               WHERE id=(SELECT id FROM jobs WHERE state='queued' AND due<=?
                   AND kind IN ({placeholders}) ORDER BY due,created LIMIT 1)
               RETURNING *""", (time.time(), *kinds)
        ).fetchone()
    return dict(row) if row else None


def progress(job_id, step):
    with db.connect(write=True) as connection:
        connection.execute("UPDATE jobs SET step=? WHERE id=?", (step, job_id))


def public(job):
    return {
        "id": job["id"], "kind": job["kind"], "state": job["state"],
        "step": job["step"], "error_code": job["error_code"], "error": job["error"],
        "result": json.loads(job["result"]) if job["result"] else None,
        "created": job["created"],
    }


def with_preview(job):
    result = public(job)
    if job["state"] == "running" and (preview := previews.get(job["id"])):
        result["preview"] = preview
    return result


async def work(handlers, schedule=None):
    next_schedule = 0
    while True:
        if schedule and time.monotonic() >= next_schedule:
            try:
                schedule()
            except Exception as exc:
                logger.error("Scheduling failed (%s)", type(exc).__name__)
            next_schedule = time.monotonic() + 15
        job = claim(handlers)
        if job is None:
            await asyncio.sleep(0.5)
            continue

        state, error_code, error, result, delay = "done", None, None, None, 0
        payload = json.loads(job["payload"])
        token = model_preferences.set({"default_only": payload.get("default_api", False)})
        try:
            result = await handlers[job["kind"]](job["id"], payload)
        except JobError as exc:
            error_code, error = exc.code, exc.message
            state = "waiting" if exc.wait else "failed"
            if exc.retry and job["attempts"] < 3:
                state, delay = "queued", 5 * 2 ** job["attempts"]
        except Exception as exc:
            logger.error("Task %s failed (%s)", job["kind"], type(exc).__name__)
            state, error_code, error = "failed", "TASK_FAILED", "任务执行失败，请重试。"
        finally:
            model_preferences.reset(token)
            previews.pop(job["id"], None)
        with db.connect(write=True) as connection:
            connection.execute(
                """UPDATE jobs SET state=?,error_code=?,error=?,result=?,due=?,
                          attempts=CASE WHEN ?='waiting' THEN attempts-1 ELSE attempts END
                   WHERE id=? AND state='running'""",
                (state, error_code, error, db.pack(result), time.time() + delay, state, job["id"]),
            )


def reset_interrupted():
    with db.connect(write=True) as connection:
        connection.execute(
            "UPDATE jobs SET state='queued',due=?,attempts=max(attempts-1,0) WHERE state='running'",
            (time.time(),),
        )
