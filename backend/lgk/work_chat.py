"""Legacy conversation history and chat execution, independent of document jobs."""
import json
import time

from . import db, jobs


def conversation(content_id=None, *, chat_id=None):
    chat = chat_id or ("work-" + content_id)
    entries = db.rows("""SELECT t.body,t.content_id,coalesce(json_extract(t.body,'$.title'),c.title) AS title FROM work_ai_turns t LEFT JOIN contents c
                         ON c.id=t.content_id WHERE t.chat_id=? ORDER BY t.created,t.id""", (chat,))
    latest = db.one("""SELECT * FROM jobs WHERE kind='work_chat' AND json_extract(payload,'$.chat_id')=?
                       ORDER BY created DESC LIMIT 1""", (chat,))
    pending = None
    if latest and latest["state"] != "done" and (
        latest["state"] != "running" or not db.one("SELECT 1 FROM work_ai_turns WHERE id=?", (latest["id"],))
    ):
        data = json.loads(latest["payload"])
        pending = {**jobs.public(latest), **{key: data.get(key) for key in ("question", "selection", "selection_time", "engine", "model")}}
        pending["content_id"] = data.get("id")
    return {"turns": [{**json.loads(row["body"]), "content_id": row["content_id"], "title": row["title"]}
                      for row in entries], "pending": pending}


async def answer(job_id, payload):
    from . import douyin_cli, iris_douyin, iris_schedule, iris_search, iris_turn
    from .work_ai import (citation, complete_json, context, current_source, json_prefix,
                          model_source, nonempty, string_preview, version_of)
    content_id = payload["id"]
    if db.one("SELECT 1 FROM work_ai_turns WHERE id=?", (job_id,)):
        return {"content_id": content_id}
    chat_id = payload.get("chat_id") or ("work-" + content_id)
    kind, blocks = current_source(content_id) if content_id else ("library", [])
    title = db.one("SELECT title FROM contents WHERE id=?", (content_id,))["title"] if content_id else None
    version = version_of(kind, blocks)
    rows = db.rows("""SELECT t.body,coalesce(json_extract(t.body,'$.title'),c.title) AS title FROM work_ai_turns t
                      LEFT JOIN contents c ON c.id=t.content_id WHERE chat_id=? ORDER BY t.created DESC,t.id DESC LIMIT 6""",
                   (chat_id,))
    recent = [{**json.loads(row["body"]), "title": row["title"]} for row in reversed(rows)]
    history = [{"title": turn["title"], "question": turn["question"], "answer": turn["answer"][:1800]} for turn in recent]
    question = payload["question"]
    engine = payload.get("engine")
    cards = None
    iris = bool(engine or payload.get("request_id"))
    evidence = []
    local_dispatch = not engine or payload.get("routine_id")
    sources = douyin_cli.required_sources(question) if iris and local_dispatch else []
    can_propose = iris and not payload.get("routine_id")
    proposal = iris_schedule.propose(question) if can_propose and local_dispatch else None
    auth_gate = None
    tool_state = {}
    if sources and not proposal and not payload.get("douyin_plan"):
        auth_gate = await douyin_cli.access(sources)
    if auth_gate:
        model, response = "Iris", {"answer": "连接抖音后，我会继续刚才的请求。"}
    elif proposal:
        model = "Iris"
        response = {"answer": "确认后，我会按这个时间执行。"}
    elif sources:
        jobs.progress(job_id, "读取抖音" + "、".join(douyin_cli.SOURCES[s] for s in sources))
        model = "douyin-open-cli"
        if plan := payload.get("douyin_plan"):
            identity = (await douyin_cli.call("auth", "status")).get("open_id")
            if not identity or identity != plan.get("account"):
                raise jobs.JobError("DOUYIN_ACCOUNT", "请重新连接原抖音账号。")
            end = time.time()
            total = 0
            for source in sources:
                posts = await douyin_cli.collect(source, plan["since"][source], end)
                with db.connect(write=True) as conn:
                    total += douyin_cli.store_posts(conn, posts, source)
                    plan["since"][source] = end
                    conn.execute("UPDATE iris_routines SET legacy_plan=? WHERE id=? AND updated=?",
                                 (db.pack(plan), payload["routine_id"], payload["updated"]))
            reply = f"抖音同步完成，新增入库 {total} 条。"
        else:
            try:
                reply = await douyin_cli.today_result(question, sources)
            except jobs.JobError as exc:
                if exc.code != "DOUYIN_AUTH":
                    raise
                auth_gate, reply = "revoked", "抖音授权已失效，扫码后可以继续收录。"
        response = {"answer": reply, "citations": []}
    elif iris and not engine and douyin_cli.asks_cli_info(question):
        model, response = "douyin-open-cli", {"answer": await douyin_cli.iris_connection_info()}
    elif iris:
        cards = iris_search.find_cards(question, content_id)
        if cards is None and not content_id:
            cards = iris_search.related_works(question) or None
        prior = []
        for record, turn in zip(history, recent):
            if turn.get("cards"):
                prior.extend(turn["cards"])
                record["cards"] = [{key: c.get(key) for key in ("ref", "title", "label", "excerpt")}
                                   for c in turn["cards"][:12]]
            if turn.get("citations"):
                record["citations"] = [ref["quote"][:500] for ref in turn["citations"][:3]]
        candidates = list(model_source(blocks)) if cards is None else []
        if sum(len(b["text"]) for b in candidates) > 18000:
            words = iris_search.terms(question)
            if payload.get("selection"):
                words.append(payload["selection"][:60])
            ranked = sorted(candidates, key=lambda b: -iris_search.relevance(words, b["text"]))
            chosen, size = [], 0
            for block in ranked:
                if size + len(block["text"]) <= 18000:
                    chosen.append(block)
                    size += len(block["text"])
            candidates = sorted(chosen, key=lambda b: b["index"])
        material = {"question": question, "title": title or "整个灵感库", "assistant_name": payload.get("assistant_name") or "Iris",
                    "history": history, "selection": payload.get("selection"), "source": candidates}
        if not content_id and cards is None:
            material["library"] = {"works": db.one("SELECT count(*) AS n FROM contents")["n"],
                                   "ideas": db.one("SELECT count(*) AS n FROM ideas WHERE deleted IS NULL")["n"],
                                   "recent_titles": [r["title"] for r in db.rows("SELECT title FROM contents ORDER BY discovered DESC LIMIT 8")]}
        jobs.progress(job_id, "正在检索灵感库")
        def on_text(text):
            preview = string_preview(json_prefix(text), "answer")
            if preview:
                jobs.previews[job_id] = {"answer": preview[:16000]}
        model, response, cards, evidence = await iris_turn.run(job_id, payload, material, cards, prior, on_text)
    else:
        inputs = await context(job_id, blocks, db.pack({"question": question, "history": history,
                                                         "selection": payload.get("selection")}))
        jobs.progress(job_id, "正在回答")
        model, response = await complete_json(
            "analysis", '用简体中文回答关于当前作品的问题。仅依据提供的素材归纳作者观点。'
            '在素材不足时明确说出限制。创作点子、推论和建议明确标为 AI 的延伸。'
            '引用原话须逐字保留和标明 index。返回 {"answer":"简明回答，纯文本","citations":[{"index":0,"quote":"逐字引语"}]}。',
            {**inputs, "source_type": kind, "has_source": bool(blocks), "history": history,
             "selection": payload.get("selection")}, question,
        )
    if model == "douyin-open-cli" and response.get("action"):
        action = response["action"]
        sources = douyin_cli.tool_sources(response)
        tool = {"action": action, "sources": sources}
        if action == "douyin_import_listed":
            previous = next((t["douyin_records"] for t in reversed(recent) if "douyin_records" in t), [])
            records = douyin_cli.selected_records(response.get("indices"), previous)
            tool = {"action": action, "records": records, "sources": list(dict.fromkeys(r["source"] for r in records))}
        if not tool["sources"]:
            response = {"answer": "请告诉我要处理哪些抖音记录，或先让我列出今天的收藏或点赞。"}
        else:
            tool_state = {"douyin_tool": tool, "douyin_window": [douyin_cli.midnight(), time.time()]}
            jobs.progress(job_id, "检查抖音授权")
            try:
                auth_gate = await douyin_cli.access(tool["sources"])
                reply = "连接抖音后，我会继续刚才的请求。" if auth_gate else await douyin_cli.run_chat_tool(tool_state)
            except jobs.JobError as exc:
                if exc.code != "DOUYIN_AUTH":
                    raise
                auth_gate, reply = "revoked", "抖音授权已失效，扫码后可继续。"
            response = {"answer": reply}
    if can_propose and not proposal and response.get("routine_proposal"):
        proposal = iris_schedule.from_model(response["routine_proposal"])
        if proposal and isinstance(response["routine_proposal"].get("tool"), dict):
            prompt = douyin_cli.task_prompt(response["routine_proposal"]["tool"])
            if prompt:
                proposal["prompt"] = prompt
            else:
                proposal = None
        response["answer"] = "确认后，我会按这个时间执行。" if proposal else "请告诉我每周哪几天、几点执行，以及要做的事。"
    if proposal and (needs := douyin_cli.required_sources(proposal["prompt"])):
        auth_gate = await douyin_cli.access(needs)
        if auth_gate:
            response["answer"] = "这项任务需要读取抖音数据。授权后，你可以继续确认任务。"
    reply = nonempty(response.get("answer"), 16000)
    if not reply:
        raise jobs.JobError("LLM_FORMAT", "模型未返回可用的回答，请重试。")
    references = []
    candidates = response.get("citations")
    for entry in candidates[:6] if isinstance(candidates, list) else []:
        if isinstance(entry, dict) and "ref" in entry:
            reference = iris_turn.verified_quote(entry, evidence)
        else:
            reference = citation(kind, blocks, entry) if not iris or material["source"] else None
        if reference and reference not in references:
            references.append(reference)
    turn = {"id": job_id, "title": title, "question": question, "selection": payload.get("selection"),
            "answer": reply, "selection_time": payload.get("selection_time"), "citations": references, "version": version, "model": model}
    if isinstance(response.get("command"), iris_douyin.PreparedCommand):
        turn["douyin_command"] = {**response["command"], "state": "pending"}
    turn.update(tool_state)
    if auth_gate:
        turn["douyin_gate"] = auth_gate
        if not proposal and not tool_state:
            turn["douyin_window"] = [douyin_cli.midnight(), time.time()]
    if proposal:
        turn["routine_proposal"] = proposal
    if iris:
        turn.update(engine=engine, cards=cards or [])
    with db.connect(write=True) as connection:
        if connection.execute("SELECT error_code FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == "CANCELLED":
            raise jobs.JobError("CANCELLED", "已停止回复")
        connection.execute("INSERT OR IGNORE INTO work_ai_turns(id,content_id,body,created,chat_id) VALUES (?,?,?,?,?)",
                           (job_id, content_id, db.pack(turn), time.time(), chat_id))
    return {"content_id": content_id}
