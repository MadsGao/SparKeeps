import asyncio
import json

import pytest

from lgk import api, db, iris_cli, jobs, llm, work_ai


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    with db.connect(write=True) as conn:
        db.set_value(conn, "llm", {"base": "https://example.invalid/v1", "model": "default-model",
                                   "summary": "previous-summary"})


def test_material_routes_and_one_time_default(workspace, monkeypatch):
    async def gateway(config, method, path, body):
        return {"choices": [{"message": {"content": body["model"]}}]}

    async def cli(job, name, model, prompt, update):
        update("CLI reply")
        return name, "CLI reply"

    monkeypatch.setattr(llm, "request", gateway)
    monkeypatch.setattr(iris_cli, "complete", cli)
    assert asyncio.run(llm.complete("summary", "instructions", "sample"))[0] == "previous-summary"
    api.set_model_route("summary", api.ModelRoute(source="default"))
    api.set_model_route("analysis", api.ModelRoute(source="codex"))
    api.set_model_route("iris", api.ModelRoute(source="codex"))
    assert asyncio.run(llm.complete("summary", "", ""))[0] == "default-model"
    assert asyncio.run(llm.complete("polish", "", ""))[0] == "default-model"
    chunks = []
    assert asyncio.run(llm.complete_stream("analysis", "", "", chunks.append))[0] == "codex"
    assert chunks == ["CLI reply"]
    token = jobs.model_preferences.set({"default_only": True})
    try:
        assert asyncio.run(llm.complete("analysis", "", ""))[0] == "default-model"
    finally:
        jobs.model_preferences.reset(token)
    assert llm.routes()["analysis"]["source"] == "codex"


def test_iris_api_and_migration(workspace, monkeypatch):
    body = api.IrisMessage(question="解释一下灵感", use_settings=True, request_id="a"*32)
    job_id = api.send_iris_message("demo", body)["job_id"]
    job = jobs.claim(["work_chat"])
    payload = json.loads(job["payload"])
    assert payload["engine"] == "api"
    api.set_model_route("iris", api.ModelRoute(source="codex"))
    api.set_model_route("iris", api.ModelRoute(source="claude", migrate=True))
    assert llm.routes()["iris"]["source"] == "codex"

    async def mock_stream(purpose, instruction, material, update, *, route, question):
        assert route == {"source": "api", "model": "default-model"}
        assert "question" not in json.loads(material) and question == body.question
        result = '{"answer":"整理想法","citations":[]}'
        update(result)
        return "default-model", result

    monkeypatch.setattr(llm, "complete_stream", mock_stream)
    asyncio.run(work_ai.answer(job_id, payload))
    assert api.iris_chat("demo")["turns"][0]["answer"] == "整理想法"
