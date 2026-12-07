import asyncio
import json
from pathlib import Path

import pytest

from lgk import api, db, iris_cli, iris_search, jobs, library, platforms, work_ai


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    return tmp_path


def article(conn, key):
    return library.insert_content(conn, platforms.Content(
        "x", key, "https://example.org/" + key, key, "作者", "text", body="在街角留意树影。",
    ))[0]


def test_upgrade_keeps_turns_jobs_and_adopted_notes(workspace):
    migrations = sorted(Path(db.__file__).with_name("migrations").glob("*.sql"))
    with db.connect() as conn:
        conn.execute("CREATE TABLE migrations(name TEXT PRIMARY KEY)")
        for script in migrations:
            if script.name.startswith("010"):
                break
            conn.executescript(script.read_text())
            conn.execute("INSERT INTO migrations VALUES (?)", (script.name,))
        work = article(conn, "散步手记")
        job = jobs.enqueue(conn, "work_chat", {"id": work, "question": "旧问题"})
        conn.execute("UPDATE jobs SET state='done' WHERE id=?", (job,))
        turn = {"id": job, "question": "旧问题", "answer": "旧回答", "citations": [{"quote": "树影"}]}
        conn.execute("INSERT INTO work_ai_turns VALUES(?,?,?,?)", (job, work, db.pack(turn), 1))
        note = db.uid()
        conn.execute("INSERT INTO ideas(id, content_id, text, kind, created, work_turn_id) VALUES (?, ?, ?, ?, ?, ?)",
                     (note, work, "已采纳", "idea", 1, job))
        queued = jobs.enqueue(conn, "work_chat", {"id": work, "question": "尚未回答"})
    db.initialize()
    db.initialize()
    chats = api.iris_chats()
    assert len(chats) == 1
    history = api.iris_chat(chats[0]["id"])
    assert history["turns"][0]["citations"] == turn["citations"]
    assert history["pending"]["id"] == queued
    assert db.one("SELECT work_turn_id FROM ideas WHERE id=?", (note,))["work_turn_id"] == job
    assert not db.rows("PRAGMA foreign_key_check")


def test_mixed_context_history_and_independent_chats(workspace, monkeypatch):
    db.initialize()
    with db.connect(write=True) as conn:
        a = article(conn, "作品甲")
        b = article(conn, "作品乙")
        library.reindex(conn, a)
    materials = []
    async def complete(job, engine, model, prompt, update):
        material = json.loads(prompt.split("\n", 1)[1])
        materials.append(material)
        return engine, '{"answer":"回答","citations":[]}'
    monkeypatch.setattr(iris_cli, "complete", complete)
    api.update_iris_profile(api.IrisProfile(name="小青", size="l"))
    for index, source in enumerate([a, b, None]):
        message = api.IrisMessage(request_id=db.uid(), content_id=source, question=f"问题 {index}", engine="codex")
        response = api.send_iris_message("first", message)
        assert api.send_iris_message("first", message) == response
        row = jobs.claim(["work_chat"])
        asyncio.run(work_ai.answer(row["id"], json.loads(row["payload"])))
        with db.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET state='done' WHERE id=?", (row["id"],))
    turns = api.iris_chat("first")["turns"]
    assert [t["content_id"] for t in turns] == [a, b, None]
    assert [h["title"] for h in materials[-1]["history"]] == ["作品甲", "作品乙"]
    assert materials[-1]["assistant_name"] == "小青"
    assert api.idea(api.Idea(text="全库回复", work_turn_id=turns[-1]["id"]))["id"]
    assert {c["id"] for c in iris_search.find_cards("我的灵感库里有哪些作品？", None)} == {a, b}
    assert {c["id"] for c in iris_search.related_works("「树影」出现在哪里？")} == {a, b}
    assert {c["id"] for c in iris_search.related_works("「留意树影」出现在哪里？")} == {a, b}
    assert api.iris_chats()[0]["title"] == "问题 0"
    message = api.IrisMessage(request_id=db.uid(), question="独立对话", engine="claude")
    job = api.send_iris_message("second", message)["job_id"]
    assert api.iris_chat("second")["turns"] == []
    assert not asyncio.run(api.cancel_iris_message("first", job))["stopped"]
    assert asyncio.run(api.cancel_iris_message("second", job))["stopped"]


def test_bookmark_body_pair_provenance_and_live_updates(workspace):
    db.initialize()
    with db.connect(write=True) as conn:
        work = article(conn, "团队手记")
        other = article(conn, "未收藏")
        for key in (work, other):
            conn.execute("UPDATE contents SET description=?,body=? WHERE id=?",
                         ("和正文无关的介绍", "开篇\n" + "前文" * 250 + "一人公司的售后成本。", key))
        library.mark(conn, work, favorite=True)
        note = library.save_idea(conn, work, "这个结论只对没有售后的生意成立。", quote="作者原句")
        independent = library.save_idea(conn, None, "续费决定长期收益。")
    cards = iris_search.find_cards("找我收藏的文章里提到售后成本的那一段", None)
    assert [(c["id"], c["source"], c["index"]) for c in cards] == [(work, "article", 1)]
    assert "售后成本" in cards[0]["excerpt"] and cards[0]["offset"] > 0
    pair = iris_search.find_cards("找一篇我收藏过的讲一人公司的文章，我当时不同意作者", None)
    assert {(c["id"], c["source"]) for c in pair} >= {(work, "article"), (note, "note"), (note, "highlight")}
    assert len(iris_search.find_cards("找关于续费的观点卡片", None)) == 1
    ref = iris_search.read(cards[0]["ref"], cards[0]["offset"], True)
    assert any(h["excerpt"] == "开篇" for h in ref)
    api.update_idea(independent, api.IdeaUpdate(text="收费需要持续创造价值。"))
    assert iris_search.find_cards("找关于续费的观点卡片", None) == []
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET body='新版原文' WHERE id=?", (work,))
        conn.execute("UPDATE ideas SET deleted=1 WHERE id=?", (independent,))
    assert iris_search.read(cards[0]["ref"]) == []
    assert not iris_search.find_cards("找关于收费的笔记", None)
    with db.connect(write=True) as conn:
        conn.execute("UPDATE ideas SET deleted=NULL WHERE id=?", (independent,))
    assert iris_search.find_cards("找关于收费的笔记", None)[0]["id"] == independent


def test_model_search_read_related_and_cite_two_sources(workspace, monkeypatch):
    db.initialize()
    with db.connect(write=True) as conn:
        work = article(conn, "随笔")
        note = library.save_idea(conn, work, "我觉得要看交付方式。")
    rounds = []
    async def complete(job, engine, model, prompt, update):
        data = json.loads(prompt.split("\n", 1)[1])
        hits = data["results"]
        rounds.append(hits)
        if len(rounds) == 1:
            result = {"action": "search", "terms": ["树影"]}
        elif len(rounds) == 2:
            result = {"action": "read", "ref": hits[0]["ref"]}
        elif len(rounds) == 3:
            result = {"action": "related", "ref": hits[0]["ref"]}
        else:
            result = {"answer": "两处资料", "citations": [{"ref": hits[0]["ref"], "quote": "在街角留意树影。"},
                      {"ref": hits[-1]["ref"], "quote": "我觉得要看交付方式。"},
                      {"ref": hits[0]["ref"], "quote": "我觉得要看交付方式。"}]}
        return engine, db.pack(result)
    monkeypatch.setattr(iris_cli, "complete", complete)
    api.send_iris_message("multi", api.IrisMessage(request_id=db.uid(), engine="codex", question="我模糊记得一段关于光线的话"))
    job = jobs.claim(["work_chat"])
    asyncio.run(work_ai.answer(job["id"], json.loads(job["payload"])))
    turn = api.iris_chat("multi")["turns"][0]
    assert len(rounds) == 4 and {c["id"] for c in turn["cards"]} == {work, note}
    assert [(c["source"], c["content_id"]) for c in turn["citations"]] == [("article", work), ("note", work)]


def test_transcript_survives_cache_and_ai_text_is_attributed(workspace):
    db.initialize()
    with db.connect(write=True) as conn:
        work = article(conn, "访谈")
        conn.execute("UPDATE contents SET kind='video',media='cached.mp4',media_expires=0 WHERE id=?", (work,))
        conn.execute("INSERT INTO polished VALUES(?,?,?,?,?)", (work, db.pack([{"text":"整理后的推断"}]), 0, "mock", 1))
    library.store_transcript(work, "platform", None, [{"text":"采访原话", "start":32, "end":34}])
    library.schedule()
    assert library.get(work)["media"] is None
    raw = iris_search.related_works("「采访原话」")[0]
    assert (raw["source"], raw["start"]) == ("transcript", 32)
    assert iris_search.related_works("「整理后的推断」")[0]["source"] == "polished"
    job = api.send_iris_message("local", api.IrisMessage(request_id=db.uid(), question="我的灵感库里有哪些作品？"))["job_id"]
    claim = jobs.claim(["work_chat"])
    asyncio.run(work_ai.answer(job, json.loads(claim["payload"])))
    assert api.iris_chat("local")["turns"][0]["cards"][0]["id"] == work


def test_local_chat_http_to_passage_and_stale_reference(workspace):
    from fastapi.testclient import TestClient
    from lgk.app import app
    db.initialize()
    with db.connect(write=True) as conn:
        work = article(conn, "收藏一")
        conn.execute("UPDATE contents SET favorite=1,description='简介',body='开头\n正文里的边际成本' WHERE id=?", (work,))
    from contextlib import closing
    with closing(TestClient(app)) as client:
        assert client.post("/api/v1/session", json={"password":"iris-test-session"}).is_success
        response = client.post("/api/v1/iris/chats/home/messages", json={
            "question":"找我收藏的文章里提到边际成本的那一段", "request_id":db.uid()})
        assert response.status_code == 202
        job = jobs.claim(["work_chat"])
        asyncio.run(work_ai.answer(job["id"], json.loads(job["payload"])))
        turns = client.get("/api/v1/iris/chats/home").json()["turns"]
        hit = turns[0]["cards"][0]
        path = "/api/v1/iris/passages/" + hit["ref"]
        passage = client.get(path).json()
        assert (passage["content_id"], passage["index"], passage["excerpt"]) == (work, 1, "正文里的边际成本")
        with db.connect(write=True) as conn:
            conn.execute("UPDATE contents SET body='新版本' WHERE id=?", (work,))
        assert client.get(path).status_code == 404


def test_legacy_work_chat_keeps_configured_gateway(workspace, monkeypatch):
    db.initialize()
    with db.connect(write=True) as conn:
        work = article(conn, "阅读")
    async def complete(*args):
        return "gateway", {"answer":"网关回答","citations":[]}
    monkeypatch.setattr(work_ai, "complete_json", complete)
    job_id = api.ask_about_work(work, api.WorkQuestion(question="概括一下"))["job_id"]
    job = jobs.claim(["work_chat"])
    asyncio.run(work_ai.answer(job_id, json.loads(job["payload"])))
    assert work_ai.conversation(work)["turns"][0]["model"] == "gateway"


def test_cli_failure_preserves_local_results(workspace, monkeypatch):
    db.initialize()
    with db.connect(write=True) as conn:
        work = article(conn, "散步")
    async def offline(*args):
        raise jobs.JobError("CLI_AUTH", "本机工具需要登录。")
    monkeypatch.setattr(iris_cli, "complete", offline)
    api.send_iris_message("offline", api.IrisMessage(request_id=db.uid(), question="查找「树影」的文章", engine="codex"))
    job = jobs.claim(["work_chat"])
    asyncio.run(work_ai.answer(job["id"], json.loads(job["payload"])))
    turn = api.iris_chat("offline")["turns"][0]
    assert turn["cards"][0]["id"] == work and "需要登录" in turn["answer"]
