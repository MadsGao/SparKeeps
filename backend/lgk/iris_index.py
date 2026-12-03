"""Passages with stable, content-checked references, shared by retrieval and navigation."""
import hashlib
import json

from . import db


def work_passages(conn, identity):
    from .work_ai import current_source, version_of
    row = conn.execute("SELECT * FROM contents WHERE id=?", (identity,)).fetchone()
    if row is None:
        return
    yield "title", "", 0, None, row["title"]
    yield "author", "", 0, None, row["author"]
    yield "description", "", 0, None, row["description"] or (row["body"] if row["kind"] == "video" else "")
    if row["kind"] != "video":
        for index, paragraph in enumerate(p.strip() for p in row["body"].split("\n") if p.strip()):
            yield "article", "", index, None, paragraph
    for table, source in (("transcripts", "transcript"), ("polished", "polished")):
        condition = " AND kind='full'" if table == "transcripts" else ""
        saved = conn.execute(f"SELECT segments FROM {table} WHERE content_id=?{condition}", (identity,)).fetchone()
        for index, segment in enumerate(json.loads(saved[0]) if saved else []):
            yield source, "", index, segment.get("start"), segment["text"]
    brief = conn.execute("SELECT body FROM briefs WHERE content_id=?", (identity,)).fetchone()
    if brief:
        yield "brief", "", 0, None, brief[0]
    for analysis in conn.execute("SELECT id,body FROM analyses WHERE content_id=?", (identity,)):
        try:
            body = json.loads(analysis["body"])
        except ValueError:
            body = None
        if isinstance(body, dict):
            parts = [body.get("summary"), *(v for point in body.get("points", []) if isinstance(point, dict)
                                            for v in (point.get("text"), point.get("explanation")))]
            readable = "\n".join(v for v in parts if isinstance(v, str) and v)
        else:
            readable = ""
        yield "analysis", analysis["id"], 0, None, readable or analysis["body"]
    documents = conn.execute("SELECT * FROM work_ai_documents WHERE content_id=?", (identity,)).fetchall()
    if documents:
        version = version_of(*current_source(identity, conn))
        for doc in documents:
            if doc["version"] == version:
                for index, part in enumerate(json.loads(doc["body"])):
                    yield doc["kind"], "", index, part.get("start"), part["text"]


def rebuild(conn, owner):
    conn.execute("DELETE FROM iris_passages WHERE owner=?", (owner,))
    identity = owner[2:]
    idea_id = None
    if owner.startswith("n:"):
        note = conn.execute("SELECT * FROM ideas WHERE id=? AND deleted IS NULL", (identity,)).fetchone()
        if note is None:
            return
        idea_id, content_id = identity, note["content_id"]
        source = "adopted" if note["analysis_id"] or note["work_turn_id"] else "note"
        parts = [(source, identity, 0, None, note["text"]), ("highlight", identity, 0, None, note["quote"])]
    else:
        content_id = identity
        parts = work_passages(conn, identity)
    for source, record, index, start, text in parts:
        if not text or not text.strip():
            continue
        ref = hashlib.sha256(db.pack([owner, content_id, source, record, index, start, text]).encode()).hexdigest()
        conn.execute("""INSERT INTO iris_passages(ref,owner,content_id,idea_id,source,record,position,start,text)
                        VALUES(?,?,?,?,?,?,?,?,?)""", (ref, owner, content_id, idea_id, source, record, index, start, text))


def refresh():
    # Each batch commits its index changes and queue acknowledgements together.
    while db.one("SELECT 1 FROM iris_dirty LIMIT 1"):
        with db.connect(write=True) as conn:
            for row in conn.execute("SELECT owner FROM iris_dirty LIMIT 64").fetchall():
                rebuild(conn, row[0])
                conn.execute("DELETE FROM iris_dirty WHERE owner=?", (row[0],))


def rows(sql, args):
    # Read the queue and the results in the same snapshot, including concurrent note edits.
    while True:
        with db.connect() as conn:
            conn.execute("BEGIN")
            if not conn.execute("SELECT 1 FROM iris_dirty LIMIT 1").fetchone():
                return [dict(row) for row in conn.execute(sql, args)]
        refresh()
