"""Account-bound, synthetic desktop translation. No network or provider."""
import asyncio
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException

from cloud.desktop_sync import detail, light
from lgk import api, cloud_host, db, jobs, library, work_ai


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    profile = cloud_host.Profile(str(uuid4()), str(uuid4()), None, "demo@example.invalid", offline=True)
    profile.initialize()
    monkeypatch.setattr(cloud_host, "active", profile)
    monkeypatch.setattr(cloud_host, "capture", lambda conn: None)
    token = cloud_host.current.set(profile)
    try:
        yield profile
    finally:
        cloud_host.current.reset(token)


def seed(profile, case):
    rows = [dict(text="A ferry sails.", start=0, end=2)]
    edited = [dict(text="The ferry.", heading="Morning", index=0, end_index=0, start=0)]
    rich = dict(schema=1, source=detail.source_key("transcript", rows), segments=rows, edited=edited)
    article = case in ("body", "blocks")
    with profile.open() as c:
        light.setup(c)
        c.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,body,article,discovered)
                     VALUES ('sample','x','1','','demo','demo',?,?,?,1)""",
                  ("text" if article else "video", rows[0]["text"] if case == "body" else "",
                   db.pack(dict(blocks=[dict(type="text", text=rows[0]["text"])])) if article else None))
        if not article and case != "cloud":
            c.execute("INSERT INTO transcripts VALUES ('sample','full','fixture',NULL,?,1)", (db.pack(rows),))
        if case == "edited":
            c.execute("INSERT INTO work_ai_documents VALUES ('sample',?,'edited',?,'fixture')",
                      (work_ai.version_of("transcript", rows), db.pack(edited)))
        c.execute("INSERT INTO sync_objects VALUES ('post:sample','abc',?)", (db.pack(dict(id="abc", local={})),))
        meta = dict(summary="Preview")
        if case in ("cloud", "rich"):
            meta["detail"] = rich
        c.execute("INSERT INTO light_docs(k,rev,body) VALUES ('meta:abc','1',?)", (db.pack(meta),))


def manual(task):
    ai = library.full("sample")["work_ai"]
    assert ai["restored"]
    return api.WorkDocument(task=task, version=ai["version"], binding=ai["manual_translation"].get(task))


@pytest.mark.parametrize("case,task", [
    ("body", "translation"), ("blocks", "translation"), ("video", "translation"),
    ("edited", "edited_zh"), ("rich", "edited_zh"), ("cloud", "translation"), ("cloud", "edited_zh")])
def test_manual(account, case, task, monkeypatch):
    seed(account, case)
    body = manual(task)
    if case == "cloud":
        assert not body.binding
        with pytest.raises(HTTPException) as e:
            api.generate_work_document("sample", body)
        assert e.value.status_code == 409 and "临时字幕" in e.value.detail
        assert not db.rows("SELECT id FROM jobs")
        return
    assert body.binding
    for invalid in [body.model_copy(update={"binding": None}), body.model_copy(update={"version": "old"})]:
        with pytest.raises(HTTPException):
            api.generate_work_document("sample", invalid)
    jid = api.generate_work_document("sample", body)["job_id"]
    assert api.generate_work_document("sample", body)["job_id"] == jid
    payload = json.loads(db.one("SELECT payload FROM jobs WHERE id=?", (jid,))["payload"])
    calls = []

    async def model(_, instruction, batch):
        calls.append(batch)
        return "fixture", {"segments": [{"index": x["index"], "text": "渡轮"} for x in batch]}

    monkeypatch.setattr(work_ai, "complete_json", model)
    asyncio.run(work_ai.generate(jid, payload))
    asyncio.run(work_ai.generate(jid, payload))
    assert len(calls) == 1
    assert library.full("sample")["work_ai"]["documents"][task][0]["text"] == "渡轮"
    if case == "rich":
        with account.open() as c:
            c.execute("""UPDATE light_docs SET body=json_set(body,'$.detail.edited[0].text','Another draft')""")
        assert task not in library.full("sample")["work_ai"]["documents"]
        with pytest.raises(jobs.JobError):
            asyncio.run(work_ai.generate(jid, payload))
        assert len(calls) == 1


def test_changed_draft_before_commit(account, monkeypatch):
    seed(account, "edited")
    body = manual("edited_zh")
    jid = api.generate_work_document("sample", body)["job_id"]
    payload = json.loads(db.one("SELECT payload FROM jobs WHERE id=?", (jid,))["payload"])

    async def model(_, instruction, batch):
        with account.open() as c:
            c.execute("UPDATE work_ai_documents SET body=json_set(body,'$[0].text','Revised')")
        return "fixture", {"segments": [{"index": x["index"], "text": "渡轮"} for x in batch]}

    monkeypatch.setattr(work_ai, "complete_json", model)
    with pytest.raises(jobs.JobError):
        asyncio.run(work_ai.generate(jid, payload))
    assert "edited_zh" not in library.full("sample")["work_ai"]["documents"]
    with pytest.raises(HTTPException):
        api.generate_work_document("sample", body)
