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
def connect(*, write=False):
    from . import cloud_host
    profile = cloud_host.current.get()
    with cloud_host.lock if profile and write else nullcontext():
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
            if changed:
                cloud_host.dirty.set()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


def initialize():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect() as connection:
        migrate(connection)

    from . import iris_index
    iris_index.refresh()


def migrate(connection):
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY)"
    )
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
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(row["value"]) if row else default


def set_value(connection, key, value):
    connection.execute(
        "INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, pack(value)),
    )
