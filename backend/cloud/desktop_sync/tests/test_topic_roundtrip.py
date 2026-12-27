import json
import unittest

import test_sync
from test_native import Cloud
from cloud.desktop_sync import Desktop


class CaptionSync(unittest.TestCase):
    open = test_sync.Tests.open
    setUp = test_sync.Tests.setUp
    client = test_sync.Tests.client

    def test_repeat_sync(self):
        cloud = Cloud()
        cloud.account, cloud.lib = self.api.account, self.api.lib
        sender, receiver = [Desktop(conn, cloud.account, cloud.lib) for conn in (self.db, self.open("other"))]
        def seed(db):
            db.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,discovered,favorite,description)
                   VALUES('p','douyin','1','','原简介#旅游','作者','video',300,1,'原简介#旅游')""")
            db.execute("INSERT INTO ideas(id,content_id,text,quote,created,tags) VALUES('c','p','笔记#保留','原简介',2,'[\"手工#保留\"]')")
        sender.save(seed)
        for _ in range(2):
            sender.sync(cloud)
            receiver.sync(cloud)
            self.assertEqual(tuple(receiver.db.execute("SELECT title,body FROM contents").fetchone()), ("原简介","原简介"))
            self.assertEqual(receiver.db.execute("SELECT text FROM ideas WHERE text LIKE '笔记%'").fetchone()[0], "笔记#保留")
            self.assertIn("手工#保留", str(sender.rows))
            tags, quote = receiver.db.execute("SELECT tags,quote FROM ideas WHERE text LIKE '笔记%'").fetchone()
            self.assertEqual(json.loads(tags), ["手工#保留"])
            self.assertEqual(quote, "原简介")
            self.assertNotIn("#旅游", str(cloud.ops))

    def test_transcript_with_title_prefix_remains_manuscript(self):
        cloud = Cloud()
        cloud.account, cloud.lib = self.api.account, self.api.lib
        sender, receiver = [Desktop(conn, cloud.account, cloud.lib) for conn in (self.db, self.open("other"))]
        text = "标题 同前缀转写#保留"
        def seed(db):
            db.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,discovered,favorite,description)
                   VALUES('p','douyin','1','','标题','作者','video',300,1,'明确原简介')""")
            db.execute("INSERT INTO transcripts VALUES('p','full','fixture',NULL,?,1)",
                       (json.dumps([dict(text=text,start=1,end=2)]),))
        sender.save(seed)
        for _ in range(2):
            sender.sync(cloud)
            receiver.sync(cloud)
            body, description = receiver.db.execute("SELECT body,description FROM contents").fetchone()
            self.assertEqual(body, text)
            self.assertFalse(description)
            self.assertEqual(sender.db.execute("SELECT description FROM contents").fetchone()[0], "明确原简介")
