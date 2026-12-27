"""In-process progress for explicit preview syncs. No network or DB work on GET."""

from contextlib import closing
from contextvars import ContextVar
import json
import sqlite3
from threading import Lock
from uuid import UUID, uuid4

from fastapi import HTTPException

current = ContextVar("manual_sync_progress", default=None)


def snapshot(profile, run_id):
    return dict(
        accountId=profile.account,
        runId=run_id,
        status="idle",
        uploaded=0,
        downloaded=0,
        uploadTotal=None,
        downloadTotal=None,
        pending=None,
        conflicts=None,
        failed=None,
        offline=profile.offline,
    )


class Run:
    def __init__(self, profile, run_id):
        self.state = dict(snapshot(profile, run_id), status="running")
        self.recheck_legacy = False
        self.seen = set()
        self.deferred = set()

    def received(self, epoch, rows):
        # A prior request may have committed before its reply was lost.
        # Let the idempotent retry classify that version before counting it.
        ready = []
        for identity, revision, uncertain in rows:
            if uncertain:
                self.deferred.add((epoch, identity, revision))
            else:
                ready.append((identity, revision))
        self.committed("downloaded", epoch, ready)

    def committed(self, direction, epoch, versions):
        # One immutable snapshot per SQLite commit. The sync writer is serialized.
        count = 0
        for identity, revision in versions:
            key = epoch, identity, str(revision)
            if key not in self.seen:
                self.seen.add(key)
                count += 1
        self.state = {**self.state, direction: self.state[direction] + count}

    def measure(self, profile, status):
        counts = dict(pending=None, conflicts=None, failed=None, history=None)
        try:
            pending = conflicts = failed = 0
            with closing(profile.open()) as conn:
                for (data,) in conn.execute("SELECT data FROM sync_objects"):
                    row = json.loads(data)
                    error = row["error"]
                    if error or row["flight"] or row["remote"] or row["base"] != row["local"]:
                        pending += 1
                    if error in ("conflict", "deleted"):
                        conflicts += 1
                    elif error:
                        failed += 1
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='light_docs'").fetchone():
                    queued, blocked = conn.execute(
                        "SELECT count(*),coalesce(sum(conflict),0) FROM light_docs WHERE pending IS NOT NULL"
                    ).fetchone()
                    pending += queued
                    conflicts += blocked
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='asset_docs'").fetchone():
                    queued, errors = conn.execute(
                        "SELECT count(*),coalesce(sum(failed!=0),0) FROM asset_docs WHERE pending IS NOT NULL"
                    ).fetchone()
                    pending += queued
                    failed += errors
                from .history import status as history_status
                bound=history_status(conn)
                history=json.loads(bound[1]) if bound else {}
                from .light import incomplete
                problems=incomplete(conn,history)
                if problems:history["incomplete"]=problems
            counts = dict(pending=pending, conflicts=conflicts, failed=failed,history=history)
            if status=="completed" and (pending or failed or conflicts or any(history.values())):
                status="partial"
        except (sqlite3.Error, ValueError, KeyError, TypeError):
            # Telemetry must not replace a successful sync or its original error.
            pass
        finally:
            self.state = dict(self.state, status=status, offline=profile.offline, **counts)

    def finish(self, profile, status):
        if status == "completed":
            for epoch, identity, revision in self.deferred:
                self.committed("downloaded", epoch, [(identity, revision)])
        self.deferred.clear()
        self.measure(profile, status)
        self.seen.clear()


def install_progress(host):
    # Replace only the HTTP entry point before include_router. Background sync
    # and conflict decisions continue to call host.sync directly.
    registration = Lock()
    router = host.router
    route = next(r for r in router.routes if r.endpoint is host.sync)
    router.routes.remove(route)

    @router.get("/progress")
    async def progress(runId: UUID | None = None):
        profile = host.require_profile()
        runs = getattr(profile, "manual_runs", {})
        with registration:
            key = str(runId) if runId else next(reversed(runs), None)
            run = runs.get(key)
        return run.state if run else snapshot(profile, key)

    def execute(runId, prepare=None):
        with host.reserve_sync():
            return execute_reserved(runId, prepare)

    def execute_reserved(runId, prepare):
        profile = host.require_profile()
        with registration:
            if not hasattr(profile, "manual_runs"):
                profile.manual_runs = {}
            runs = profile.manual_runs
            key = str(runId or uuid4())
            if key in runs:
                raise HTTPException(409, "本轮已执行，请读取进度")
            if any(run.state["status"] == "running" for run in runs.values()):
                raise HTTPException(409, "同步正在进行，请读取当前进度")
            if len(runs) >= 16:
                del runs[next(iter(runs))]
            run = runs[key] = Run(profile, key)
            run.recheck_legacy = prepare is None
        token = current.set(run)
        status = "failed"
        try:
            with host.lock:
                host.require_profile()
                run.measure(profile, "running")
                if not prepare:
                    with closing(profile.open()) as db,db:
                        db.execute("UPDATE asset_docs SET failed=0 WHERE failed=2")
                imported = prepare() if prepare else None
            result = host.sync()
            if prepare:
                result["imported"] = imported
            status = "completed"
        finally:
            current.reset(token)
            with host.lock:
                run.finish(profile, status)
        return dict(result, progress=run.state)


    @router.post("/sync")
    def manual(runId: UUID | None = None):
        return execute(runId)

    return execute
