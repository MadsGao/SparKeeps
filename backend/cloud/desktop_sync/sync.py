"""Native desktop projection and auxiliary sync queues."""

import json
from pathlib import Path
import time
from uuid import uuid4
from .core import Desktop as BaseDesktop, Rejected as Rejected, mapping
from . import light, assets, asset_source, codec
from .progress import current

PREFIX = "SKH1:"


def mark(text):
    if not text.startswith(PREFIX):
        return None
    try:
        obj = json.loads(text[len(PREFIX) :])
        if isinstance(obj.get("quote"), str) and obj["quote"] and isinstance(obj.get("anchor"), dict):
            return obj
    except (ValueError, AttributeError):
        pass
    return None


class Desktop(BaseDesktop):
    def __init__(self, db, account, library):
        super().__init__(db, account, library)
        light.setup(self.db)
        assets.setup(self.db)

    def sync(self, api, *, recheck=None, auxiliary=True, initial_me=None):
        result = super().sync(api, recheck=recheck, initial_me=initial_me)
        if not auxiliary or not hasattr(api, "summary"):
            return result
        if self.native() and api.summary.get("workDetailSupported") is not True:
            with self.db:
                light.capture_manuscripts(self)
        result.update(light.flush(self, api))
        result.update(assets.flush(self, api))
        return result

    def restore_extensions(self, identities):
        for original, restored in identities.items():
            row = self.db.execute(
                "SELECT body FROM light_docs WHERE k=? AND pending IS NULL AND flight IS NULL AND NOT conflict",
                ("meta:" + original,),
            ).fetchone()
            if not row or not (body := json.loads(row[0] or "null")):
                continue
            highlight = body.get("highlightId")
            if highlight in identities:
                body["highlightId"] = identities[highlight]
            light.queue(self.db, "meta:" + restored, body)
        self.restore_cached_covers(identities)

    def restore_cached_covers(self, identities):
        path = next(path for _, name, path in self.db.execute("PRAGMA database_list") if name == "main")
        if not path:
            return
        root = Path(path).with_suffix(".files")
        for original, restored in identities.items():
            key = self.ids[restored]
            if not key.startswith("post:"):
                continue
            entry = self.db.execute("SELECT digest FROM asset_docs WHERE k=? AND pending IS NULL",
                                    ("itemCover:" + original,)).fetchone()
            if not entry or not entry[0]:
                continue
            raw = asset_source.cached(root, "covers", key[5:])
            if not raw:
                continue
            try:
                if codec.validate_asset(raw, "itemCover")["digest"] != entry[0]:
                    continue
            except ValueError:
                continue
            self.db.execute("INSERT OR IGNORE INTO asset_docs(k,rev,op,pending) VALUES(?,'0',?,?)",
                            ("itemCover:" + restored, str(uuid4()), raw))

    def capture(self):
        before = set(self.rows)
        super().capture()
        if self.native():
            light.capture_bookmarks(self)
            light.capture_new(self, self.rows.keys() - before)

    @property
    def progress(self):
        return current.get()

    def native(self):
        return self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='idea_comments'"
        ).fetchone()

    def snapshot(self):
        records, deleted = super().snapshot()
        if self.native():
            for name, tags in self.db.execute("SELECT id,tags FROM ideas WHERE deleted IS NULL"):
                if "card:" + name in records:
                    records["card:" + name]["tags"] = json.loads(tags)
            for name, parent, text, created in self.db.execute(
                "SELECT id,idea_id,text,created FROM idea_comments"
            ):
                key = "comment:" + name
                target = self.rows.get("comment:" + parent)
                if target and (target["local"] or {}).get("text", "").startswith("SKH1:"):
                    deleted.discard(key)
                    records[key] = dict(parent=target["parent"], text=text, recent=created)
                elif key in self.rows and (self.rows[key]["parent"] or "").startswith("post:"):
                    deleted.discard(key)
                else:
                    records[key] = dict(parent="card:" + parent, text=text, recent=created)
        # A Web-created link has an independent UUID. Never emit a second
        # link when its projected card is subsequently saved on desktop.
        for rel in self.rows.values():
            if rel["kind"] == "link" and rel["target"] in records:
                records[rel["target"]]["parent"] = None
            if rel["kind"] == "card":
                # Whole-article cards have no quote and resemble legacy item
                # comments. Their established cloud kind is authoritative.
                alias = "comment:" + rel["key"][5:]
                if alias in records and alias not in self.rows:
                    records[rel["key"]] = records.pop(alias)
                    records[rel["key"]]["parent"] = None
                    if self.native():
                        records[rel["key"]]["tags"] = json.loads(
                            self.db.execute(
                                "SELECT tags FROM ideas WHERE id=?", (rel["key"][5:],)
                            ).fetchone()[0]
                        )
                if alias in deleted and alias not in self.rows:
                    deleted.remove(alias)
                    deleted.add(rel["key"])
        for key in list(deleted):
            if key.startswith("highlight:"):
                deleted.remove(key)
                deleted.add("comment:" + key.split(":", 1)[1])
        for key in list(records):
            if not key.startswith("highlight:"):
                continue
            row = records.pop(key)
            quote = row.get("quote") or row["text"]
            if not quote:
                continue
            source = records.get(row["parent"])
            if source is None:
                parent = self.rows.get(row["parent"], {}).get("local") or {}
                if not parent.get("sourceOnly"):
                    continue
                text = parent["text"]
            else:
                text = source["body"] or "\n".join(source["paragraphs"]) or source["description"]
            match = mapping.relocate(quote, {"description": text})
            anchor = {"layer": row["anchor"].get("layer", "author")}
            if match:
                anchor["offset"] = match["offset"]
            else:
                anchor["fragments"] = row["anchor"].get("fragments", [])
            mapped = "comment:" + key.split(":", 1)[1]
            prior = self.rows.get(mapped, {}).get("source") or {}
            previous = mark(prior.get("text", ""))
            row["text"] = (
                prior["text"]
                if previous and previous["quote"] == quote
                else PREFIX
                + json.dumps(dict(quote=quote, anchor=anchor), ensure_ascii=False, separators=(",", ":"))
            )
            records[mapped] = row
        return records, deleted

    def project(self, r):
        name = r["key"].split(":", 1)[1]
        body = r["local"]
        parent = r["parent"] or ""
        if r["kind"] == "comment" and parent.startswith("card:") and self.native():
            if body is None:
                self.db.execute("DELETE FROM idea_comments WHERE id=?", (name,))
                r["source"] = None
            else:
                self.db.execute(
                    """INSERT INTO idea_comments(id,idea_id,text,created) VALUES(?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET text=excluded.text""",
                    (name, parent[5:], body["text"], time.time()),
                )
                r["source"] = dict(text=body["text"])
            return
        super().project(r)
        if r["kind"] == "comment" and body and self.native():
            linked = self.db.execute("SELECT idea_id FROM idea_comments WHERE id=?", (name,)).fetchone()
            if linked and parent.startswith("post:"):
                self.db.execute("UPDATE idea_comments SET text=? WHERE id=?", (body["text"], name))
                self.db.execute("UPDATE ideas SET deleted=1 WHERE id=?", (name,))
                return
        if r["kind"] == "comment" and body is None and self.native():
            self.db.execute("DELETE FROM idea_comments WHERE id=?", (name,))
        if r["kind"] == "link" and r["target"] and parent.startswith("post:"):
            target = r["target"][5:]
            if body is None:
                self.db.execute(
                    "UPDATE ideas SET content_id=NULL,quote=NULL,anchor=NULL WHERE id=? AND content_id=?",
                    (target, parent[5:]),
                )
            else:
                self.db.execute(
                    "UPDATE ideas SET content_id=?,quote=?,anchor=? WHERE id=?",
                    (parent[5:], body.get("quote"), json.dumps(r["anchor"]) if r["anchor"] else None, target),
                )
        if body is None:
            return
        if r["kind"] == "card" and self.native():
            tags = body.get("tags", [])
            self.db.execute("UPDATE ideas SET tags=? WHERE id=?", (json.dumps(tags), name))
            r["source"]["tags"] = tags
        if r["kind"] == "comment" and parent.startswith("post:"):
            obj = mark(body["text"])
            if obj:
                quote = obj["quote"]
                anchor = mapping.anchor(json.dumps(obj["anchor"]))
                text = (self.rows[parent]["local"] or {}).get("text", "")
                match = mapping.relocate(quote, {"description": text})
                offset = obj["anchor"].get("offset")
                if (
                    type(offset) is int
                    and offset >= 0
                    and text.encode("utf-16-le")[2 * offset :].startswith(quote.encode("utf-16-le"))
                ):
                    match = dict(source="description", offset=offset, text=quote)
                if match:
                    anchor["fragments"] = [match]
                self.db.execute(
                    "UPDATE ideas SET kind='highlight',quote=?,anchor=?,text='' WHERE id=?",
                    (quote, json.dumps(anchor), name),
                )
            else:
                self.db.execute("UPDATE ideas SET kind='idea',quote=NULL,anchor=NULL WHERE id=?", (name,))
