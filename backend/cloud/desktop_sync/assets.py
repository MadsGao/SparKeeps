"""Optional stage-five bindings. No raw images or cache names in the outbox."""

from base64 import b64encode
from contextlib import closing
from hashlib import sha256
import json
import re
import secrets
import sqlite3
from uuid import UUID, uuid4, uuid5

import httpx
from fastapi import HTTPException, Response

from . import asset_source, light
from .core import Rejected, encode, billable


def setup(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS asset_docs(
          k TEXT PRIMARY KEY, rev TEXT, digest TEXT, op TEXT, pending BLOB, failed INTEGER DEFAULT 0)""")
        db.execute("CREATE TABLE IF NOT EXISTS asset_cursor(epoch TEXT PRIMARY KEY, seq TEXT)")


def pull(client, api):
    db = client.db
    cursor = db.execute("SELECT seq FROM asset_cursor WHERE epoch=?", (client.epoch,)).fetchone()
    if not cursor:
        with db:
            if db.execute("SELECT 1 FROM asset_cursor").fetchone():
                # A new epoch invalidates old bindings, never silently replay them.
                db.execute("DELETE FROM asset_docs WHERE pending IS NULL")
                db.execute("UPDATE asset_docs SET failed=1 WHERE pending IS NOT NULL")
            db.execute("DELETE FROM asset_cursor")
            db.execute("INSERT INTO asset_cursor VALUES(?,'0')", (client.epoch,))
    after = cursor[0] if cursor else "0"
    while True:
        page = api.request("GET", "assets", params=dict(epoch=client.epoch, after=after, limit=100))
        if page["epoch"] != client.epoch or (page["hasMore"] and int(page["next"]) <= int(after)):
            raise Rejected("reset_required")
        received = []
        with db:
            for entry in page["changes"]:
                if entry["lib"] != client.lib:
                    continue
                key = entry["kind"] + ":" + entry["id"]
                digest = (entry["body"] or {}).get("digest")
                # Backfill only inserts missing bindings. Any remote version,
                # including a tombstone, supersedes an unacknowledged insert.
                changed = db.execute(
                    """INSERT INTO asset_docs(k,rev,digest) VALUES(?,?,?)
                    ON CONFLICT(k) DO UPDATE SET rev=excluded.rev,digest=excluded.digest,
                    pending=NULL,op=NULL,failed=0 WHERE CAST(asset_docs.rev AS INTEGER)<CAST(excluded.rev AS INTEGER)""",
                    (key, entry["rev"], digest),
                )
                if changed.rowcount:
                    received.append((key, entry["rev"]))
            after = page["next"]
            db.execute("UPDATE asset_cursor SET seq=? WHERE epoch=?", (after, client.epoch))
        if client.progress:
            client.progress.committed("downloaded", client.epoch, received)
        if not page["hasMore"]:
            return


def flush(client, api):
    db = client.db
    if api.summary.get("assetsSupported") is True:
        pull(client, api)
        for (key,) in list(db.execute("SELECT k FROM asset_docs WHERE pending IS NOT NULL AND NOT failed")):
            slot = db.execute(
                "SELECT op,pending FROM asset_docs WHERE k=? AND pending IS NOT NULL", (key,)
            ).fetchone()
            if not slot:
                continue
            op, data = slot
            kind, identity = key.split(":")
            req = dict(
                epoch=client.epoch,
                lib=client.lib,
                op=op,
                kind=kind,
                id=identity,
                base="0",
                body=dict(data=b64encode(data).decode("ascii")),
            )
            try:
                ack = api.request("POST", "assets", json=req)
            except Rejected as error:
                if str(error) == "reset_required":
                    raise
                pull(client, api)
                with db:
                    if str(error) == "asset_limit":
                        # Stop this batch too. Later slots share this account's
                        # byte budget. Resume only on an explicit retry.
                        db.execute("UPDATE asset_docs SET failed=2 WHERE pending IS NOT NULL AND NOT failed")
                        break
                    if str(error) == "unavailable":
                        raise
                    if str(error) != "invalid_parent":
                        db.execute("UPDATE asset_docs SET failed=1 WHERE op=?", (op,))
                continue
            with db:
                db.execute(
                    "UPDATE asset_docs SET rev=?,digest=?,pending=NULL,op=NULL WHERE op=?",
                    (ack["revision"], sha256(data).hexdigest(), op),
                )
            if client.progress:
                client.progress.committed("uploaded", client.epoch, [(key, ack["revision"])])
    return {
        k: "failed" if failed else "pending"
        for k, failed in db.execute("SELECT k,failed FROM asset_docs WHERE pending IS NOT NULL")
    }


def decorate(client, profile, info):
    info.update(
        assetFailed=0,
        assetLimited=0,
        assetsSupported=profile.api.summary.get("assetsSupported") is True,
        creatorPauseSupported=profile.api.summary.get("creatorPauseSupported") is True,
    )
    creators = {r["id"]: r for r in info["creators"]}
    feeds = {r["id"]: r for r in info["feeds"]}
    for key, rev in client.db.execute("SELECT k,rev FROM light_docs WHERE k LIKE 'creator:%'"):
        creator = creators.get(key.split(":")[1])
        if creator:
            creator["revision"] = rev
            if info["creatorPauseSupported"]:
                creator.setdefault("paused", False)
    for key, digest, pending, failed in client.db.execute(
        "SELECT k,digest,pending IS NOT NULL,failed FROM asset_docs"
    ):
        info["pending"] += pending
        info["assetFailed"] += int(bool(failed))
        info["assetLimited"] += int(failed == 2)
        if not digest or not info["assetsSupported"]:
            continue
        kind, identity = key.split(":")
        if kind == "accountAvatar" and identity == profile.account:
            info["accountAvatar"] = digest
        elif kind == "creatorAvatar" and identity in creators:
            creators[identity]["avatar"] = digest
        elif kind.startswith("feed") and identity in feeds:
            feeds[identity]["cover" if kind == "feedCover" else "authorAvatar"] = digest
        elif kind.startswith("item"):
            obj = client.rows.get(client.ids.get(identity))
            if obj and billable("item", obj["local"]):
                info["meta"].setdefault(light.desktop_key(obj), {})[
                    "cover" if kind == "itemCover" else "authorAvatar"
                ] = digest
    return info


def collect(client, data, root, can_pause, *, native_path=None, selection=None):
    from .codec import encode_asset

    db = client.db
    bindings = set(k for (k,) in db.execute("SELECT k FROM asset_docs"))
    parents = {
        k: (rev, json.loads(body))
        for k, rev, body in db.execute(
            "SELECT k,rev,body FROM light_docs WHERE body IS NOT NULL AND body!='null' AND pending IS NULL"
        )
    }
    pictures, pauses, cache = {}, {}, {}
    path=native_path or data/"library.sqlite3"
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as source:
        ids = tuple(selection["work"]) if selection is not None else ()
        clause = "" if selection is None else " AND id IN (" + ",".join("?" for _ in ids) + ")"
        expected = {cid for cid, in source.execute(
            "SELECT id FROM contents WHERE (kind='video' OR coalesce(cover,'')!='')" + clause, ids)}
    counts = dict(covers=0, authorAvatars=0, creatorAvatars=0, missing=0)
    for kind, cid, avatars, paused in asset_source.rows(path, selection):
        source = ("post" if kind == "item" else kind) + ":" + cid
        identity = str(uuid5(UUID(client.lib), "stage5-import:" + client.account + ":" + source))
        if native_path and kind=="item":
            obj=client.rows.get(source)
            if not obj or not obj.get("native_detail"):continue
            identity=obj["id"]
        key = kind + ":" + identity
        if kind == "item":
            row = client.rows.get(client.ids.get(identity))
            if (
                not row
                or row["remote"]
                or row["error"]
                or not billable("item", row["local"])
                or not row["base"]
            ):
                continue
        elif key not in parents:
            continue
        elif kind == "creator" and paused == 1 and can_pause:
            rev, body = parents[key]
            if "paused" not in body:
                pauses[key] = (rev, {**body, "paused": True})
        entries = [("Avatar", "avatars", avatars, "creatorAvatars" if kind == "creator" else "authorAvatars")]
        if kind != "creator":
            entries.append(("Cover", "covers", [cid], "covers"))
        for suffix, folder, keys, count in entries:
            slot = kind + suffix + ":" + identity
            if slot in bindings:
                continue
            for name in keys:
                if (folder, name) not in cache:
                    raw = asset_source.cached(root, folder, name)
                    try:
                        cache[folder, name] = encode_asset(raw, kind + suffix) if raw else None
                    except ValueError:
                        cache[folder, name] = None
                if cache[folder, name]:
                    pictures[slot] = cache[folder, name]
                    counts[count] += 1
                    break
            else:
                if (suffix=="Cover" and cid in expected) or (suffix=="Avatar" and any(keys)):
                    counts["missing"] += 1
    return pictures, pauses, counts


def install(host, data, execute, root):
    def plan(token=None):
        profile = host.require_profile()
        with closing(profile.open()) as db:
            client = host.Desktop(db, profile.account, profile.library)
            try:
                me = profile.api.me()
                if (
                    me["accountId"] != profile.account
                    or me["epoch"] != client.epoch
                    or client.lib not in me["libraryIds"]
                ):
                    raise HTTPException(409, "账号版本变化")
                supported = me.get("assetsSupported") is True
                if not supported:
                    if token is None:
                        return dict(
                            accountId=profile.account,
                            supported=False,
                            snapshot=None,
                            covers=0,
                            authorAvatars=0,
                            creatorAvatars=0,
                            pauses=0,
                            missing=0,
                        )
                    raise HTTPException(409, "当前服务不支持图片")
                if token is not None:
                    client.pull(profile.api, client.epoch)
                    light.pull(client, profile.api)
                    pull(client, profile.api)
                pictures, pauses, counts = collect(
                    client, data, root, me.get("creatorPauseSupported") is True
                )
            except (Rejected, httpx.HTTPError):
                raise HTTPException(503, "请稍后重试") from None
            except (ImportError, OSError, sqlite3.Error, ValueError):
                raise HTTPException(409, "请核对快照和本机图片组件") from None
            digest = sha256(
                encode(
                    [
                        client.account,
                        client.lib,
                        client.epoch,
                        pauses,
                        counts,
                        {k: sha256(v).hexdigest() for k, v in pictures.items()},
                    ]
                ).encode()
            ).hexdigest()
            if token is None:
                token = secrets.token_urlsafe(24)
                profile.asset_plan = (token, digest)
                return dict(
                    accountId=profile.account,
                    snapshot=token,
                    supported=supported,
                    pauses=len(pauses),
                    **counts,
                )
            if getattr(profile, "asset_plan", None) != (token, digest):
                raise HTTPException(409, "图片或订阅有变化，请重新核对")
            with db:
                db.executemany(
                    "INSERT INTO asset_docs(k,rev,op,pending) VALUES(?,'0',?,?)",
                    ((k, str(uuid4()), v) for k, v in pictures.items()),
                )
                for key, (_, body) in pauses.items():
                    light.queue(db, key, body)
            profile.asset_plan = None
            return len(pictures) + len(pauses)

    @host.router.get("/assets/preview")
    def preview():
        with host.lock:
            return plan()

    @host.router.post("/assets/backfill")
    def backfill(body: dict, runId: UUID | None = None):
        with host.lock:
            if (
                body.get("accountId") != host.require_profile().account
                or body.get("confirm") is not True
                or not isinstance(body.get("snapshot"), str)
            ):
                raise HTTPException(409, "请确认当前账号和范围")
            return execute(runId, lambda: plan(body["snapshot"]))

    @host.router.post("/assets/retry")
    def retry(body: dict, runId: UUID | None = None):
        with host.lock:
            profile = host.require_profile()
            if body.get("accountId") != profile.account or body.get("confirm") is not True:
                raise HTTPException(409, "请核对当前账号")

            def prepare():
                with closing(profile.open()) as db, db:
                    return db.execute("UPDATE asset_docs SET failed=0 WHERE failed!=0").rowcount

            return execute(runId, prepare)

    @host.router.get("/assets/{digest}")
    def read(digest: str, accountId: str):
        with host.lock:
            profile = host.require_profile()
            if profile.account != accountId or not re.fullmatch("[0-9a-f]{64}", digest):
                raise HTTPException(404)
            with closing(profile.open()) as db:
                row = db.execute(
                    "SELECT k FROM asset_docs WHERE digest=? ORDER BY k LIKE '%Cover:%' DESC LIMIT 1",
                    (digest,),
                ).fetchone()
            if not row:
                raise HTTPException(404)
        try:
            from .codec import validate_asset

            response = profile.api.http.get("assets/" + digest)
            if (
                response.status_code != 200
                or validate_asset(response.content, row[0].split(":")[0])["digest"] != digest
            ):
                raise HTTPException(404)
        except (ImportError, httpx.HTTPError, ValueError, RuntimeError):
            raise HTTPException(404) from None
        with host.lock:
            if host.require_profile() is not profile:
                raise HTTPException(404)
            with closing(profile.open()) as db:
                if not db.execute("SELECT 1 FROM asset_docs WHERE k=? AND digest=?", (row[0], digest)).fetchone():
                    raise HTTPException(404)
            if row[0].startswith("itemCover:"):
                from lgk.account_cache import store_received

                try:
                    store_received(profile, digest, response.content)
                except (OSError, sqlite3.Error):
                    pass  # a read-only cache must not hide the cloud image
        return Response(
            response.content, media_type="image/webp", headers={"X-Content-Type-Options": "nosniff"}
        )

    @host.router.post("/light/creators/{identity}/pause")
    def pause(identity: UUID, body: dict):
        with host.lock, closing(host.require_profile().open()) as db:
            profile = host.require_profile()
            key = "creator:" + str(identity)
            if (
                body.get("accountId") != profile.account
                or type(body.get("paused")) is not bool
                or profile.api.summary.get("creatorPauseSupported") is not True
            ):
                raise HTTPException(409, "请核对账号及暂停操作")
            row = db.execute("SELECT rev,body,pending,conflict FROM light_docs WHERE k=?", (key,)).fetchone()
            if not row or row[0] != body.get("revision") or row[3] or not json.loads(row[1] or "null"):
                raise HTTPException(409, "订阅已有变化，请重新核对")
            creator = json.loads(row[2] or row[1])
            if creator.get("paused") != body["paused"]:
                with db:
                    light.queue(db, key, {**creator, "paused": body["paused"]})
                host.dirty.set()
            return dict(ok=True)
