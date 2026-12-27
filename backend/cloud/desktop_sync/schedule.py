from datetime import datetime, timedelta
from time import time


DEFAULT_TIME = "18:00"
RETRY_DELAYS = (30, 120, 600)


def now():
    return time()


def occurrence(day, at):
    # Naive datetimes use the current system timezone, including the offset on
    # the selected date. A nonexistent wall time advances through the DST gap.
    return datetime.fromisoformat(f"{day}T{at}").timestamp()


def next_day(stamp, at):
    day = datetime.fromtimestamp(stamp).date()
    if occurrence(day, at) <= stamp:
        day += timedelta(days=1)
    return day.isoformat()


def setup(db, initial=False):
    db.execute("""CREATE TABLE IF NOT EXISTS sync_schedule(
        id INTEGER PRIMARY KEY CHECK(id=1), at TEXT NOT NULL,
        day TEXT NOT NULL, pending INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0, retry REAL NOT NULL DEFAULT 0,
        failure TEXT)""")
    db.execute("INSERT OR IGNORE INTO sync_schedule(id,at,day,pending) VALUES(1,?,?,?)",
               (DEFAULT_TIME, next_day(now(), DEFAULT_TIME), int(initial)))


def state(db):
    return db.execute("""SELECT automatic,at,day,pending,attempts,retry,failure
                         FROM profile_options JOIN sync_schedule USING(id)""").fetchone()


def describe(db):
    enabled, at, day, pending, _, retry, failure = state(db)
    stamp = now()
    return dict(syncTime=at, nextSync=int(occurrence(day, at)*1000) if enabled else None,
                catchup=bool(enabled and (pending or occurrence(day, at) <= stamp)),
                syncRetry=int(retry*1000) if enabled and pending and retry > stamp else None,
                syncFailure=failure)


def configure(db, enabled, at=None):
    previous, old_at, *_ = state(db)
    at = at if at is not None else old_at
    with db:
        db.execute("UPDATE profile_options SET automatic=? WHERE id=1", (enabled,))
        if bool(previous) != enabled or old_at != at:
            db.execute("""UPDATE sync_schedule SET at=?,day=?,pending=0,attempts=0,retry=0
                          WHERE id=1""", (at, next_day(now(), at)))


def due(db):
    enabled, at, day, pending, _, retry, _ = state(db)
    stamp = now()
    return bool(enabled and (retry <= stamp if pending else occurrence(day, at) <= stamp))


def claim(db):
    """Persist one outstanding occurrence, coalescing all elapsed dates."""
    enabled, at, day, pending, attempts, retry, failure = state(db)
    stamp = now()
    due = occurrence(day, at) <= stamp
    if not enabled or not (retry <= stamp if pending else due):
        return None
    if due:
        day = max(day, next_day(stamp, at))
        if not pending:
            attempts, retry = 0, 0
    with db:
        db.execute("UPDATE sync_schedule SET day=?,pending=1,attempts=?,retry=? WHERE id=1",
                   (day, attempts, retry))
    return "probe" if attempts > len(RETRY_DELAYS) and failure == "offline" else "sync"


def finished(db, outcome, *, scheduled):
    with db:
        enabled, _, _, pending, attempts, _, _ = state(db)
        db.execute("UPDATE sync_schedule SET failure=? WHERE id=1", (outcome,))
        if not scheduled:
            if outcome is None:
                db.execute("UPDATE sync_schedule SET pending=0,attempts=0,retry=0 WHERE id=1")
            return
        if not enabled:
            return
        if outcome in ("offline", "unavailable", "interrupted"):
            if outcome == "interrupted":
                delay = 1
            elif attempts < len(RETRY_DELAYS):
                delay = RETRY_DELAYS[attempts]
                attempts += 1
            elif outcome == "offline":
                # Further full rounds require successful connectivity. A small
                # authenticated probe can recover when the app was left open.
                delay = 900
                attempts = len(RETRY_DELAYS) + 1
            else:
                delay = None
            if delay is not None and pending:
                db.execute("UPDATE sync_schedule SET attempts=?,retry=? WHERE id=1",
                           (attempts, now()+delay))
                return
        db.execute("UPDATE sync_schedule SET pending=0,attempts=0,retry=0 WHERE id=1")


def connected(db):
    """An already necessary account/delivery request can wake an offline slot."""
    with db:
        db.execute("""UPDATE sync_schedule SET retry=0 WHERE id=1 AND pending=1
                      AND failure='offline'""")
