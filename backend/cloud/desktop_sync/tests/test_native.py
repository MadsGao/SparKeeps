"""In-process transport, temporary profiles, real SQLite migrations and router handlers."""

import base64
from contextlib import closing, nullcontext
from hashlib import sha256
import json
import sqlite3
from threading import RLock
from types import SimpleNamespace
import unittest

from fastapi import APIRouter, HTTPException
from PIL import Image
import test_sync
from cloud.desktop_sync import Desktop, install
from cloud.desktop_sync.codec import validate_asset


class Cloud(test_sync.Server):
    summary = dict(lightSyncSupported=True, assetsSupported=True, sourceOnlySupported=True)

    def __init__(self):
        super().__init__()
        self.events = {"light": [], "assets": []}
        self.blobs = {}

    def me(self):
        return {**super().me(), **self.summary}

    def request(self, method, path, params=None, json=None):
        events = self.events[path]
        if method == "GET":
            i = int(params["after"])
            return dict(
                epoch=self.epoch,
                changes=events[i : i + 1],
                next=str(min(i + 1, len(events))),
                hasMore=i + 1 < len(events),
            )
        body = json["body"]
        if path == "assets":
            data = base64.b64decode(body["data"])
            body = validate_asset(data, json["kind"])
            self.blobs[body["digest"]] = data
        rev = str(int(json["base"]) + 1)
        events.append(
            dict(id=json["id"], lib=self.lib, kind=json["kind"], body=body, rev=rev, seq=str(len(events) + 1))
        )
        return dict(revision=rev)


class Native(unittest.TestCase):
    open = test_sync.Tests.open
    setUp = test_sync.Tests.setUp
    client = test_sync.Tests.client

    def test_roundtrip(self):
        api = Cloud()
        root = self.path.parent
        self.db.close()
        self.path.rename(root / "library.sqlite3")
        with closing(sqlite3.connect(root / "library.sqlite3")) as db, db:
            test_sync.Tests.seed(self, db)
            db.execute("UPDATE contents SET author_avatar='https://example.org/photo?token=SECRET'")
            db.execute("INSERT INTO idea_comments VALUES('reply','c','原评论',4)")
            db.execute(
                "INSERT INTO transcripts VALUES('p','full','demo',NULL,?,1)",
                (json.dumps([dict(text="原稿", start=1, end=2, path="/private/file.mp4")]),),
            )
            db.execute("INSERT INTO polished VALUES('p',?,0,'demo',2)", (json.dumps([dict(text="整理稿")]),))
        avatar = sha256(b"https://example.org/photo?token=SECRET").hexdigest()
        for folder, key in (("avatars", avatar), ("covers", "p")):
            (root / folder).mkdir()
            Image.new("RGB", (500, 400), "blue").save(root / folder / (key + ".png"))
        a, b = self.open("a"), self.open("b")

        def engine(db):
            return Desktop(db, api.account, api.lib)

        engine(a).sync(api)
        profile = SimpleNamespace(
            account=api.account,
            library=api.lib,
            api=api,
            offline=False,
            open=lambda: sqlite3.connect(str(self.path) + "a"),
        )
        host = SimpleNamespace(
            router=APIRouter(),
            lock=RLock(),
            reserve_sync=nullcontext,
            active=profile,
            Desktop=Desktop,
            require_profile=lambda: profile,
            session=lambda: {},
            sync=lambda: dict(pending=engine(a).sync(api)),
        )
        host.router.post("/sync")(host.sync)
        host.router.get("/session")(host.session)
        install(host, root)
        routes = {r.path: r.endpoint for r in host.router.routes}
        for name in ("import", "light", "assets"):
            preview = routes["/" + name + "/preview"]()
            action = routes["/" + name + ("" if name == "import" else "/backfill")]
            with self.assertRaises(HTTPException):
                action(dict(accountId=api.account, snapshot=preview["snapshot"]))
            result = action(dict(accountId=api.account, snapshot=preview["snapshot"], confirm=True))
            self.assertGreater(result["progress"]["uploaded"], 0)
        self.assertEqual(len(api.blobs), 2)
        engine(b).sync(api)
        self.assertEqual(
            b.execute("SELECT count(*) FROM asset_docs WHERE digest IS NOT NULL").fetchone()[0], 2
        )
        self.assertTrue(
            b.execute("SELECT 1 FROM ideas WHERE text='card' AND content_id IS NOT NULL").fetchone()
        )
        self.assertTrue(b.execute("SELECT 1 FROM idea_comments WHERE text='原评论'").fetchone())
        self.assertIn("原稿", b.execute("SELECT body FROM light_docs WHERE body LIKE '%原稿%'").fetchone()[0])
        first = engine(a)
        item = next(row for row in first.rows.values() if row["kind"] == "item")
        digest = a.execute("SELECT digest FROM asset_docs WHERE k=?", ("itemCover:" + item["id"],)).fetchone()[0]
        raw = api.blobs[digest]
        self.assertEqual(validate_asset(raw, "itemCover")["digest"], digest)
        engine(b).save(lambda db: db.execute("UPDATE ideas SET text='另一端' WHERE text='card'"))
        api.drop = True
        with self.assertRaises(TimeoutError):
            engine(b).sync(api)
        b.close()
        b = self.open("b")
        engine(b).sync(api)
        engine(a).sync(api)
        self.assertTrue(a.execute("SELECT 1 FROM ideas WHERE text='另一端'").fetchone())
        first = engine(a)
        item_key = first.ids[item["id"]]
        account_covers = (root / "copy.files" / "covers")
        account_covers.mkdir(parents=True)
        (account_covers / (item_key[5:] + ".webp")).write_bytes(raw)
        first.remove(item_key, first.dependents(item_key))
        first.sync(api)
        engine(b).sync(api)
        identities = first.restore_deleted(item_key)
        first.sync(api)
        second = engine(b)
        second.sync(api)
        restored = identities[item["id"]]
        metadata = b.execute("SELECT body FROM light_docs WHERE k=?", ("meta:" + restored,)).fetchone()
        self.assertEqual(json.loads(metadata[0])["polished"], "整理稿")
        cover = b.execute("SELECT digest FROM asset_docs WHERE k=?", ("itemCover:" + restored,)).fetchone()
        self.assertEqual(cover, (digest,))
        self.assertEqual(api.blobs[cover[0]], raw)
        self.assertTrue(any(row["kind"] == "link" and row["local"] is not None
                            and row["parent"] == second.ids[restored] for row in second.rows.values()))
        for secret in ("SECRET", "/private/file.mp4"):
            self.assertNotIn(secret, str((api.ops, api.events)))

    def test_history_delta_includes_both_ends_of_moved_idea(self):
        from cloud.desktop_sync.history import changed_entities
        from cloud.desktop_sync.import_local import FullSnapshot

        works = [{"id": key} for key in ("old", "new", "unrelated")]
        idea = {"id": "idea", "content_id": "old"}
        reply = {"id": "reply", "idea_id": "idea"}
        original = FullSnapshot((works, [idea], [reply]))
        db = self.db
        selected, digests, _ = changed_entities(db, original, "scope", False)
        self.assertIs(selected, original)
        db.executemany("INSERT INTO history_entity_checkpoint VALUES('scope',?,?,?)",
                       ((kind, key, digest) for (kind, key), digest in digests.items()))
        changed = FullSnapshot((works, [{**idea, "content_id": "new"}], [reply]))
        selected, _, _ = changed_entities(db, changed, "scope", False)
        self.assertEqual([row["id"] for row in selected[0]], ["old", "new"])
        self.assertEqual(selected[2], [reply])
        removed = FullSnapshot((works, [], []))
        self.assertIs(changed_entities(db, removed, "scope", False)[0], removed)
        self.assertIs(changed_entities(db, changed, "different", False)[0], changed)

    def test_native_share_and_manuscript_update(self):
        api = Cloud()
        a = Desktop(self.open("sender"), api.account, api.lib)
        b = Desktop(self.open("other"), api.account, api.lib)

        def seed(db):
            db.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,discovered,favorite,body)
                VALUES('x','demo','x','https://example.org/post?token=NO_UPLOAD','文章','作者','text',1,0,'正文')""")
            db.execute("INSERT INTO sources VALUES('s','x','share',NULL,'NO_UPLOAD',5)")
            db.execute("INSERT INTO polished VALUES('x',?,0,'test',1)", (json.dumps([dict(text="第一稿")]),))

        a.save(seed)
        for text in ("第一稿", "第二稿"):
            a.save(lambda db: db.execute("UPDATE polished SET segments=?", (json.dumps([dict(text=text)]),)))
            a.sync(api)
            b.sync(api)
            meta = b.db.execute("SELECT body FROM light_docs").fetchone()
            self.assertEqual(json.loads(meta[0])["polished"], text)
            self.assertNotIn("NO_UPLOAD", str((api.ops, api.events)))
        self.assertEqual(b.db.execute("SELECT title FROM contents WHERE cloud_member=1 AND favorite=0").fetchone()[0], "文章")
        a.remove("post:x", [])
        a.sync(api)
        a.sync(api)
        self.assertIsNone(a.rows["post:x"]["local"])

    def test_private_content_and_wrong_account(self):
        api = Cloud()
        client = Desktop(self.open("sender"), api.account, api.lib)
        for n, value in enumerate(
            (
                "/Users/demo/video.mp4",
                "本机路径=/home/demo/a",
                "C:/secret/file",
                "Authorization: Bearer value",
                "密码：value",
                '{"api_key":"private"}',
                "-----BEGIN PRIVATE KEY-----",
                "data:audio/mp3;base64,AAAA",
            )
        ):
            client.save(
                lambda db: db.execute("INSERT INTO ideas(id,text,created) VALUES(?,?,1)", (str(n), value))
            )
        with self.assertRaises(ValueError):
            client.sync(Cloud())
        client.sync(api)
        self.assertFalse(api.ops)
        self.assertFalse(api.events["light"])

    def test_paginated_resume(self):
        api = Cloud()
        api.summary = {}
        a = Desktop(self.open("sender"), api.account, api.lib)
        b = Desktop(self.open("receiver"), api.account, api.lib)
        a.save(
            lambda db: db.executemany(
                "INSERT INTO ideas(id,text,created) VALUES(?,?,?)", [(str(i), str(i), i) for i in range(120)]
            )
        )
        a.sync(api)
        b.sync(api)
        self.assertEqual(b.cursor, "120")
        self.assertEqual(len(b.rows), 120)
        b.sync(api)
        self.assertEqual(len(api.ops), 120)

    def test_host_routes_and_stale_context(self):
        from unittest.mock import patch
        from lgk import cloud_host as host, db

        api = Cloud()
        profile = host.Profile(api.account, api.lib, api, "synthetic@example.invalid")
        other = Cloud()
        replacement = host.Profile(other.account, other.lib, other, "b@example.invalid")
        routes = {r.path.removeprefix("/api/v1/cloud"): r.endpoint for r in host.router.routes}
        with (
            patch.object(db, "DATA", self.path.parent),
            patch.object(host, "active", profile),
            patch.object(host, "signed_in", profile),
        ):
            profile.initialize()
            replacement.initialize()
            token = host.current.set(profile)
            try:
                self.assertEqual(routes["/session"]()["pending"], 0)
                with db.connect(write=True) as conn:
                    conn.execute("INSERT INTO ideas(id,text,created) VALUES('id','本机观点',10)")
                host.scheduled_step(profile)
                self.assertFalse(api.calls)
                self.assertGreater(routes["/session"]()["pending"], 0)
                result = routes["/sync"]()
                self.assertEqual(result["progress"]["pending"], 0)
                routes["/light/review"](dict(order=["ideas:id"], day="2026-12-22", position=1))
                routes["/sync"]()
                self.assertEqual(routes["/light"]()["review"]["position"], 1)
                host.active = host.signed_in = replacement
                with self.assertRaises(HTTPException):
                    routes["/sync"]()
                with self.assertRaises(HTTPException):
                    with db.connect(write=True):
                        self.fail("stale context entered replacement database")
                self.assertFalse(other.ops)
                with closing(replacement.open()) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM ideas").fetchone()[0], 0)
            finally:
                host.current.reset(token)
