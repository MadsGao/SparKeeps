"""Scoped source journal cursors. Advance only after the history batch succeeds."""
from contextlib import closing
import sqlite3
from .core import encode
from .recovery import identity


def read(db, path, scope, *, full=False):
    db.execute("""CREATE TABLE IF NOT EXISTS history_read_cursor(
        scope TEXT PRIMARY KEY, source TEXT NOT NULL, seq INTEGER NOT NULL)""")
    source = encode([str(path), identity(path)])
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='history_changes'").fetchone():
            return None, None
        top = conn.execute("SELECT coalesce(max(seq),0) FROM history_changes").fetchone()[0]
        old = db.execute("SELECT source,seq FROM history_read_cursor WHERE scope=?", (scope,)).fetchone()
        if full or not old or old[0] != source or old[1] > top:
            return None, (scope,source,top)
        selected = {"work":set(), "creator":set(), "idea":set(), "reply":set()}
        for kind, key in conn.execute("SELECT kind,id FROM history_changes WHERE seq>? AND seq<=?",
                                     (old[1],top)):
            selected[kind].add(key)
        # A changed creator can alter every subscribed work's feed membership.
        for key in tuple(selected["creator"]):
            selected["work"].update(row[0] for row in conn.execute(
                "SELECT id FROM contents WHERE creator_id=?", (key,)))
        return selected, (scope,source,top)


def acknowledge(db, receipt):
    if receipt:
        db.execute("INSERT OR REPLACE INTO history_read_cursor VALUES(?,?,?)", receipt)
