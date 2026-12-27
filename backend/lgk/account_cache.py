"""Only read the authorized original library or this account's own bindings."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from uuid import UUID, uuid5

import httpx
from cloud.desktop_sync import history, asset_source, codec
from cloud.desktop_sync.core import Rejected
from . import cloud_host, db


def publish(profile, cid, raw, *, replace=False):
    from .covers import local_cover
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",cid):
        return False
    if profile is not cloud_host.active or profile is not cloud_host.current.get():
        return False
    folder = profile.path.with_suffix(".files")/"covers"
    if folder.is_symlink():
        return False
    folder.mkdir(mode=0o700,exist_ok=True)
    target = folder/(cid+".webp")
    if not replace and local_cover(cid):
        return True
    with tempfile.NamedTemporaryFile(dir=folder, delete_on_close=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            if replace:
                os.replace(path,target)
                for ext in ("jpeg", "png"):
                    (folder/(cid+"."+ext)).unlink(missing_ok=True)
                return True
            os.link(path,target)
        except FileExistsError:
            return bool(local_cover(cid))
        finally:
            path.unlink(missing_ok=True)
    return True


def reuse(profile, client, data, source, scope):
    """The deterministic association is checked before copying original bytes."""
    from .covers import local_cover
    if profile is not cloud_host.active or profile is not cloud_host.current.get():
        return
    for item in source[0]:
        original = item["id"]
        uid = str(uuid5(UUID(profile.library),"stage5-import:"+profile.account+":post:"+original))
        key = client.ids.get(uid)
        if not key or not key.startswith("post:") or not client.rows[key]["local"]:
            continue
        cid = key[5:]
        if local_cover(cid):
            archive(client.db,cid)
            continue
        raw = asset_source.cached(data,"covers",original)
        if raw:
            try:
                if history.identity(data/"library.sqlite3") != json.loads(scope)[3]:
                    raise ValueError("source changed")
                if publish(profile,cid,codec.encode_asset(raw,"itemCover")):
                    archive(client.db,cid)
            except (OSError,ValueError):
                continue


def archive(conn,cid):
    conn.execute("""UPDATE jobs SET state='done',error=NULL,error_code=NULL,step=NULL
        WHERE dedupe=? AND kind='cover' AND state IN ('queued','failed','waiting')
        AND coalesce(error_code,'') NOT IN ('CANCELLED','REMOVED','MODEL_CONFIRM')""",("cover:"+cid,))


def store_received(profile,digest,raw):
    with cloud_host.lock:
        if profile is not cloud_host.active:
            return
        with closing(profile.open()) as conn,conn:
            for (cid,) in conn.execute("""SELECT substr(s.key,6) FROM sync_objects s
                JOIN asset_docs a ON a.k='itemCover:'||s.id
                JOIN contents c ON c.id=substr(s.key,6)
                WHERE a.digest=? AND s.key LIKE 'post:%' AND c.cloud_member=1""",(digest,)):
                if publish(profile,cid,raw,replace=True):
                    archive(conn,cid)


def binding(cid):
    return db.one("""SELECT a.digest,a.pending,a.failed FROM sync_objects s
        JOIN asset_docs a ON a.k='itemCover:'||s.id WHERE s.key=?""",("post:"+cid,))


def cover_bindings(ids):
    if not ids or not cloud_host.current.get():
        return {}
    placeholders = ",".join("?" for _ in ids)
    return {row["id"]: row for row in db.rows(f"""SELECT substr(s.key,6) AS id,a.digest
        FROM sync_objects s JOIN asset_docs a ON a.k='itemCover:'||s.id
        WHERE s.key IN ({placeholders})""", tuple("post:"+cid for cid in ids))}


def restore(cid):
    from .jobs import JobError
    profile = cloud_host.require_profile()
    slot = binding(cid)
    if not slot:
        return False
    raw = slot["pending"]
    try:
        if raw is None:
            if not slot["digest"]:
                raise JobError("COVER_PRIVATE","云端封面已移除，请核对后再试。",wait=True)
            if profile.offline:
                raise OSError("profile offline")
            response = profile.api.http.get("assets/"+slot["digest"],timeout=5)
            response.raise_for_status()
            raw = response.content
        digest = codec.validate_asset(raw,"itemCover")["digest"]
        if not slot["pending"] and digest != slot["digest"]:
            raise ValueError("digest mismatch")
        with cloud_host.lock:
            if cloud_host.require_profile() is not profile or binding(cid)!=slot:
                raise ValueError("binding changed")
            if not publish(profile,cid,raw,replace=bool(slot["digest"])):
                raise ValueError("cache unavailable")
        return True
    except (OSError,ValueError,httpx.HTTPError) as exc:
        raise JobError("COVER_OFFLINE","云端封面暂不可用，联网后可重试。",wait=True) from exc


def source_allowed(profile, client, data, row):
    from . import media_identity
    consent = history.status(client.db)
    if not consent or profile.offline or not client.epoch:
        return False
    me = profile.api.me()
    if not me.get("assetsSupported") or me["epoch"] != client.epoch or history.scope(profile, data, me) != consent[0]:
        return False
    resolved = media_identity.resolve(dict(row))
    pair = media_identity.PATTERNS.get(resolved.get("platform"))
    if not pair:
        return False
    # Re-derive the public ID from the canonical URL even when a local ID exists.
    url_identity = media_identity.resolve({**resolved, "external_id": None})
    return bool(url_identity.get("external_id") and url_identity["external_id"] == resolved.get("external_id"))


def repair_missing(profile, client, data):
    """Called after a successful asset pull under account authorization."""
    from . import covers, jobs
    if profile is not cloud_host.active or profile is not cloud_host.current.get():
        return
    if profile.offline or not profile.api.summary.get("assetsSupported"):
        return
    with client.db:
        client.db.execute("""UPDATE jobs SET state='queued',due=0,error=NULL,error_code=NULL
            WHERE state='waiting' AND kind='cover' AND error_code='COVER_OFFLINE'
              AND json_extract(payload,'$.authorized_missing')=1""")
        client.db.execute("CREATE TABLE IF NOT EXISTS cover_repair_attempts(id TEXT PRIMARY KEY)")
        if not client.db.in_transaction:
            client.db.execute("BEGIN IMMEDIATE")
        rows = client.db.execute("""SELECT c.* FROM contents c JOIN sync_objects s ON s.key='post:'||c.id
            WHERE c.kind='video' AND c.cloud_member=1 AND c.ignored=0 AND c.card_only=0
              AND json_type(s.data,'$.base')='object' AND json_type(s.data,'$.local')='object'
              AND coalesce(json_type(s.data,'$.remote'),'null')='null'
              AND coalesce(json_type(s.data,'$.error'),'null')='null'
              AND NOT EXISTS(SELECT 1 FROM asset_docs a WHERE a.k='itemCover:'||s.id)
              AND NOT EXISTS(SELECT 1 FROM cover_repair_attempts r WHERE r.id=c.id)
              AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.dedupe='cover:'||c.id AND j.state IN ('queued','running','waiting'))
            LIMIT 25""").fetchall()
        for row in rows:
            if covers.local_cover(row["id"]) or not source_allowed(profile, client, data, row):
                continue
            if not client.db.execute("INSERT OR IGNORE INTO cover_repair_attempts VALUES(?)", (row["id"],)).rowcount:
                continue
            jobs.enqueue(client.db, "cover", {"id": row["id"], "authorized_missing": True}, "cover:"+row["id"])


def confirm_missing(cid):
    from cloud.desktop_sync import Desktop
    from cloud.desktop_sync import assets
    profile = cloud_host.require_profile()
    if profile.offline:
        from .jobs import JobError
        raise JobError("COVER_OFFLINE", "云端封面暂不可用，联网后可重试。", wait=True)
    with cloud_host.lock, closing(profile.open()) as conn:
        client = Desktop(conn, profile.account, profile.library)
        row = conn.execute("SELECT * FROM contents WHERE id=?", (cid,)).fetchone()
        if not row:
            return False
        try:
            if not source_allowed(profile, client, db.DATA, row):
                return False
            assets.pull(client, profile.api)
        except (Rejected, httpx.HTTPError, TimeoutError) as exc:
            from .jobs import JobError
            raise JobError("COVER_OFFLINE", "云端封面暂不可用，联网后可重试。", wait=True) from exc
        from .covers import local_cover
        return binding(cid) is None and not local_cover(cid)
