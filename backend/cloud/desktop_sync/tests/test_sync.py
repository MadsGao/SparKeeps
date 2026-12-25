import copy
from pathlib import Path
import sqlite3
import tempfile
import unittest

from cloud.desktop_sync.core import Desktop, Rejected, uid


class Server:
    def __init__(self):
        self.account, self.lib, self.epoch = uid(), uid(), uid()
        self.limit = "200"
        self.ops, self.state, self.calls = {}, {}, []
        self.drop = False

    def me(self):
        used = sum(x["kind"] in ("card", "item") and x["body"] is not None for x in self.state.values())
        return dict(
            accountId=self.account, libraryIds=[self.lib], epoch=self.epoch, used=str(used), limit=self.limit
        )

    def pull(self, epoch, after, limit):
        self.calls.append("pull")
        rows = sorted(
            (x for x in self.state.values() if int(x["seq"]) > int(after)), key=lambda x: int(x["seq"])
        )
        page = rows[: min(15, limit)]
        return dict(
            epoch=epoch,
            changes=copy.deepcopy(page),
            next=page[-1]["seq"] if page else after,
            hasMore=len(rows) > len(page),
        )

    def delete_group(self, req):
        members = req["children"] + [req]
        receipts = []
        for m in members:
            ack = self.push(
                dict(
                    epoch=req["epoch"],
                    lib=req["lib"],
                    body=None,
                    **{k: m[k] for k in ("op", "id", "kind", "base")},
                )
            )
            receipts.append(dict(ack, op=m["op"], id=m["id"]))
        return dict(receipts=receipts)

    def push(self, q):
        self.calls.append("push")
        if q["op"] in self.ops:
            old, result = self.ops[q["op"]]
            assert old == q
            return result
        prev = self.state.get(q["id"])
        if prev and prev["body"] is None:
            raise Rejected("deleted")
        if q["base"] != (prev["rev"] if prev else "0"):
            raise Rejected("conflict")
        if (
            q["kind"] in ("card", "item")
            and not prev
            and self.limit
            and int(self.me()["used"]) >= int(self.limit)
        ):
            raise Rejected("quota")
        if q["body"] is None and any(q["id"] in (x["parent"], x["target"]) for x in self.state.values()):
            raise Rejected("dependents")
        for k in ("parent", "target"):
            if k in q:
                assert self.state[q[k]]["body"] is not None
        result = dict(revision=str(int(q["base"]) + 1), eventSeq=str(len(self.ops) + 1))
        self.state[q["id"]] = dict(
            {k: q.get(k) for k in ("id", "kind", "lib", "body", "image", "parent", "target")},
            seq=result["eventSeq"],
            rev=result["revision"],
        )
        self.ops[q["op"]] = copy.deepcopy(q), result
        if self.drop:
            self.drop = False
            raise TimeoutError
        return result


class Tests(unittest.TestCase):
    def test_confirmed_deletion_recovery_retains_two_client_associations(self):
        self.d.save(self.seed)
        self.d.sync(self.api)
        other = self.client(self.open("recovery-other"))
        other.sync(self.api)
        root = "card:c"
        dependents = self.d.dependents(root)
        originals = {key: self.d.rows[key]["id"] for key in [root, *dependents]}
        self.d.remove(root, dependents)
        with self.assertRaises(ValueError):
            self.d.restore_deleted(root)
        self.d.sync(self.api)
        other.sync(self.api)
        self.assertIsNone(other.rows[other.ids[originals[root]]]["local"])
        identities = self.d.restore_deleted(root)
        self.assertEqual(set(identities), set(originals.values()))
        self.assertTrue(all(before != after for before, after in identities.items()))
        self.assertFalse(self.d.sync(self.api))
        self.assertFalse(other.sync(self.api))
        card = other.rows[other.ids[identities[originals[root]]]]
        self.assertEqual(card["local"]["text"], "card")
        restored = [other.rows[other.ids[identities[old]]] for key, old in originals.items() if key != root]
        self.assertTrue(restored)
        self.assertTrue(all(card["key"] in (row["parent"], row["target"]) for row in restored))
        self.assertTrue(all(self.api.state[old]["body"] is None for old in originals.values()))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "copy.sqlite"
        self.api = Server()
        self.db = self.open()
        self.d = self.client(self.db)

    def open(self, suffix=""):
        db = sqlite3.connect(str(self.path) + suffix)
        self.addCleanup(db.close)
        db.execute("PRAGMA foreign_keys=ON")
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            for f in sorted((Path(__file__).resolve().parents[3] / "lgk/migrations").glob("*.sql")):
                db.executescript(f.read_text())
            db.execute("PRAGMA user_version=1")
        return db

    def client(self, db):
        return Desktop(db, self.api.account, self.api.lib)

    def seed(self, db):
        db.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,discovered,favorite,body)
                   VALUES('p','demo','1','?token=SECRET','title','author','text',300,1,'body')""")
        db.execute("INSERT INTO ideas(id,content_id,text,quote,created) VALUES('c','p','card','quote',2)")
        db.execute("INSERT INTO ideas(id,text,created) VALUES('m','comment',1)")
        db.execute("INSERT INTO sync_card_comments VALUES('m','c')")

    def test_reconnect(self):
        self.d.save(self.seed)
        self.api.drop = True
        with self.assertRaises(TimeoutError):
            self.d.sync(self.api)
        self.assertEqual(self.api.calls, ["pull", "push"])
        self.assertEqual(self.d.cursor, "0")
        self.db.close()
        d = self.client(self.open())
        d.save(lambda db: db.execute("UPDATE contents SET title='new'"))
        d.sync(self.api)
        self.assertFalse(d.sync(self.api))
        self.assertEqual(len(self.api.state), 4)
        self.assertEqual(len(self.api.ops), 5)
        self.assertNotIn("SECRET", str(self.api.ops))
        other = self.client(self.open("other"))
        other.sync(self.api)
        self.assertEqual(other.db.execute("SELECT title FROM contents").fetchone()[0], "new")
        self.assertEqual(other.db.execute("SELECT count(*) FROM sync_card_comments").fetchone()[0], 1)
        self.assertFalse(other.sync(self.api))
        self.assertEqual(len(self.api.ops), 5)

    def test_renew(self):
        self.d.save(self.seed)
        self.d.save(
            lambda db: db.executemany(
                "INSERT INTO ideas(id,text,created) VALUES(?,?,?)",
                [(str(i), str(i), i) for i in range(3, 205)],
            )
        )
        pending = self.d.sync(self.api)
        self.assertEqual(self.api.me()["used"], "200")
        self.assertEqual(set(pending), {"card:c", "card:3", "card:4", "card:5", "link:c", "comment:m"})
        self.api.limit = None
        self.assertFalse(self.d.sync(self.api))
        self.assertEqual(self.api.me()["used"], "204")
        self.api.limit = "200"
        self.d.save(lambda db: db.execute("UPDATE ideas SET text='edit' WHERE id='c'"))
        self.assertFalse(self.d.sync(self.api))
        self.assertEqual(self.api.state[self.d.rows["card:c"]["id"]]["body"]["text"], "edit")

    def test_isolate_rollback(self):
        with self.assertRaises(ValueError):
            Desktop(self.db, uid(), self.api.lib)
        self.d.save(self.seed)
        with self.assertRaises(ValueError):
            self.d.sync(Server())
        with self.assertRaises(ValueError):
            self.d.remove("card:c", [])
        self.db.execute(
            "CREATE TRIGGER fail BEFORE UPDATE ON sync_objects BEGIN SELECT raise(abort,'stop'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.d.save(lambda db: db.execute("UPDATE ideas SET text='lost'"))
        self.assertEqual(self.db.execute("SELECT text FROM ideas WHERE id='c'").fetchone()[0], "card")
        self.assertEqual(self.d.rows["card:c"]["local"]["text"], "card")

    def test_conflict(self):
        self.d.save(self.seed)
        self.d.sync(self.api)
        b = self.client(self.open("b"))
        b.sync(self.api)
        self.d.save(lambda db: db.execute("UPDATE contents SET title='A'"))
        b.save(lambda db: db.execute("UPDATE contents SET body='B'"))
        b.sync(self.api)
        self.d.sync(self.api)
        self.assertEqual(self.d.rows["post:p"]["base"], dict(title="A", text="B",favorite=True,ignored=False,readAt=None,origins=[]))
        b.save(lambda db: db.execute("UPDATE contents SET title='C'"))
        self.assertIn("conflict", b.sync(self.api).values())
        self.d.remove("card:c", ["comment:m", "link:c"])
        self.assertFalse(self.d.sync(self.api))
        b.save(lambda db: db.execute("UPDATE ideas SET text='draft' WHERE text='card'"))
        self.assertIn("deleted", b.sync(self.api).values())
        self.assertEqual(self.api.me()["used"], "1")
        self.assertEqual(b.db.execute("SELECT text FROM ideas WHERE deleted IS NULL").fetchone()[0], "draft")

    def test_reset_and_private(self):
        self.d.save(self.seed)
        self.d.sync(self.api)
        self.d.save(lambda db: db.execute("UPDATE ideas SET text='token=private' WHERE id='c'"))
        self.api.epoch = uid()
        self.assertEqual(self.d.sync(self.api), {"card:c": "private"})
        self.assertNotIn("private", str(self.api.ops))
        self.d.save(lambda db: db.execute("UPDATE ideas SET text='safe' WHERE id='c'"))
        self.assertFalse(self.d.sync(self.api))
        self.assertEqual(len(self.api.ops), 5)

    def test_page_rollback(self):
        self.d.save(self.seed)
        self.d.sync(self.api)
        b = self.client(self.open("b"))
        b.db.execute("""CREATE TRIGGER stop BEFORE UPDATE OF cursor ON sync_owner
                     WHEN NEW.cursor != '0' BEGIN SELECT raise(abort,'stop'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            b.sync(self.api)
        self.assertEqual(b.db.execute("SELECT cursor FROM sync_owner").fetchone()[0], "0")
        self.assertEqual(b.db.execute("SELECT count(*) FROM sync_objects").fetchone()[0], 0)
        b.db.execute("DROP TRIGGER stop")
        self.assertFalse(b.sync(self.api))
        self.assertEqual(len(b.rows), 4)

    def test_explicit_choice(self):
        self.d.save(self.seed)
        self.d.sync(self.api)
        b = self.client(self.open("b"))
        b.sync(self.api)
        for client, value in [(self.d, "first"), (b, "second")]:
            client.save(lambda db: db.execute("UPDATE contents SET title=?", (value,)))
            client.sync(self.api)
        key = next(k for k in b.rows if k.startswith("post:"))
        self.assertEqual(b.rows[key]["error"], "conflict")
        b.resolve(key, "local")
        self.assertFalse(b.sync(self.api))
        self.assertEqual(self.api.state[b.rows[key]["id"]]["body"]["title"], "second")

    def test_unfavorite_and_soft_delete(self):
        self.d.save(self.seed)
        self.d.sync(self.api)
        self.d.save(lambda db: db.execute("UPDATE contents SET favorite=0"))
        self.d.save(lambda db: db.execute("UPDATE ideas SET deleted=10 WHERE id='m'"))
        self.assertFalse(self.d.sync(self.api))
        self.assertEqual(self.api.me()["used"], "2")
        self.assertIsNone(self.api.state[self.d.rows["comment:m"]["id"]]["body"])
        self.d.remove("post:p", ["link:c"])
        self.assertFalse(self.d.sync(self.api))
        self.assertEqual(self.api.me()["used"], "1")
        self.assertEqual(
            self.db.execute("SELECT text FROM ideas WHERE deleted IS NULL").fetchone()[0], "card"
        )

    def test_delete_conflict_survives_restart_and_keeps_family(self):
        self.d.save(self.seed)
        self.d.sync(self.api)
        web = self.client(self.open("web"))
        web.sync(self.api)
        web.save(lambda c: c.execute("UPDATE ideas SET text='latest' WHERE text='card'"))
        web.sync(self.api)
        count = len(self.api.ops)
        self.d.remove("card:c", self.d.dependents("card:c"))
        self.d.sync(self.api)
        self.db.close()
        d = self.client(self.open())
        d.sync(self.api)
        self.assertEqual(len(self.api.ops), count)
        (conflict,) = d.deletion_conflicts()
        self.assertEqual((conflict["body"]["text"], conflict["count"]), ("latest", 2))
        d.decide_delete("card:c", d.epoch, "2", "keep", conflict["version"])
        with self.assertRaises(ValueError):
            d.decide_delete("card:c", d.epoch, "2", "delete")
        self.assertFalse(d.sync(self.api))
        self.assertEqual(d.dependents("card:c"), ["comment:m", "link:c"])
        self.assertEqual(
            d.db.execute("SELECT text FROM ideas WHERE id='c' AND deleted IS NULL").fetchone()[0], "latest"
        )
        self.assertEqual(len(self.api.ops), count)

    def test_stale_view_reconfirmation_and_duplicate(self):
        self.d.save(lambda c: c.execute("INSERT INTO ideas(id,text,created) VALUES('c','draft',1)"))
        self.d.sync(self.api)
        entity = self.d.rows["card:c"]["id"]

        def edit(rev, text):
            self.api.push(
                dict(
                    id=entity,
                    lib=self.api.lib,
                    epoch=self.api.epoch,
                    op=uid(),
                    base=rev,
                    kind="card",
                    body={"text": text},
                )
            )

        edit("1", "second")
        self.d.sync(self.api)
        self.d.remove("card:c", [], seen="1")
        self.d.sync(self.api)
        self.assertEqual(self.d.deletion_conflicts()[0]["rev"], "2")
        edit("2", "third")
        self.d.sync(self.api)
        with self.assertRaises(ValueError):
            self.d.decide_delete("card:c", self.d.epoch, "2", "delete")
        self.d.decide_delete("card:c", self.d.epoch, "3", "delete")
        edit("3", "third")
        self.d.sync(self.api)
        self.assertEqual(self.d.deletion_conflicts()[0]["rev"], "4")
        self.d.decide_delete("card:c", self.d.epoch, "4", "delete")
        with self.assertRaises(ValueError):
            self.d.decide_delete("card:c", self.d.epoch, "4", "delete")
        self.api.drop = True
        with self.assertRaises(TimeoutError):
            self.d.sync(self.api)
        restarted = self.client(self.open())
        self.assertFalse(restarted.sync(self.api))
        self.assertEqual(self.api.state[entity]["rev"], "5")
        self.assertIsNone(self.api.state[entity]["body"])

    def test_race_after_pull(self):
        self.d.save(lambda c: c.execute("INSERT INTO ideas(id,text,created) VALUES('c','draft',1)"))
        self.d.sync(self.api)
        self.d.remove("card:c", [])
        push = self.api.push

        def race(q):
            self.api.push = push
            push({**q, "op": uid(), "body": {"text": "written during push"}})
            return push(q)

        self.api.push = race
        self.d.sync(self.api)
        self.assertEqual(self.d.deletion_conflicts()[0]["body"]["text"], "written during push")
