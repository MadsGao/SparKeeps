import asyncio
import json
from datetime import datetime

from lgk import api, db, douyin_cli, jobs, routines


def test_multiple_routines_and_results(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    now = datetime.now(douyin_cli.ZONE).replace(hour=10, minute=15)
    data = routines.Routine(name="查找素材", prompt="灵感库里有哪些作品？", clock="10:15", weekdays=[now.isoweekday()])
    first = routines.create(data)["id"]
    second = routines.create(data.model_copy(update={"name": "另一任务"}))["id"]
    paused = routines.create(data.model_copy(update={"enabled": False}))["id"]
    routines.schedule(now.replace(minute=14))
    assert jobs.claim(["iris_routine"]) is None
    routines.schedule(now)
    routines.schedule(now)
    assert db.one("SELECT count(*) n FROM jobs")["n"] == 2
    assert not next(r for r in routines.listing() if r["id"] == paused)["last_job"]
    routines.panels.add("test")
    try:
        for _ in range(2):
            job = jobs.claim(["iris_routine"])
            asyncio.run(routines.execute(job["id"], json.loads(job["payload"])))
    finally:
        routines.panels.discard("test")
    results = {r["id"]: r["answer"] for r in routines.listing()}
    assert results[first] and results[second]
    assert not api.iris_chats()
    routines.edit(first, data.model_copy(update={"enabled": False}))
    routines.remove(second)
    assert len(routines.listing()) == 2


def test_migrate_only_user_scheduled_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    with db.connect(write=True) as conn:
        conn.execute("DROP TABLE iris_routines")
        conn.execute("DELETE FROM migrations WHERE name LIKE '017_%'")
        db.set_value(conn, "douyin-routine", {"sources":["favorites"], "time":"09:30",
                                            "since":{"favorites":1234}, "account":"user", "last":""})
    db.initialize()
    row, = routines.listing()
    assert row["clock"] == "09:30"
    assert douyin_cli.import_intent(row["prompt"]) == ["favorites"]
    assert not db.setting("douyin-routine")


def test_conversation_proposal_requires_confirmation_and_survives_retry(tmp_path, monkeypatch):
    from lgk import work_ai
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    def send(text):
        msg = api.IrisMessage(request_id=db.uid(), question=text)
        jid = api.send_iris_message("demo", msg)["job_id"]
        job = jobs.claim(["work_chat"])
        asyncio.run(work_ai.answer(jid, json.loads(job["payload"])))
        with db.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET state='done' WHERE id=?", (jid,))
        return jid, api.iris_chat("demo")["turns"][-1]["routine_proposal"]
    jid, card = send("你每天晚上十点钟，然后把我今天抖音收藏的这些视频都导入进我们的灵感库。")
    assert not routines.listing() and card["clock"] == "22:00" and card["state"] == "pending"
    assert douyin_cli.import_intent(card["prompt"]) == ["favorites"]
    for _ in range(2):
        assert routines.decide(jid, "confirm")["state"] == "confirmed"
    assert len(routines.listing()) == 1
    routines.remove(jid)
    assert routines.decide(jid, "confirm")["state"] == "deleted" and not routines.listing()
    jid, card = send("每周一、三、五早上九点半整理我最近收录的作品")
    assert card["weekdays"] == [1,3,5] and card["clock"] == "09:30"
    routines.decide(jid, "dismiss")
    assert routines.decide(jid, "confirm")["state"] == "dismissed" and not routines.listing()


def test_inline_douyin_authorization(tmp_path, monkeypatch):
    from lgk import work_ai
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    state = {"required":"install", "scanned":False, "reads":0}
    async def access(sources):
        assert sources == ["favorites"]
        return state["required"]
    async def authorize(step):
        if step == "begin":
            return {"status":"pending","qr":"test-image"}
        if not state["scanned"]:
            return {"status":"pending"}
        state["required"] = None
        return {"status":"success"}
    async def read(question, sources, *window):
        state["reads"] += 1
        return "抖音收藏共 3 条。"
    monkeypatch.setattr(douyin_cli, "access", access)
    monkeypatch.setattr(douyin_cli, "auth", authorize)
    monkeypatch.setattr(douyin_cli, "today_result", read)

    async def send(question):
        cid = db.uid()
        jid = api.send_iris_message(cid, api.IrisMessage(request_id=db.uid(),question=question))["job_id"]
        job = jobs.claim(["work_chat"])
        await work_ai.answer(jid, json.loads(job["payload"]))
        return jid, api.iris_chat(cid)["turns"][0]

    async def check():
        jid, turn = await send("每天晚上十点把我今天抖音收藏的视频导入灵感库")
        assert turn["douyin_gate"] == "install" and not routines.listing()
        assert (await routines.check_decision(jid, "confirm"))["gate"] == "install"
        state["required"] = "expired"
        assert (await routines.chat_authorize(jid, "begin"))["qr"]
        assert (await routines.chat_authorize(jid, "complete"))["status"] == "pending"
        state["scanned"] = True
        turn = (await routines.chat_authorize(jid, "complete"))["turn"]
        assert "douyin_gate" not in turn and not routines.listing()
        assert (await routines.check_decision(jid, "confirm"))["state"] == "confirmed"
        _, turn = await send("看看我今天的抖音收藏")
        assert turn["answer"] == "抖音收藏共 3 条。" and "douyin_gate" not in turn
        state["required"] = "authorize"
        jid, turn = await send("看看我今天的抖音收藏")
        assert turn["douyin_gate"] and state["reads"] == 1
        for _ in range(2):
            result = await routines.chat_authorize(jid, "complete")
            assert result["turn"]["answer"] == "抖音收藏共 3 条。"
        assert state["reads"] == 2
        state["required"] = "expired"
        jid, _ = await send("看看我今天的抖音收藏")
        await routines.chat_authorize(jid, "cancel")
        await routines.chat_authorize(jid, "complete")
        assert state["reads"] == 2
    asyncio.run(check())


def test_model_tool_resumes_and_imports_only_listed_records(tmp_path, monkeypatch):
    from lgk import iris_cli, platforms, work_ai

    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    actions = iter([
        {"action":"douyin_list_today", "sources":["likes"]},
        {"action":"douyin_import_listed", "indices":[1]},
    ])

    async def complete(*args):
        return "test", json.dumps(next(actions))

    gates = iter(["authorize", None, None])

    async def access(sources):
        assert sources == ["likes"]
        return next(gates)

    async def collect(source, start, end):
        assert source == "likes" and start <= end
        return {key: platforms.Content("douyin", key, f"https://www.douyin.com/video/{key}",
                                       key, "作者", "video") for key in ("11", "22")}

    monkeypatch.setattr(iris_cli, "complete", complete)
    monkeypatch.setattr(douyin_cli, "access", access)
    monkeypatch.setattr(douyin_cli, "collect", collect)

    async def send(question):
        jid = api.send_iris_message("chat", api.IrisMessage(request_id=db.uid(), question=question, engine="codex"))["job_id"]
        job = jobs.claim(["work_chat"])
        await work_ai.answer(jid, json.loads(job["payload"]))
        with db.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET state='done' WHERE id=?", (jid,))
        return routines.read_turn(jid)

    async def check():
        first = await send("我今儿在抖音给谁点了红心？")
        assert first["douyin_gate"] == "authorize"
        listed = (await routines.chat_authorize(first["id"], "complete"))["turn"]
        assert [r["id"] for r in listed["douyin_records"]] == ["11", "22"]
        result = await send("把前面那第一条收进来")
        assert "新增入库 1 条" in result["answer"]
        assert [r["url"] for r in db.rows("SELECT url FROM contents")] == ["https://www.douyin.com/video/11"]

    asyncio.run(check())
