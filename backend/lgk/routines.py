"""User-defined Iris schedules, evaluated while a local workspace is connected."""
import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import db, douyin_cli, model_cli, iris_douyin, jobs, llm, work_chat

router = APIRouter(prefix="/api/v1/iris/routines")
panels: set[asyncio.Event] = set()


def close_presence_streams():
    for panel in panels:
        panel.set()


class Routine(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=2000)
    clock: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    weekdays: list[int] = Field(min_length=1, max_length=7)
    enabled: bool = True


@router.get("")
def listing():
    rows = db.rows("""SELECT r.id,r.name,r.prompt,r.clock,r.weekdays,r.enabled,r.last_job,
                      j.state,j.error,j.created AS ran,json_extract(t.body,'$.douyin_gate') AS auth_gate,json_extract(t.body,'$.answer') AS answer
                      FROM iris_routines r LEFT JOIN jobs j ON j.id=r.last_job
                      LEFT JOIN work_ai_turns t ON t.id=j.id ORDER BY r.updated DESC,r.id""")
    for row in rows:
        row["weekdays"] = json.loads(row["weekdays"])
    return rows


def save(identity, data, create):
    name, prompt = data.name.strip(), data.prompt.strip()
    if not name or not prompt or any(day not in range(1, 8) for day in data.weekdays):
        raise HTTPException(422, "请填写名称、执行指令，并选择重复日期。")
    values = (name, prompt, data.clock, db.pack(sorted(set(data.weekdays))), data.enabled, time.time(), identity)
    with db.connect(write=True) as conn:
        if create:
            conn.execute("INSERT INTO iris_routines(name,prompt,clock,weekdays,enabled,updated,id) VALUES(?,?,?,?,?,?,?)", values)
        elif not conn.execute("""UPDATE iris_routines SET legacy_plan=CASE WHEN prompt=? THEN legacy_plan END,
                              name=?,prompt=?,clock=?,weekdays=?,enabled=?,updated=? WHERE id=?""", (prompt,*values)).rowcount:
            raise HTTPException(404, "任务已移除。")
    return {"id": identity}


def create(data: Routine):
    return save(db.uid(), data, True)


chat_auth_lock = asyncio.Lock()


def read_turn(turn_id):
    row = db.one("SELECT body FROM work_ai_turns WHERE id=?", (turn_id,))
    if not row:
        raise HTTPException(404, "找不到这条对话。")
    return json.loads(row["body"])


def save_turn(turn):
    with db.connect(write=True) as conn:
        conn.execute("UPDATE work_ai_turns SET body=? WHERE id=?", (db.pack(turn), turn["id"]))


@router.post("/command/{turn_id}/{decision}")
async def command_decision(turn_id: str, decision: Literal["confirm", "dismiss"]):
    async with chat_auth_lock:
        turn = read_turn(turn_id)
        command = turn.get("douyin_command")
        if not command or command["state"] != "pending":
            return turn
        command["state"] = "dismissed" if decision == "dismiss" else "submitted"
        turn["answer"] = "已取消这次操作。" if decision == "dismiss" else "已提交，请核对执行结果。"
        save_turn(turn)
        if decision == "confirm":
            try:
                result = await iris_douyin.execute(command, confirmed=True)
                turn["answer"] = "抖音 CLI 返回结果：" + result
                command["state"] = "done"
            except (jobs.JobError, TimeoutError, OSError) as exc:
                command["state"] = "unverified"
                turn["answer"] = exc.message if isinstance(exc, jobs.JobError) else "未取得执行结果，请在抖音核对。"
            save_turn(turn)
        return turn


@router.post("/proposals/{turn_id}/{decision}")
async def check_decision(turn_id: str, decision: Literal["confirm", "dismiss"]):
    async with chat_auth_lock:
        turn = read_turn(turn_id)
        card = turn.get("routine_proposal") or {}
        if decision == "confirm" and card.get("state") == "pending":
            sources = douyin_cli.required_sources(card["prompt"])
            if sources and (step := await douyin_cli.access(sources)):
                turn["douyin_gate"] = step
                save_turn(turn)
                return {"gate": step}
        return decide(turn_id, decision)


@router.post("/authorization/{turn_id}/{action}")
async def chat_authorize(turn_id: str, action: Literal["begin", "complete", "cancel"]):
    async with chat_auth_lock:
        turn = read_turn(turn_id)
        if not turn.get("douyin_gate"):
            return {"turn": turn}
        card = turn.get("routine_proposal")
        if action == "cancel":
            if card:
                card["state"] = "dismissed"
            turn["answer"] = "已取消这次请求。"
        else:
            sources = (turn.get("douyin_tool") or {}).get("sources") or douyin_cli.required_sources(card["prompt"] if card else turn["question"])
            if not sources:
                raise HTTPException(422, "这条请求无需抖音授权。")
            step = await douyin_cli.access(sources)
            if step == "install":
                return {"gate": "install"}
            force = turn["douyin_gate"] == "revoked"
            if step or force:
                result = await douyin_cli.auth(action, force=True) if force else await douyin_cli.auth(action)
                if result["status"] != "success":
                    return result
                if await douyin_cli.access(sources):
                    raise HTTPException(422, "仍缺少读取点赞和收藏的授权，请重新获取二维码。")
            if card:
                turn["answer"] = "抖音已连接。确认后，我会按这个时间执行。"
            elif turn.get("douyin_tool"):
                turn["answer"] = await douyin_cli.run_chat_tool(turn)
            else:
                turn["answer"] = await douyin_cli.today_result(turn["question"], sources, *turn.get("douyin_window", []))
        turn.pop("douyin_gate", None)
        save_turn(turn)
        return {"turn": turn}


def decide(turn_id: str, decision: Literal["confirm", "dismiss"]):
    with db.connect(write=True) as conn:
        row = conn.execute("SELECT body FROM work_ai_turns WHERE id=?", (turn_id,)).fetchone()
        turn = json.loads(row["body"]) if row else {}
        proposal = turn.get("routine_proposal")
        if not proposal:
            raise HTTPException(404, "找不到这张任务卡片。")
        if proposal["state"] == "pending":
            if decision == "confirm":
                conn.execute("""INSERT INTO iris_routines(id,name,prompt,clock,weekdays,enabled,updated)
                             VALUES(?,?,?,?,?,1,?)""", (turn_id, proposal["name"], proposal["prompt"],
                             proposal["clock"], db.pack(proposal["weekdays"]), time.time()))
                proposal["state"] = "confirmed"
            else:
                proposal["state"] = "dismissed"
            conn.execute("UPDATE work_ai_turns SET body=? WHERE id=?", (db.pack(turn), turn_id))
    return proposal


@router.put("/{identity}")
def edit(identity: str, data: Routine):
    return save(identity, data, False)


@router.delete("/{identity}")
def remove(identity: str):
    with db.connect(write=True) as conn:
        conn.execute("""UPDATE work_ai_turns SET body=json_set(body,'$.routine_proposal.state','deleted')
                     WHERE id=? AND json_extract(body,'$.routine_proposal.state')='confirmed'""", (identity,))
        conn.execute("DELETE FROM iris_routines WHERE id=?", (identity,))
    return {"removed": True}


def schedule(now=None):
    now = now or datetime.now(douyin_cli.ZONE)
    day = now.date().isoformat()
    with db.connect(write=True) as conn:
        rows = conn.execute("""SELECT * FROM iris_routines WHERE enabled=1 AND clock=?
                            AND coalesce(last_day,'')<>?""", (now.strftime("%H:%M"), day)).fetchall()
        for row in rows:
            if now.isoweekday() not in json.loads(row["weekdays"]):
                continue
            payload = {"routine_id": row["id"], "updated": row["updated"], "date": day,
                       "id": None, "question": row["prompt"], "chat_id": "routine-" + row["id"], "request_id": db.uid()}
            jid = jobs.enqueue(conn, "iris_routine", payload)
            conn.execute("UPDATE iris_routines SET last_day=?,last_job=? WHERE id=?", (day, jid, row["id"]))


async def tick():
    while True:
        if panels:
            try:
                await asyncio.to_thread(schedule)
            except Exception:
                logging.getLogger(__name__).exception("Iris routine scheduling failed")
        await asyncio.sleep(5)


@router.get("/presence")
async def presence():
    async def stream():
        marker = asyncio.Event()
        panels.add(marker)
        try:
            while not marker.is_set():
                yield ": panel open\n\n"
                try:
                    await asyncio.wait_for(marker.wait(), timeout=10)
                except TimeoutError:
                    pass
        finally:
            panels.discard(marker)
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control":"no-store"})


async def execute(job_id, payload):
    row = db.one("SELECT * FROM iris_routines WHERE id=?", (payload["routine_id"],))
    if not panels or not row or not row["enabled"] or row["updated"] != payload["updated"]:
        raise jobs.JobError("ROUTINE_SKIPPED", "工作台已关闭或任务已更改，本次跳过。")
    if datetime.now(douyin_cli.ZONE).date().isoformat() != payload["date"]:
        raise jobs.JobError("ROUTINE_SKIPPED", "执行日期已过，本次跳过。")
    profile = db.setting("iris_profile", {})
    payload["assistant_name"] = profile.get("name", "Iris")
    config = llm.configuration()
    choice = llm.routes(config)["iris"]
    source = choice["source"]
    payload["model"] = choice.get("model") or config.get("model")
    payload["engine"] = source if source in model_cli.NAMES else ("api" if config.get("base") and payload["model"] else None)
    with db.connect(write=True) as conn:
        conn.execute("""INSERT INTO iris_chats VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
                     title=excluded.title,updated=excluded.updated""", (payload["chat_id"], row["name"], time.time()))
    if row["legacy_plan"]:
        payload["douyin_plan"] = json.loads(row["legacy_plan"])
    return await work_chat.answer(job_id, payload)
