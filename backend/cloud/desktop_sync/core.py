"""Single writer, one isolated desktop database per authenticated account/library."""

from . import mapping
import json

import re
import time
from contextlib import nullcontext
from uuid import uuid4, uuid5, UUID


def uid():
    return str(uuid4())


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class Rejected(Exception):
    """Transport raises Rejected(code) only for definitive server rejections."""


def merge(base, local, remote):
    if local == remote or local == base:
        return remote
    if remote == base:
        return local
    if None in (local, remote, base):
        raise ValueError("conflict")
    missing = object()
    result = {}
    for k in base.keys() | local.keys() | remote.keys():
        b, l, r = (x.get(k, missing) for x in (base, local, remote))
        if b != l and b != r and l != r:
            raise ValueError("conflict")
        v = r if b == l else l
        if v is not missing:
            result[k] = v
    return result


def billable(kind, body):
    return body is not None and (kind == "card" or (kind == "item" and body.get("sourceOnly") is not True))


def safe(body):
    if body is None:
        return True
    raw = encode(body)
    if re.search(
        r'(?i)-----BEGIN [^-]*PRIVATE KEY|(?:passwd|session[_-]?id|auth|密码|密钥|token|password|secret|api[_-]?key|cookie|authorization)[\\"]*\s*[:=：]|'
        r"\b(?:gh[pousr]_|github_pat_|xox[baprs]-|AKIA)[\w-]{8,}|"
        r"(?i:/users/|/home/|/private/|/tmp/|/var/|/volumes/|/mnt/|/etc/|/root/|/opt/|/library/)|"
        r'(?:^|[\s"=：(])(?:[a-z]:[/\\]|\\\\\\\\|/\w)|data:[^,\s]*;base64,',
        raw,
    ):
        return False
    return len(raw.encode()) < 2**21 - 1024 and not re.search(
        r'(?i)://|www\.|(?:^|[\s"])(?:/|~[/]|[a-z]:\\)|bearer\s|sk-[\w-]{8,}|'
        r"(?:token|password|secret|api[_-]?key|cookie|authorization)\s*[:=]|data:\w+/",
        raw,
    )


def safe_change(row, body):
    # Only an unchanged, server-provided public URL may round-trip. Never
    # exempt a local URL or URLs embedded in a title, text or segment.
    if body and row["kind"] == "item" and body.get("url") and body["url"] == (row["base"] or {}).get("url"):
        from .light_source import public
        if public(body["url"]) == body["url"]:
            # A pending delivery repeats its canonical public URL verbatim
            # as text. Permit only that exact echo for state-only updates.
            state = {"favorite","origins","ignored","readAt"}
            unchanged = {k:v for k,v in body.items() if k not in state} == {
                k:v for k,v in row["base"].items() if k not in state}
            echo = unchanged and body.get("text") == body["url"]
            body = {k:v for k,v in body.items() if k != "url" and not (echo and k=="text")}
    return safe(body)


class Desktop:
    def __init__(self, db, account, library):
        if db.in_transaction or db.isolation_level is None:
            raise ValueError("requires idle transactional sqlite connection")
        self.db, self.account, self.lib = db, account, library
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS sync_owner(account,lib,epoch,cursor)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS sync_objects(key TEXT PRIMARY KEY,id TEXT UNIQUE,data TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS sync_card_comments(comment TEXT PRIMARY KEY,card TEXT NOT NULL)"
            )
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='contents'").fetchone():
                db.execute("""UPDATE contents SET cloud_member=1 WHERE cloud_member=0 AND id IN
                    (SELECT substr(key,6) FROM sync_objects WHERE key LIKE 'post:%'
                     AND json_type(data,'$.local')='object' AND json_type(data,'$.local.favorite') IS NULL AND coalesce(json_type(data,'$.remote.body'),'')!='null' AND NOT coalesce(json_extract(data,'$.local.sourceOnly'),0))""")
            owner = db.execute("SELECT account,lib FROM sync_owner").fetchone()
            if owner is None:
                db.execute("INSERT INTO sync_owner VALUES(?,?,NULL,'0')", (account, library))
            elif tuple(owner) != (account, library):
                raise ValueError("different profile")
        self.load()

    @classmethod
    def attach(cls, db, account, library):
        owner = db.execute("SELECT account,lib FROM sync_owner").fetchone()
        if not db.in_transaction or not owner or tuple(owner) != (account, library):
            raise ValueError("different profile or missing write transaction")
        client = cls.__new__(cls)
        client.db, client.account, client.lib = db, account, library
        client.load()
        return client

    @classmethod
    def read_snapshot(cls, db, account, library):
        owner = db.execute("SELECT account,lib FROM sync_owner").fetchone()
        if not db.in_transaction or not owner or tuple(owner) != (account, library):
            raise ValueError("different profile or missing read transaction")
        client = cls.__new__(cls)
        client.db, client.account, client.lib = db, account, library
        client.load()
        return client

    def load(self):
        self.rows = {k: json.loads(data) for k, data in self.db.execute("SELECT key,data FROM sync_objects")}
        self.ids = {r["id"]: k for k, r in self.rows.items()}
        self.epoch, self.cursor = self.db.execute("SELECT epoch,cursor FROM sync_owner").fetchone()

    def put(self, r):
        self.db.execute(
            """INSERT INTO sync_objects VALUES(?,?,?)
            ON CONFLICT(key) DO UPDATE SET data=excluded.data""",
            (r["key"], r["id"], encode(r)),
        )

    def new(self, key, kind, id=None, parent=None, target=None):
        r = dict(
            key=key,
            kind=kind,
            id=id or uid(),
            parent=parent,
            target=target,
            recent=0,
            rev="0",
            base=None,
            local=None,
            flight=None,
            error=None,
            remote=None,
            image=None,
            source=None,
        )
        self.rows[key] = r
        self.ids[r["id"]] = key
        return r

    def save(self, edit=lambda db: None):
        """Local SQL mutation and capture in the same transaction."""
        self.load()
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                edit(self.db)
                self.capture()
        except Exception:
            self.load()
            raise

    def snapshot(self):
        parents = dict(self.db.execute("SELECT comment,card FROM sync_card_comments"))
        return mapping.snapshot(self.db, parents)

    def capture(self):
        records, deleted = self.snapshot()
        quotes = {}
        for row in records.values():
            if row.get("quote"):
                quotes.setdefault(row.get("parent"), []).append(row["quote"])
        for key in sorted(records, key=lambda k: k.startswith("comment:")):
            row = records[key]
            kind, name = key.split(":", 1)
            # A retained share receipt is not a new save after confirmed deletion.
            if (
                kind == "post"
                and key in self.rows
                and self.rows[key]["local"] is None
            ):
                tomb=self.rows[key]
                if not (row["creator_id"] and row["shared"] and tomb["rev"]!="0" and tomb["base"] is None
                        and not any(tomb.get(k) for k in ("remote","flight","error","delete_group"))
                        and self.db.execute("SELECT 1 FROM sources WHERE content_id=? AND kind='share' AND id NOT IN (SELECT value FROM json_each(?))",
                            (name,encode(tomb.get("memberShares",[])))).fetchone()):
                    continue
                self.db.execute("DELETE FROM sync_objects WHERE key=? AND id=?",(key,tomb["id"]))
                del self.rows[key]
                tomb["key"]="post:retired-"+tomb["id"]
                self.rows[tomb["key"]]=tomb
                self.ids[tomb["id"]]=tomb["key"]
                self.put(tomb)
            if kind == "highlight":
                continue
            parent = row.get("parent")
            if kind in ("card", "comment"):
                other = ("card:" if kind == "comment" else "comment:") + name
                if other in self.rows:
                    raise ValueError("immutable idea kind")
            if kind == "comment" and parent not in self.rows:
                continue
            r = self.rows.get(key) or self.new(
                key, "item" if kind == "post" else kind, parent=parent if kind == "comment" else None
            )
            if kind == "comment" and parent != r["parent"]:
                raise ValueError("immutable comment parent")
            if kind == "post":
                if row["creator_id"] and row["shared"]:
                    shares=[s[0] for s in self.db.execute("SELECT id FROM sources WHERE content_id=? AND kind='share' ORDER BY id",(name,))]
                    if shares!=r.get("memberShares"):
                        r["memberShares"]=shares
                        self.put(r)
                lines = row["paragraphs"] or [s["text"] for s in row.get("transcripts", []) if s.get("text")]
                lines = lines or [p for page in row.get("pages", []) for p in page]
                # Do not create edits for synced legacy records or normalize manuscripts.
                if not row["paragraphs"]:
                    from lgk.capture_topics import fields
                    caption = fields(row)
                    prior = r["source"] or {}
                    if not prior or (prior.get("title") == caption["title"] and
                                     prior.get("text") == (caption["body"] or "\n".join(lines) or caption["description"])):
                        row = caption
                body = dict(title=row["title"], text=row["body"] or "\n".join(lines) or row["description"])
                prior = r["source"] or {}
                body.update(favorite=bool(row["favorite"]), readAt=row["read_at"], ignored=bool(row["ignored"]),
                            origins=(["share"] if row["shared"] else []) +
                                    (["monitor"] if row["monitored"] or row["cloud_monitor"] else []))
                if row["creator_id"]:
                    body["feedId"]=str(uuid5(UUID(self.lib),"stage5-import:"+self.account+":feed:"+name))
                # Source kinds describe provenance. Retiring this device's
                # receipt before pull does not rewrite provenance on the server.
                if "origins" in prior:
                    body["origins"] = [v for v in ("share","monitor") if v in prior["origins"] or v in body["origins"]]
                # Freeze the initial legacy projection as a baseline, never upload
                # an inferred bookmark or default reading flags as an explicit edit.
                if r["base"] and not r["base"].get("sourceOnly") and "favorite" not in prior:
                    for field in ("favorite","ignored","origins","readAt"):
                        prior.setdefault(field,body[field])
                    r["source"] = prior
                    self.put(r)
                if row["bookmark_explicit"] and "favorite" not in (r["local"] or {}):
                    prior.pop("favorite",None)
                if not (r["remote"] and r["remote"].get("body") is None):
                    self.db.execute("UPDATE contents SET cloud_member=1 WHERE id=? AND cloud_member=0",(name,))
                if (r["local"] or {}).get("sourceOnly"):
                    # A saved source has become a billable item.
                    body["sourceOnly"] = False
                if not lines and prior.get("text") == body["text"] and prior.get("segments"):
                    body["segments"] = prior["segments"]
                elif (
                    lines
                    or "\n" in body["text"]
                    or prior.get("segments")
                    or any(q in body["text"] for q in quotes.get(key, []))
                ):
                    body["segments"] = [
                        dict(id=str(uuid5(UUID(r["id"]), str(i))), text=t)
                        for i, t in enumerate(lines or body["text"].splitlines())
                    ]
            else:
                body = dict(text=row["text"])
            if kind == "card" and "tags" in row:
                body["tags"] = row["tags"]
            if r["source"] != body:
                if r["source"] and r["local"]:
                    body_delta = {k: v for k, v in body.items() if r["source"].get(k) != v}
                else:
                    body_delta = body
                r["recent"] = row["recent"]
                if r["local"] is None and r["rev"] != "0":
                    r["error"] = "deleted"
                r["local"] = {**(r["local"] or {}), **body_delta}
                r["source"] = body
                if r["error"] == "private":
                    r["error"] = None
                self.put(r)
            if kind == "card" and parent in self.rows:
                link = "link:" + name
                if link not in self.rows:
                    relation = self.new(link, "link", parent=parent, target=key)
                    relation["local"] = {}
                    relation["quote"] = row.get("quote")
                    self.put(relation)
        for key in sorted(deleted, key=lambda k: not k.startswith("comment:")):
            if key in self.rows and self.rows[key]["local"] is not None:
                self._remove(key, [])

    def dependents(self, key):
        return sorted(
            k for k, r in self.rows.items() if r["local"] is not None and key in (r["parent"], r["target"])
        )

    def remove(self, key, confirmed, seen=None):
        try:
            with self.db:
                r = self.rows[key]
                if r["local"] is None or r["error"] or r["remote"]:
                    raise ValueError("refresh before deleting")
                if seen is not None and seen != r["rev"]:
                    if not r["base"]:
                        raise ValueError("unknown version")
                    r["remote"] = dict(body=r["base"], rev=r["rev"], image=r["image"])
                    r["error"] = "conflict"
                self._remove(key, confirmed)
        except Exception:
            self.load()
            raise

    def _remove(self, key, confirmed):
        if sorted(confirmed) != self.dependents(key):
            raise ValueError("confirm dependents")
        self.db.execute("CREATE TABLE IF NOT EXISTS sync_recovery(root TEXT PRIMARY KEY, epoch TEXT, payload TEXT)")
        members = [self.rows[k] for k in [*confirmed, key]]
        if self.epoch and all(row["base"] is not None and not row["flight"] and not row["remote"]
                              and not row["error"] for row in members):
            self.db.execute("INSERT OR REPLACE INTO sync_recovery VALUES(?,?,?)", (key, self.epoch, encode(members)))
        for k in [*confirmed, key]:
            r = self.rows[k]
            r["delete_group"] = key
            r["before_delete"] = r["local"]
            r["local"] = None
            self.project(r)
            self.put(r)

    def restore_deleted(self, key, *, project=True):
        """Explicitly copy a confirmed deletion with fresh cloud identities."""
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name='sync_recovery'").fetchone():
            raise ValueError("missing recovery receipt")
        saved = self.db.execute("SELECT epoch,payload FROM sync_recovery WHERE root=?", (key,)).fetchone()
        if not saved or saved[0] != self.epoch:
            raise ValueError("recovery scope changed")
        records = json.loads(saved[1])
        keys = {row["key"] for row in records}
        for previous in records:
            row = self.rows.get(previous["key"])
            if (not row or row["id"] != previous["id"] or row["rev"] == "0"
                    or row["local"] is not None or row["base"] is not None
                    or any(row.get(field) for field in ("flight", "remote", "error", "delete_group"))
                    or previous["local"] is None or not safe(previous["local"])):
                raise ValueError("deletion is not confirmed")
            for field in ("parent", "target"):
                parent = previous[field]
                if parent and parent not in keys and not (self.rows.get(parent) or {}).get("local"):
                    raise ValueError("association changed")
            if any(other["local"] is not None and other["key"] not in keys
                   and row["key"] in (other["parent"], other["target"]) for other in self.rows.values()):
                raise ValueError("association changed")
        with (nullcontext() if self.db.in_transaction else self.db):
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            for previous in records:
                old = self.rows.pop(previous["key"])
                self.db.execute("DELETE FROM sync_objects WHERE key=?", (old["key"],))
                old["key"] = "retired:" + old["id"]
                self.rows[old["key"]] = old
                self.ids[old["id"]] = old["key"]
                self.put(old)
            for previous in records:
                restored = self.new(previous["key"], previous["kind"], parent=previous["parent"], target=previous["target"])
                restored.update(local=previous["local"], recent=previous["recent"])
                for field in ("quote", "anchor", "native_detail", "import_link"):
                    if field in previous:
                        restored[field] = previous[field]
                self.put(restored)
            if project:
                for previous in sorted(records, key=lambda row: row["kind"] != "item"):
                    self.project(self.rows[previous["key"]])
                    self.put(self.rows[previous["key"]])
            identities = {previous["id"]: self.rows[previous["key"]]["id"] for previous in records}
            self.restore_extensions(identities)
            self.db.execute("DELETE FROM sync_recovery WHERE root=?", (key,))
        return identities

    def restore_extensions(self, identities):
        """Extension-aware clients restore their own records in the same transaction."""

    def anchor_link(self, r):
        parent = self.rows[r["parent"]]
        parts = (parent["base"] or {}).get("segments", [])
        quote = r.get("quote")
        match = mapping.relocate(quote, {p["id"]: p["text"] for p in parts})
        if not match and quote and r.get("import_link") and parent["base"]:
            # Keep ambiguous excerpts as unlocated quotes, never substitute an
            # unrelated paragraph or silently downgrade to a whole-item link.
            r["local"] = dict(sourceRev=parent["rev"], segmentId="body", quote=quote, before="", after="")
        if match:
            text = next(p["text"] for p in parts if p["id"] == match["source"])
            i = text.index(quote)
            r["local"] = dict(
                sourceRev=parent["rev"],
                segmentId=match["source"],
                quote=quote,
                before=text[max(0, i - 32) : i],
                after=text[i + len(quote) : i + len(quote) + 32],
            )

    def project(self, r):
        body = r["local"]
        name = r["key"].split(":", 1)[1]
        if r["kind"] == "link":
            if body and body.get("quote"):
                parent = self.rows[r["parent"]]
                parts = (parent["local"] or {}).get("segments", [])
                match = mapping.relocate(
                    body["quote"], {f"article:{i}": p["text"] for i, p in enumerate(parts)}
                )
                r["anchor"] = {"fragments": [match] if match else [], "quote": body["quote"]}
            else:
                r["anchor"] = None
            return
        if body is None:
            if r["kind"] == "item":
                if r.get("memberShares"):
                    # Remove only the exact manual receipts captured for this
                    # membership. Do not touch independent monitor receipts.
                    for sid in r.get("memberShares",[]):
                        self.db.execute("DELETE FROM sources WHERE id=? AND content_id=? AND kind='share'",(sid,name))
                self.db.execute("DELETE FROM sources WHERE content_id=? AND id IN (?,?)",(name,"sync:"+r["id"],"web:"+r["id"]))
                self.db.execute("UPDATE contents SET cloud_member=0,cloud_monitor=0,favorite=0 WHERE id=?", (name,))
            else:
                self.db.execute("UPDATE ideas SET deleted=? WHERE id=?", (time.time(), name))
            r["source"] = None
        elif r["kind"] == "item":
            self.db.execute(
                """INSERT INTO contents(id,platform,external_id,url,title,author,kind,
                discovered,favorite,body) VALUES(?,'cloud',?,? ,?,'','text',?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,body=excluded.body,favorite=excluded.favorite""",
                (
                    name,
                    r["id"],
                    body.get("url", ""),
                    body.get("title", ""),
                    time.time(),
                    int(body.get("favorite") is True),
                    body["text"],
                ),
            )
            member = not body.get("sourceOnly")
            origins = body.get("origins", [])
            self.db.execute("""UPDATE contents SET cloud_member=?,cloud_monitor=?,
                ignored=CASE WHEN ? THEN ? ELSE ignored END,
                read_at=CASE WHEN ? THEN ? ELSE read_at END WHERE id=?""",
                (member,"monitor" in origins,"ignored" in body,body.get("ignored",False),
                 "readAt" in body,body.get("readAt"),name))
            if "share" in origins:
                self.db.execute("""INSERT OR IGNORE INTO sources SELECT ?,?,'share',NULL,NULL,discovered
                    FROM contents WHERE id=? AND NOT EXISTS (SELECT 1 FROM sources WHERE content_id=? AND kind='share')""",
                    ("sync:"+r["id"],name,name,name))
            r["source"] = dict(title=body.get("title", ""), text=body["text"],
                favorite=body.get("favorite",False),origins=origins,ignored=body.get("ignored",False),readAt=body.get("readAt"))
            if "segments" in body:
                r["source"]["segments"] = body["segments"]
        else:
            parent = r["parent"]
            post = parent[5:] if parent and parent.startswith("post:") else None
            self.db.execute(
                """INSERT INTO ideas(id,content_id,text,created) VALUES(?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET text=excluded.text,deleted=NULL""",
                (name, post, body["text"], time.time()),
            )
            if parent and parent.startswith("card:"):
                self.db.execute("INSERT OR REPLACE INTO sync_card_comments VALUES(?,?)", (name, parent[5:]))
            r["source"] = dict(text=body["text"])

    progress = None

    def pull(self, api, epoch):
        if epoch != self.epoch:
            with self.db:
                for r in self.rows.values():
                    r["remote"] = None
                    if self.epoch and (r["flight"] or r["rev"] != "0"):
                        r["error"] = "reset_required"
                    self.put(r)
                self.db.execute("UPDATE sync_owner SET epoch=?,cursor='0'", (epoch,))
            self.load()
        while True:
            page = api.pull(epoch=epoch, after=self.cursor, limit=100)
            changes = page["changes"]
            end = changes[-1]["seq"] if changes else self.cursor
            if page["epoch"] != epoch or page["next"] != end or (not changes and page["hasMore"]):
                raise ValueError("invalid page")
            received = []
            with self.db:
                for c in changes:
                    if int(c["seq"]) <= int(self.cursor):
                        raise ValueError("unordered page")
                    self.cursor = c["seq"]
                    if c["lib"] != self.lib:
                        continue
                    key = self.ids.get(c["id"])
                    r = (
                        self.rows[key]
                        if key
                        else self.new(
                            ("post" if c["kind"] == "item" else c["kind"]) + ":" + uid(), c["kind"], c["id"]
                        )
                    )
                    if r["error"] == "reset_required" or int(c["rev"]) > int(r["rev"]):
                        previous = r["remote"]
                        if self.progress and (not previous or previous["rev"] != c["rev"]):
                            group = self.rows.get(r.get("delete_group"), {})
                            uncertain = bool(r["flight"] or group.get("batch_sent"))
                            received.append((c["id"], c["rev"], uncertain))
                        r["remote"] = c
                        self.put(r)
                self.db.execute("UPDATE sync_owner SET cursor=?", (end,))
            if self.progress and received:
                self.progress.received(epoch, received)
            if not page["hasMore"]:
                break

    def reconcile(self, r):
        # A legacy write was refused. Acknowledgement requires an explicit
        # version choice, even when the server is still at the same revision.
        if r.get("legacyPending") and r["local"] is not None:
            if not r["remote"]:
                r["remote"]=dict(body=r["base"],rev=r["rev"],image=r.get("image"))
            if r["remote"]["body"] is None:
                r["error"] = "deleted"
            elif r.get("legacyAttempt") and r["remote"]["rev"] == r["rev"] and r["remote"]["body"] == r["base"]:
                r["error"] = r.get("legacyRejection") or "conflict"
            else:
                r["error"] = "conflict"
            self.put(r)
            return
        c = r["remote"]
        if not c or r["flight"]:
            return
        if (
            r["local"] is None
            and r["base"] is not None
            and c["body"] is not None
            and (int(c["rev"]) > int(r["rev"]) or r["error"] == "conflict")
        ):
            r["error"] = "conflict"
            self.put(r)
            return
        if r["error"] != "reset_required" and int(c["rev"]) <= int(r["rev"]):
            r["remote"] = None
            self.put(r)
            return
        if c["body"] is not None:
            for field in ("parent", "target"):
                if c.get(field):
                    key = self.ids.get(c[field])
                    if not key or self.rows[key]["base"] is None:
                        return
                    r[field] = key
        try:
            value = merge(r["base"], r["local"], c["body"])
        except ValueError:
            r["error"] = "deleted" if c["body"] is None else "conflict"
        else:
            if c["body"] is None and r["local"] != r["base"]:
                r["error"] = "deleted"
            else:
                if c["body"] is None:
                    r.pop("delete_group", None)
                    r.pop("before_delete", None)
                r.update(
                    base=c["body"], local=value, rev=c["rev"], remote=None, image=c.get("image"), error=None
                )
                self.project(r)
        self.put(r)

    def family(self, root):
        key = root["key"]
        return [
            x
            for x in self.rows.values()
            if x is not root and (x.get("delete_group") == key or key in (x["parent"], x["target"]))
        ]

    @staticmethod
    def head(row):
        return row["remote"] or dict(body=row["base"], rev=row["rev"], image=row.get("image"))

    def make_group(self, root):
        def member(x):
            prior = x["flight"]
            return dict(
                id=x["id"],
                kind=x["kind"],
                base=x["rev"],
                op=prior["op"] if prior and prior["body"] is None else uid(),
            )

        children = [
            member(x)
            for x in self.family(root)
            if x.get("delete_group") == root["key"] and x["base"] is not None
        ]
        return dict(
            **member(root), epoch=self.epoch, lib=self.lib, children=sorted(children, key=lambda c: c["id"])
        )

    def group_view(self, root):
        head = self.head(root)
        children = []
        for x in sorted(self.family(root), key=lambda c: c["id"]):
            remote = self.head(x)
            if remote["body"] is None and x["rev"] == "0":
                continue
            state = (
                "已删除"
                if remote["body"] is None
                else "新增"
                if x.get("delete_group") != root["key"]
                else "回执待核对"
                if x["flight"]
                else "仍保留"
            )
            if remote["body"] is None and x["flight"]:
                state = "已删除，回执丢失"
            excerpt = None
            if remote["body"] is None and x["kind"] == "comment":
                saved = self.db.execute(
                    "SELECT substr(text,1,80) FROM ideas WHERE id=? AND deleted IS NOT NULL",
                    (x["key"].split(":", 1)[1],),
                ).fetchone()
                excerpt = saved[0] if saved else None
            children.append(
                dict(
                    id=x["id"],
                    rev=remote["rev"],
                    kind=x["kind"],
                    excerpt=excerpt,
                    body=remote["body"],
                    state=state,
                )
            )
        version = encode([[c["id"], c["rev"], c["state"]] for c in children])
        return dict(
            key=root["key"],
            epoch=self.epoch,
            rev=head["rev"],
            kind=root["kind"],
            body=head["body"] or root["base"],
            children=children,
            version=version,
            count=sum(c["body"] is not None for c in children),
            unavailable=root.get("paused") == "unavailable",
        )

    def group_changed(self, root):
        req = root["batch"]
        if req["epoch"] != self.epoch or self.head(root)["rev"] != req["base"]:
            return True
        wanted = {c["id"]: c["base"] for c in req["children"]}
        for x in self.family(root):
            remote = self.head(x)
            if remote["body"] is None:
                if x["id"] in wanted:
                    if not x["flight"] or int(remote["rev"]) != int(wanted[x["id"]]) + 1:
                        return True
                    wanted.pop(x["id"])
            elif wanted.pop(x["id"], None) != remote["rev"]:
                return True
        return bool(wanted)

    def freeze(self, root, reason):
        root.update(error="conflict", paused=reason)
        self.put(root)

    def restore_group(self, root, delete):
        members = [root, *self.family(root)]
        for x in members:
            if x is not root and x.get("delete_group") != root["key"] and not delete:
                continue
            c = x["remote"]
            if c:
                x.update(base=c["body"], rev=c["rev"], image=c.get("image"), remote=None)
            if x["base"] is None and x["rev"] != "0":
                x["local"] = None
            elif c or x.get("delete_group") == root["key"]:
                x["local"] = x["base"] if c else x.get("before_delete", x["base"])
            x.update(error=None, flight=None)
            for field in ("delete_group", "before_delete", "paused", "batch", "batch_sent"):
                x.pop(field, None)
            self.project(x)
            self.put(x)
        if delete:
            self._remove(root["key"], self.dependents(root["key"]))

    def process_groups(self, api):
        roots = [
            r
            for r in self.rows.values()
            if r["kind"] in ("card", "item") and r["local"] is None and r["base"] is not None
        ]
        for root in roots:
            with self.db:
                root["delete_group"] = root["key"]
                if "batch" not in root:
                    root["batch"] = self.make_group(root)
                    self.put(root)
                replay = (
                    root.get("batch_sent")
                    and root["batch"]["epoch"] == self.epoch
                    and self.head(root)["body"] is None
                )
                if self.head(root)["body"] is None and not replay:
                    self.restore_group(root, False)
                    continue
                if not replay and (
                    root.get("paused")
                    or root["error"]
                    or self.group_changed(root)
                    or any(x["error"] for x in self.family(root) if x.get("delete_group") == root["key"])
                ):
                    self.freeze(root, root.get("paused", "changed"))
                    continue
                if not callable(getattr(api, "delete_group", None)):
                    self.freeze(root, "unavailable")
                    continue
                root["batch_sent"] = True
                self.put(root)
            req = root["batch"]
            try:
                result = api.delete_group(req)
            except Rejected as exc:
                with self.db:
                    if replay and str(exc) == "conflict":
                        self.restore_group(root, False)
                        continue
                    self.freeze(root, "changed" if str(exc) in ("conflict", "dependents") else "unavailable")
                self.pull(api, self.epoch)
                with self.db:
                    for x in self.rows.values():
                        if not x.get("delete_group"):
                            self.reconcile(x)
                continue
            expected = {(m["id"], m["op"], int(m["base"]) + 1) for m in [root["batch"], *req["children"]]}
            try:
                receipts = result["receipts"]
                actual = {(m["id"], m["op"], int(m["revision"])) for m in receipts}
                if actual != expected or len(receipts) != len(expected):
                    raise ValueError("incomplete group receipt")
            except (KeyError, TypeError, ValueError):
                with self.db:
                    self.freeze(root, "unavailable")
                continue
            with self.db:
                for identity, op, rev in actual:
                    x = self.rows[self.ids[identity]]
                    x.update(rev=str(rev), base=None, local=None, remote=None, flight=None, error=None)
                    for field in ("delete_group", "before_delete", "batch", "paused", "batch_sent"):
                        x.pop(field, None)
                    self.project(x)
                    self.put(x)

            if self.progress:
                self.progress.committed("uploaded", self.epoch, [(i, rev) for i, _, rev in actual])

    def deletion_conflicts(self):
        groups = [self.group_view(r) for r in self.rows.values() if r.get("paused")]
        return groups + [
            dict(
                key=r["key"],
                rev=r["remote"]["rev"],
                epoch=self.epoch,
                kind=r["kind"],
                body=r["remote"]["body"],
                count=sum(x.get("delete_group") == r["key"] and x is not r for x in self.rows.values()),
            )
            for r in self.rows.values()
            if not r.get("paused")
            and not self.rows.get(r.get("delete_group"), {}).get("paused")
            and r["local"] is None
            and r["error"] == "conflict"
            and r["remote"]
            and r["remote"]["body"] is not None
        ]

    def decide_delete(self, key, epoch, rev, choice, version=None):
        r = self.rows.get(key)
        if r and r.get("delete_group") != key and self.rows.get(r.get("delete_group"), {}).get("paused"):
            raise ValueError("resolve parent group")
        if r and r.get("paused"):
            view = self.group_view(r)
            if (
                choice not in ("keep", "delete")
                or epoch != self.epoch
                or rev != view["rev"]
                or (version != view["version"] and (version is not None or view["children"]))
            ):
                raise ValueError("stale group")
            with self.db:
                self.restore_group(r, choice == "delete")
            return
        if (
            not r
            or self.epoch != epoch
            or choice not in ("keep", "delete")
            or r["local"] is not None
            or r["error"] != "conflict"
            or not r["remote"]
            or r["remote"]["rev"] != rev
            or r["remote"]["body"] is None
        ):
            raise ValueError("stale decision")
        root = r.get("delete_group", key)
        with self.db:
            if choice == "keep":
                for x in self.rows.values():
                    if x is not r and x.get("delete_group") != root:
                        continue
                    if x["flight"]:
                        raise ValueError("pending receipt")
                    c = x["remote"]
                    if c:
                        x.update(base=c["body"], rev=c["rev"], image=c.get("image"), remote=None)
                    x.update(local=x["base"] if c else x.get("before_delete", x["base"]), error=None)
                    x.pop("before_delete", None)
                    x.pop("delete_group", None)
                    self.project(x)
                    self.put(x)
            else:
                c = r["remote"]
                r.update(base=c["body"], rev=rev, image=c.get("image"), remote=None, error=None)
                self.put(r)

    def resolve(self, key, choice):
        """Explicit resolution of overlapping edits. Never resurrect tombstones."""
        r = self.rows[key]
        c = r["remote"]
        if r["error"] not in ("conflict", "deleted") or not c or choice not in ("local", "remote"):
            raise ValueError("no selectable versions")
        if r["local"] is None:
            raise ValueError("deletions require a versioned decision")
        if choice == "local" and c["body"] is None:
            raise ValueError("save as a new object")
        with self.db:
            r.update(base=c["body"], rev=c["rev"], remote=None, image=c.get("image"), error=None)
            if choice == "remote":
                r["local"] = c["body"]
            elif r.get("legacyPending"):
                # The old editor cannot intentionally change modern flags.
                for field in ("favorite","origins","ignored","readAt","feedId"):
                    if field in c["body"]:r["local"][field]=c["body"][field]
                    else:r["local"].pop(field,None)
            r.pop("legacyPending",None)
            r.pop("legacyRejection",None)
            r.pop("legacyAttempt",None)
            self.project(r)
            self.put(r)

    def sync(self, api, *, recheck=None, initial_me=None):
        me = api.me() if initial_me is None else initial_me
        if me["accountId"] != self.account or self.lib not in me["libraryIds"]:
            raise ValueError("different profile")
        self.save()
        with self.db:
            for r in self.rows.values():
                if (r["kind"]=="item" and r["base"] and r["local"] and not r["flight"]
                    and r["local"]!=r["base"] and r["error"] in ("upgrade_required","invalid")):
                    r["legacyPending"]=True
                    r["legacyRejection"]=r["error"]
                    self.put(r)
        prior_epoch = self.epoch
        try:
            self.pull(api, me["epoch"])
        except Rejected as exc:
            if str(exc) != "reset_required":
                raise
            self.epoch = "reset"
            me = api.me()
            if me["accountId"] != self.account or self.lib not in me["libraryIds"]:
                raise ValueError("different profile")
            self.pull(api, me["epoch"])
        if recheck and prior_epoch == self.epoch:
            recheck(self, api, me)
        counted = ("item", "card")
        with self.db:
            for r in self.rows.values():
                if r["kind"] in counted and r["base"] is not None and r["local"] is None:
                    r["delete_group"] = r["key"]
                    self.put(r)
            grouped = {
                r["key"]
                for r in self.rows.values()
                if r["kind"] in counted and r["local"] is None and r["base"] is not None
            }
            for r in self.rows.values():
                if r["kind"] in counted or r["local"] is not None or r["base"] is None:
                    continue
                for owner in (r["parent"], r["target"]):
                    if owner in grouped and r.get("delete_group") != owner:
                        self.freeze(self.rows[owner], "changed")
                        r["delete_group"] = owner
                        self.put(r)
            for r in sorted(self.rows.values(), key=lambda r: r["kind"] not in counted):
                if r.get("delete_group") not in grouped:
                    self.reconcile(r)
            for r in self.rows.values():
                if r["kind"] == "link" and r["local"]:
                    old = r.get("anchor")
                    self.project(r)
                    if old != r["anchor"]:
                        self.put(r)
        if grouped:
            self.process_groups(api)
            me = api.me()
            if (
                me["accountId"] != self.account
                or self.lib not in me["libraryIds"]
                or me["epoch"] != self.epoch
            ):
                raise Rejected("reset_required")
        used = int(me["used"])
        limit = None if me["limit"] is None else int(me["limit"])

        def priority(r):
            group = (
                0
                if r["flight"]
                else 1 + int(r["kind"] in counted)
                if r["local"] is None
                else 3
                if r["rev"] != "0"
                else 4
                if r["kind"] in counted
                else 5
            )
            return group, -r["recent"], bool(r.get("import_source")), r["key"]

        blocked = {r.get("delete_group") for r in self.rows.values() if r["error"] and r.get("delete_group")}
        for r in sorted(self.rows.values(), key=priority):
            if r.get("delete_group") in grouped or (not r["flight"] and r.get("delete_group") in blocked):
                continue
            if r["error"] or (not r["flight"] and (r["remote"] or r["local"] == r["base"])):
                continue
            if (
                r["kind"] == "item"
                and me.get("sourceOnlySupported") is not True
                and any(
                    (v or {}).get("sourceOnly")
                    for v in (r["local"], r["base"], (r["flight"] or {}).get("body"))
                )
            ):
                continue
            if not r["flight"]:
                if r["kind"] == "link" and r["local"] == {} and r.get("quote"):
                    self.anchor_link(r)
                    self.project(r)
                if not safe_change(r, r["local"]):
                    with self.db:
                        r["error"] = "private"
                        self.put(r)
                    continue
                if (
                    billable(r["kind"], r["local"])
                    and not billable(r["kind"], r["base"])
                    and limit is not None
                    and used >= limit
                ):
                    continue
                if r.get("import_source") and r["rev"] == "0" and r["local"] is not None:
                    source = self.rows[r["import_source"]]
                    if not source["base"] or not source["local"] or source["error"]:
                        continue
                req = dict(
                    epoch=self.epoch,
                    lib=self.lib,
                    op=uid(),
                    id=r["id"],
                    kind=r["kind"],
                    base=r["rev"],
                    body=r["local"],
                )
                if r["local"] is not None:
                    refs = {f: self.rows[r[f]] for f in ("parent", "target") if r[f]}
                    if any(x["base"] is None or x["local"] is None for x in refs.values()):
                        continue
                    req.update({f: x["id"] for f, x in refs.items()})
                    if r["image"]:
                        req["image"] = r["image"]
                with self.db:
                    r["flight"] = req
                    self.put(r)
            req = r["flight"]
            if not safe_change(r, req["body"]):
                with self.db:
                    r["error"] = "private"
                    self.put(r)
                continue
            try:
                ack = api.push(req)
            except Rejected as exc:
                code = str(exc)
                with self.db:
                    r["flight"] = None
                    if r.get("legacyAttempt"):
                        r["legacyPending"] = True
                        r["legacyRejection"] = code
                        r["error"] = code
                    if code not in (
                        "quota",
                        "source_limit",
                        "conflict",
                        "invalid_parent",
                        "invalid_target",
                        "reset_required",
                    ):
                        r["error"] = code
                    self.put(r)
                if r.get("delete_group"):
                    blocked.add(r["delete_group"])
                if code == "conflict":
                    self.pull(api, self.epoch)
                    with self.db:
                        self.reconcile(r)
                if code == "reset_required":
                    raise
                if code == "quota":
                    limit = used
                continue
            with self.db:
                if r["kind"] in counted and not r["remote"]:
                    used += int(billable(r["kind"], req["body"])) - int(billable(r["kind"], r["base"]))
                if req["body"] is None:
                    r.pop("before_delete", None)
                    r.pop("delete_group", None)
                r.update(rev=ack["revision"], base=req["body"], flight=None)
                r.pop("legacyAttempt", None)
                if (r["kind"]=="item" and (req["body"] or {}).get("favorite") is True
                    and self.db.execute("SELECT 1 FROM sqlite_master WHERE name='delivery_resaves'").fetchone()):
                    # Acknowledged intent predates any subsequent cloud deletion.
                    self.db.execute("DELETE FROM delivery_resaves WHERE delivery=? AND cid=?",(r["id"],r["key"][5:]))
                self.put(r)
                self.reconcile(r)
            if self.progress:
                self.progress.committed("uploaded", self.epoch, [(req["id"], ack["revision"])])
        return {
            k: r["error"] or "pending"
            for k, r in self.rows.items()
            if r["error"] or r["flight"] or r["remote"] or r["base"] != r["local"]
        }
