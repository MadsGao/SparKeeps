import asyncio
import json

import pytest

from lgk import api, db, jobs, work_ai


def test_article_translation(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    with db.connect() as conn:
        db.migrate(conn)
    article = {"blocks": [{"type": "header-two", "text": "Morning\nFerry"},
                          {"type": "image"}, {"type": "unstyled", "text": "─" * 3},
                          {"type": "video"}, {"type": "unstyled", "text": "open water " * 3000}]}
    with db.connect(write=True) as conn:
        conn.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,article,discovered)
                      VALUES ('sample','x','1','','test','demo','text',?,1)""", (db.pack(article),))
    task = api.WorkDocument(task="translation")
    submit = lambda: api.generate_work_document("sample", task)["job_id"]
    jid = submit()
    assert submit() == jid
    payload = json.loads(db.one("SELECT payload FROM jobs WHERE id=?", (jid,))["payload"])
    calls = []

    async def fake(purpose, instruction, body):
        assert purpose == "polish" and "简体中文" in instruction
        rows = json.loads(body)
        assert max(len(row["text"]) for row in rows) <= 2000
        calls.append(rows)
        return "offline", db.pack({"segments": [{"index": r["index"], "text": "渡"} for r in rows]})

    monkeypatch.setattr(work_ai.llm, "complete", fake)
    asyncio.run(work_ai.generate(jid, payload))
    result = work_ai.document_rows("sample", payload["version"])["translation"]
    assert len(calls) > 5 and len(result) == 4 and result[2]["text"] == "───"
    assert len(result[3]["text"]) == sum(map(len, calls)) - 2
    count = len(calls)
    asyncio.run(work_ai.generate(jid, payload))
    assert len(calls) == count
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET article=NULL,body='New source'")
    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(work_ai.generate(jid, payload))
    assert exc.value.code == "STALE_SOURCE"
    assert work_ai.current_source("sample") == ("article", [{"text": "New source"}])


def test_translation_alignment_and_video(monkeypatch):
    async def malformed(*args):
        return "offline", {"segments": [{"index": 4, "text": "错位"}]}
    monkeypatch.setattr(work_ai, "complete_json", malformed)
    monkeypatch.setattr(jobs, "progress", lambda *_: None)
    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(work_ai.translate_article("test", [{"text": "sample"}]))
    assert exc.value.code == "LLM_FORMAT"
    assert not work_ai.supports_document("article", "edited")
    assert not work_ai.supports_document("description", "translation")
    assert work_ai.supports_document("transcript", "translation")
    cues = [{"start": 1, "end": 2, "text": "hello"}]
    assert work_ai.source({"kind": "video"}, {"segments": cues}) == ("transcript", cues)

    async def valid(*args):
        return "offline", {"segments": [{"index": 0, "text": "你好"}]}
    monkeypatch.setattr(work_ai, "complete_json", valid)
    assert asyncio.run(work_ai.translate("test", cues))[1] == [{**cues[0], "text": "你好"}]


def test_language_and_separate_libraries(tmp_path, monkeypatch):
    content = {"kind": "text", "id": "same", "body": "An early morning ferry"}
    for name in ("local", "account", "local"):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        monkeypatch.setattr(db, "DATA", folder)
        with db.connect() as conn:
            db.migrate(conn)
        ai = work_ai.detail(content, None)
        assert ai["translatable"]
        assert not work_ai.detail({**content, "body": "这是一篇中文文章 AI"}, None)["translatable"]
        if name == "account":
            assert not ai["documents"]
        elif not ai["documents"]:
            with db.connect(write=True) as conn:
                conn.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,body,discovered)
                                VALUES ('same','x','1','','test','demo','text',?,1)""", (content["body"],))
                conn.execute("INSERT INTO work_ai_documents VALUES (?,?,?,?,?)",
                             ("same", ai["version"], "translation", db.pack([{"text": "渡轮"}]), "offline"))
    assert ai["documents"]["translation"][0]["text"] == "渡轮"
