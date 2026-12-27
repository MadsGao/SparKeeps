import json
import os
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("LGK_DATA", ROOT / "data")).resolve()


def profile_data():
    from . import cloud_host
    profile = cloud_host.current.get()
    return profile.path.with_suffix(".files") if profile else DATA


def credential_key(kind):
    from . import cloud_host
    profile = cloud_host.current.get()
    if profile and kind != "sparkeeps-cloud-v1":
        kind = f"{profile.account}/{profile.library}/{kind}"
    return f"{os.environ.get('LGK_CREDENTIAL_PATH', DATA)}/{kind}"


def uid():
    return uuid4().hex


def pack(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


@contextmanager
def connect(*, write=False, enqueue=False):
    from . import cloud_host
    profile = cloud_host.current.get()
    from . import jobs
    with (jobs.transaction(enqueue=enqueue) if write else nullcontext()), (cloud_host.lock if profile and write else nullcontext()):
        if profile:
            cloud_host.require_profile()
        connection = sqlite3.connect(profile.path if profile else DATA / "library.sqlite3", timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
                if profile:
                    from .jobs import current_job,JobError
                    running=current_job.get()
                    if running and connection.execute("SELECT 1 FROM jobs WHERE id=? AND error_code='REMOVED'",(running,)).fetchone():
                        raise JobError('REMOVED','原投递已撤回。')
            yield connection
            changed = profile and write and connection.total_changes
            if changed:
                cloud_host.capture(connection)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


DEVICE_KEYS = frozenset(("playback_mode","auto_download","auto_transcribe",
    "video_cache_days","clear_read_videos","cache_days","auto_transcribe_monitored",
    "asr_model","asr_unverified_models"))


@contextmanager
def device(*,write=False):
    # Device preferences live in the original settings table. Never change
    # context for credentials or account data outside this explicit allowlist.
    from . import cloud_host
    token = cloud_host.current.set(None)
    try:
        with connect(write=write) as conn:
            yield conn
    finally:
        cloud_host.current.reset(token)


def initialize():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect() as connection:
        migrate(connection)

    from . import iris_index
    iris_index.refresh()


def snapshot_before_upgrade(connection, version="036"):
    import tempfile
    path = Path(connection.execute("PRAGMA database_list").fetchone()[2])
    if not path.is_file() or not connection.execute("SELECT 1 FROM migrations LIMIT 1").fetchone():
        return
    folder = path.parent/"backups"
    folder.mkdir(mode=0o700,exist_ok=True)
    target = folder/(path.name+".before-"+version)
    if target.exists():
        with closing(sqlite3.connect(target.as_uri()+"?mode=ro",uri=True)) as check:
            if check.execute("PRAGMA quick_check").fetchone()[0]!="ok" or not check.execute("SELECT 1 FROM migrations LIMIT 1").fetchone():
                raise RuntimeError("升级备份不可用")
        return
    with tempfile.NamedTemporaryFile(dir=folder,delete_on_close=False) as temp:
        temp.close()
        with closing(sqlite3.connect(temp.name)) as copy:
            connection.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                raise RuntimeError("升级备份未通过校验")
        os.link(temp.name,target)


def migrate(connection):
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY)"
    )
    if not connection.execute("SELECT 1 FROM migrations WHERE name='036_recovery.sql'").fetchone():
        snapshot_before_upgrade(connection)
    if not connection.execute("SELECT 1 FROM migrations WHERE name='038_work_detail_history.sql'").fetchone():
        snapshot_before_upgrade(connection, "038")
    for migration in sorted(Path(__file__).with_name("migrations").glob("*.sql")):
        if connection.execute(
            "SELECT 1 FROM migrations WHERE name=?", (migration.name,)
        ).fetchone():
            continue
        if migration.name == "026_saved_links.sql" and connection.execute(
            "SELECT 1 FROM jobs WHERE kind='submit' AND state='waiting' AND error_code='COMPONENT_CAPTURE'"
        ).fetchone():
            folder = DATA / "backups"
            folder.mkdir(mode=0o700, exist_ok=True)
            backup = folder / "links-before-026.sqlite3"
            if not backup.exists():
                temp = folder / (uid() + ".tmp")
                with closing(sqlite3.connect(temp)) as target:
                    connection.backup(target)
                temp.rename(backup)
        connection.executescript(
            "BEGIN IMMEDIATE;\n" + migration.read_text()
            + f"\nINSERT INTO migrations VALUES ('{migration.name}');\nCOMMIT;"
        )


def rows(sql, parameters=()):
    with connect() as connection:
        return [dict(row) for row in connection.execute(sql, parameters)]


def one(sql, parameters=()):
    with connect() as connection:
        row = connection.execute(sql, parameters).fetchone()
    return dict(row) if row else None


def setting(key, default=None):
    if key in DEVICE_KEYS:
        with device() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    else:
        row = one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(row["value"]) if row else default


def set_value(connection, key, value):
    if key == "x-profile" or key.startswith("metrics:"):
        from .cli_followers import observe
        try:
            observe(connection, key, value)
        except (sqlite3.Error, TypeError, ValueError, AttributeError, OverflowError):
            # Optional local history must not prevent a metrics cache update.
            pass
    connection.execute(
        "INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, pack(value)),
    )
