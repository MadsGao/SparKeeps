"""Exercise a native rich detail upload and recovery in a fresh profile."""
import json
import sqlite3
import unittest

from cloud.desktop_sync import Desktop, detail
from lgk import web_delivery, work_ai
from test_native import Cloud
import test_sync


class WorkDetail(unittest.TestCase):
    open = test_sync.Tests.open
    setUp = test_sync.Tests.setUp
    client = test_sync.Tests.client

    def test_offline_reconnect_and_empty_second_profile(self):
        cloud = Cloud()
        cloud.account, cloud.lib = self.api.account, self.api.lib
        cloud.summary = {**cloud.summary, "workDetailSupported": True}
        a, b = self.db, self.open("detail-b")
        segments = [{"text": "第一句原稿", "start": 0.4, "end": 2.1},
                    {"text": "第二句原稿", "start": 2.1, "end": 3.6}]
        edited = [{"heading": "用户编辑", "text": "已整理", "index": 0, "end_index": 1, "start": 0.4}]
        points = [{"text": f"观点 {n}", "quote": "第一句原稿", "source": "transcript",
                   "index": 0, "start": 0.4, "explanation": ""} for n in range(1, 6)]
        version = work_ai.version_of("transcript", segments)
        overview = {"version": version, "summary": "现有 AI 摘要", "topics": ["原有问题"], "points": points}
        with a:
            test_sync.Tests.seed(self, a)
            a.execute("UPDATE contents SET kind='video',video_width=1920,video_height=1080 WHERE id='p'")
            a.execute("INSERT INTO transcripts VALUES('p','full','fixture',NULL,?,1)", (json.dumps(segments),))
            a.execute("INSERT INTO analyses(id,content_id,author,kind,body,created) VALUES('analysis','p','fixture','full',?,1)", (json.dumps(overview),))
            a.execute("INSERT INTO work_ai_documents(content_id,version,kind,body,model) VALUES('p',?,'edited',?,'fixture')",
                      (version, json.dumps(edited)))
        sender, receiver = [Desktop(connection, cloud.account, cloud.lib) for connection in (a, b)]
        cloud.drop = True
        with self.assertRaises(TimeoutError):
            sender.sync(cloud)
        sender.sync(cloud)
        receiver.sync(cloud)
        cid = b.execute("SELECT id FROM contents").fetchone()[0]
        body = detail.read(b, cid)
        self.assertNotIn("tags", body)
        self.assertEqual(body["videoSize"], [1920, 1080])
        self.assertEqual(body["detail"]["segments"], segments)
        result = dict(transcript={"segments": segments}, kind="video", analyses=[],
                      work_ai=dict(version=version, documents={}))
        web_delivery.restored_documents(result, body)
        self.assertEqual(json.loads(result["analyses"][0]["body"]), overview)
        self.assertEqual(result["work_ai"]["documents"]["edited"], edited)
        self.assertEqual(b.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        with a:
            a.execute("UPDATE work_ai_documents SET body=?", (json.dumps([{**edited[0], "text": "离线改稿"}]),))
        sender.sync(cloud)
        receiver.sync(cloud)
        self.assertEqual(detail.read(b, cid)["detail"]["edited"][0]["text"], "离线改稿")
        count = len(cloud.events["light"])
        sender.sync(cloud)
        receiver.sync(cloud)
        self.assertEqual(len(cloud.events["light"]), count)

    def test_history_requires_consent_and_backfills_when_service_upgrades(self):
        from types import SimpleNamespace
        from cloud.desktop_sync import history

        cloud = Cloud()
        cloud.account, cloud.lib = self.api.account, self.api.lib
        cloud.summary = {**cloud.summary, "itemStateSupported": True}
        root = self.path.parent
        source = self.open("-source")
        Desktop(source, cloud.account, cloud.lib)
        with source:
            test_sync.Tests.seed(self, source)
            source.execute("UPDATE contents SET kind='video',video_width=1280,video_height=720 WHERE id='p'")
            source.execute("INSERT INTO transcripts VALUES('p','full','fixture',NULL,?,1)",
                           (json.dumps([dict(text="原历史文稿",start=1,end=2)]),))
            overview = dict(version=work_ai.version_of("transcript", [dict(text="原历史文稿",start=1,end=2)]),
                            summary="独立摘要", topics=["分析问题？"], points=[])
            source.execute("INSERT INTO analyses(id,content_id,author,kind,body,created) VALUES('analysis','p','fixture','full',?,1)", (json.dumps(overview),))
        source.close()
        self.path.with_name(self.path.name+"-source").rename(root/"library.sqlite3")
        profile = SimpleNamespace(account=cloud.account, library=cloud.lib, api=cloud,
                                  path=self.path, open=lambda: sqlite3.connect(self.path))
        sender = Desktop(self.db, cloud.account, cloud.lib)
        sender.sync(cloud)
        self.assertFalse(history.run(profile, sender, root, {}))
        self.assertFalse(cloud.events["light"])
        history.grant(profile,root)
        history.run(profile,sender,root,{})
        old = [event["body"] for event in cloud.events["light"] if event["kind"]=="meta"]
        self.assertTrue(any(body.get("transcript") == "原历史文稿" for body in old))
        self.assertTrue(all("detail" not in body for body in old))
        self.assertTrue(all("tags" not in body for body in old))
        cloud.summary["workDetailSupported"] = True
        history.run(profile,sender,root,{})
        new = [event["body"] for event in cloud.events["light"] if event["kind"]=="meta"]
        self.assertTrue(any(body.get("videoSize") == [1280,720] for body in new))
        self.assertTrue(any(body.get("detail",{}).get("segments") == [
            dict(text="原历史文稿",start=1,end=2)] for body in new))

        self.assertTrue(all("tags" not in body for body in new))
        self.assertTrue(any(body.get("detail",{}).get("overview",{}).get("topics")==["分析问题？"] for body in new))

    def test_legacy_metadata_survives_history_delta(self):
        from cloud.desktop_sync import history
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE history_seen(k TEXT PRIMARY KEY,body TEXT)")
        current = {"tags":["历史标签","旧问题？"],"summary":"摘要"}
        db.execute("INSERT INTO history_seen VALUES(?,?)",("meta:p",json.dumps(current)))
        merged = history.delta(db,"meta:p",{"summary":"更新"},current,{"review":0})
        self.assertEqual(merged, {**current,"summary":"更新"})
