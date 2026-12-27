import asyncio
import json

import pytest

from lgk import api, db, jobs, work_ai


def test_preview_poll_failure_isolation_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    with db.connect(write=True) as conn:
        db.migrate(conn)
        conn.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,body,discovered)
                        VALUES ('sample','x','1','','test','demo','text',?,1)""",
                     ("Morning\n" + "an early ferry " * 400 + "\nEvening",))
    jid = api.generate_work_document("sample", api.WorkDocument(task="translation"))["job_id"]
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='running' WHERE id=?", (jid,))
    row = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
    payload = json.loads(row["payload"])
    calls = []

    async def model(_, instruction, batch):
        if calls:
            preview = api.job_detail(jid)["preview"]
            assert preview["pairs"] == [{"text": "渡"}] and preview["total"] == 3
        calls.append(batch)
        if len(calls) == 3:
            return "test", {"segments": []}
        return "test", {"segments": [{"index": x["index"], "text": "渡"} for x in batch]}

    monkeypatch.setattr(work_ai, "complete_json", model)
    with pytest.raises(jobs.JobError):
        asyncio.run(work_ai.generate(jid, payload))
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='failed' WHERE id=?", (jid,))
    assert api.job_detail(jid)["preview"]["pairs"] == [{"text": "渡"}]
    assert not work_ai.document_rows("sample", payload["version"])
    with monkeypatch.context() as m:
        m.setattr(db, "DATA", tmp_path / "other")
        assert "preview" not in jobs.with_preview(row)
    asyncio.run(work_ai.generate(jid, payload))
    assert len(work_ai.document_rows("sample", payload["version"])["translation"]) == 3


def test_edited_headings_never_shift():
    source = [{"heading":"Harbor","text":"One","index":0,"end_index":2},
              {"heading":"","text":"Two","index":3,"end_index":4}]
    rows = [{"text":s} for s in ("港湾","一","二")]
    assert not work_ai.edited_pairs(source, rows[:1])
    assert work_ai.edited_pairs(source, rows[:2]) == [{**source[0],"heading":"港湾","text":"一"}]
    assert work_ai.edited_pairs(source, rows)[1] == {**source[1],"text":"二"}
