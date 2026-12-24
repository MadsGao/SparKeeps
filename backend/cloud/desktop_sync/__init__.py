"""Attach to the authenticated desktop router before include_router."""

from contextlib import closing
from pathlib import Path
from fastapi import HTTPException
from .sync import Desktop, Rejected as Rejected
from .progress import install_progress
from . import light, assets


def install(host, data):
    data = Path(data).resolve()

    @host.router.get("/conflicts")
    def conflicts():
        with host.lock, closing(host.require_profile().open()) as conn:
            client = Desktop(conn, host.active.account, host.active.library)
            return [
                dict(
                    key=r["key"],
                    rev=r["remote"]["rev"],
                    epoch=client.epoch,
                    local=r["local"],
                    remote=r["remote"]["body"],
                )
                for r in client.rows.values()
                if r["remote"]
                and r["local"] is not None
                and r["error"] in ("conflict", "deleted")
                and not r.get("delete_group")
            ]

    @host.router.post("/objects/{key}/resolve")
    def resolve(key: str, decision: dict):
        with host.lock:
            host.sync()
            if not any(
                c["key"] == key and all(c[k] == decision.get(k) for k in ("epoch", "rev", "local"))
                for c in conflicts()
            ):
                raise HTTPException(409, "版本已变化，请重新核对")
            with closing(host.require_profile().open()) as conn:
                client = Desktop(conn, host.active.account, host.active.library)
                try:
                    client.resolve(key, decision.get("choice"))
                except ValueError:
                    raise HTTPException(409, "当前版本无法合并") from None
            return host.sync()

    from .import_local import install_import

    execute = install_progress(host)
    install_import(host, data, execute)
    light.install(host, data, execute)
    assets.install(host, data, execute, data)

    from . import recovery
    recovery.install(host,data)
    from . import history
    history.install(host,data)
    from . import profile
    profile.install(host)
    from . import history_review
    history_review.install(host,data)
