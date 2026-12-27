"""Local, single-turn CLI transports for background jobs and interactive clients."""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import tempfile

from . import db, jobs

NAMES = {"codex": "Codex", "claude": "Claude Code", "grok": "Grok Build"}
LOGIN = {"codex": "codex login", "claude": "claude auth login", "grok": "grok login"}
_active = {}


def binary(name):
    if name not in NAMES:
        return None
    home = Path.home()
    dirs = [os.getenv("PATH", ""), str(home / ".local/bin"), str(home / ".grok/bin"),
            "/opt/homebrew/bin", "/usr/local/bin", "/Applications/Codex.app/Contents/Resources"]
    return shutil.which(name, path=os.pathsep.join(dirs))


def engines():
    result = []
    for key, label in NAMES.items():
        found = bool(binary(key))
        result.append({"id": key, "name": label, "found": found,
                       "ready": found and bool(db.setting("iris_verified_" + key, False)), "login": LOGIN[key]})
    return result


def failure(name, message):
    problem = str(message).lower()
    if any(word in problem for word in ("quota", "rate limit", "usage limit", "capacity", "credit", "429")):
        return jobs.JobError("CLI_LIMIT", f"{NAMES[name]} 的额度或请求频率受限，请稍后再试或切换工具。")
    if any(word in problem for word in ("auth", "login", "log in", "sign in", "401", "403", "api key", "credential")):
        return jobs.JobError("CLI_AUTH", f"请在终端运行 {LOGIN[name]} 完成登录，再重新检测。")
    return jobs.JobError("CLI_FAILED", f"{NAMES[name]} 没有完成回复。请在该 CLI 中检查连接和所选模型后重试。")


@asynccontextmanager
async def process(name, args, cwd):
    path = binary(name)
    if not path:
        raise jobs.JobError("CLI_MISSING", f"未找到 {NAMES[name]}，请安装后重新检测。")
    env = {**os.environ, "PATH": os.pathsep.join([str(Path(path).parent), "/opt/homebrew/bin", "/usr/local/bin", os.getenv("PATH", "")])}
    proc = await asyncio.create_subprocess_exec(path, *args, cwd=cwd, env=env, start_new_session=True,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=2**21)
    async def read_errors():
        tail = b""
        while chunk := await proc.stderr.read(4096):
            tail = (tail + chunk)[-8192:]
        return tail.decode(errors="replace")
    errors = asyncio.create_task(read_errors())
    try:
        yield proc, errors
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), 1.5)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
        errors.cancel()
        await asyncio.gather(errors, return_exceptions=True)


async def packet(proc, name, errors):
    while line := await proc.stdout.readline():
        try:
            event = json.loads(line)
        except (UnicodeError, ValueError):
            continue
        if isinstance(event, dict):
            return event
    raise failure(name, await errors)


async def codex(directory, prompt=None, model=None, update=None):
    args = ["app-server", "--listen", "stdio://", "-c", 'web_search="disabled"',
            "-c", "features.shell_tool=false", "-c", "features.unified_exec=false",
            "-c", "features.apps=false", "-c", "features.plugins=false", "-c", "features.hooks=false",
            "-c", "features.multi_agent=false", "-c", "skills.include_instructions=false",
            "-c", "project_doc_max_bytes=0", "-c", "mcp_servers={}"]
    async with process("codex", args, directory) as (proc, errors):
        def send(data):
            proc.stdin.write((json.dumps(data) + "\n").encode())
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "lingganku", "version": "1"},
                                                          "capabilities": {"experimentalApi": True}}})
        answer, current_model, cursor_models = "", model, []
        while True:
            event = await packet(proc, "codex", errors)
            method, ident = event.get("method"), event.get("id")
            data = event.get("result") or event.get("params") or {}
            if method and ident is not None:
                send({"id": ident, "error": {"code": -32601, "message": "Reading session has no tools"}})
            elif event.get("error"):
                raise failure("codex", event["error"])
            elif ident == 1:
                send({"method": "initialized"})
                if prompt is None:
                    send({"id": 2, "method": "model/list", "params": {"limit": 100}})
                else:
                    params = {"cwd": directory, "ephemeral": True, "sandbox": "read-only", "approvalPolicy": "never",
                              "environments": [], "baseInstructions": "你是灵感库的阅读助理。仅处理用户提供的材料，直接回复，不调用工具。"}
                    if model:
                        params["model"] = model
                    send({"id": 3, "method": "thread/start", "params": params})
            elif ident == 2:
                cursor_models.extend(row["model"] for row in data.get("data", []) if row.get("model") and not row.get("hidden"))
                if not data.get("nextCursor"):
                    return cursor_models
                send({"id": 2, "method": "model/list", "params": {"limit": 100, "cursor": data["nextCursor"]}})
            elif ident == 3:
                current_model = data.get("model") or model
                send({"id": 4, "method": "turn/start", "params": {"threadId": data["thread"]["id"],
                                                                  "input": [{"type": "text", "text": prompt}]}})
            elif method == "item/agentMessage/delta":
                answer += data.get("delta", "")
                update(answer)
            elif method == "item/completed" and data.get("item", {}).get("type") == "agentMessage":
                answer = data["item"].get("text") or answer
            elif method == "turn/completed":
                if data["turn"].get("status") != "completed":
                    raise failure("codex", data["turn"].get("error"))
                return current_model or "Codex", answer
            elif method == "error" and not data.get("willRetry"):
                raise failure("codex", data)


async def models(name):
    try:
        async with asyncio.timeout(14):
            with tempfile.TemporaryDirectory() as directory:
                if name == "codex":
                    return await codex(directory)
                if name == "grok":
                    async with process(name, ["models"], directory) as (proc, errors):
                        proc.stdin.close()
                        output = (await proc.stdout.read()).decode(errors="replace")
                        if await proc.wait() == 0:
                            return re.findall(r"(?m)^\s*[*-]\s+([\w.:-]+)\b", output.partition("Available models:")[2])
    except (OSError, TimeoutError, jobs.JobError, ValueError):
        pass
    return []


async def messages(name, directory, prompt, model, update):
    if name == "claude":
        args = ["-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                "--settings", '{"disableAllHooks":true}', "--no-session-persistence"]
    else:
        path = Path(directory) / "question.txt"
        path.write_text(prompt)
        args = ["--prompt-file", str(path), "--output-format", "streaming-messages-json", "--include-partial-messages",
                "--tools", "", "--no-subagents", "--disable-web-search", "--max-turns", "1"]
    if model:
        args += ["--model", model]
    async with process(name, args, directory) as (proc, errors):
        if name == "claude":
            proc.stdin.write(prompt.encode())
            await proc.stdin.drain()
        proc.stdin.close()
        answer, current_model = "", model
        while True:
            event = await packet(proc, name, errors)
            message = event.get("message") or {}
            current_model = message.get("model") or event.get("model") or current_model
            if event.get("type") == "stream_event":
                delta = event.get("event", {}).get("delta", {})
                if delta.get("type") == "text_delta":
                    answer += delta["text"]
                    update(answer)
            elif event.get("type") == "assistant":
                answer = "".join(part.get("text", "") for part in message.get("content", []) if part.get("type") == "text") or answer
                update(answer)
            elif event.get("type") == "result":
                if event.get("is_error") or event.get("subtype") not in (None, "success"):
                    raise failure(name, event)
                return current_model or NAMES[name], event.get("result") or answer


async def complete(job_id, name, model, prompt, update):
    async def call():
        with tempfile.TemporaryDirectory(prefix="sparkeeps-model-") as directory:
            if name == "codex":
                return await codex(directory, prompt, model, update)
            return await messages(name, directory, prompt, model, update)
    task = _active[job_id] = asyncio.create_task(call())
    try:
        result = await asyncio.wait_for(task, 180)
        if not result[1].strip():
            raise failure(name, "")
        with db.connect(write=True) as connection:
            db.set_value(connection, "iris_verified_" + name, True)
        return result
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            raise
        raise jobs.JobError("CANCELLED", "已停止回复")
    except (TimeoutError, OSError, jobs.JobError) as exc:
        with db.connect(write=True) as connection:
            db.set_value(connection, "iris_verified_" + name, False)
        if isinstance(exc, TimeoutError):
            raise jobs.JobError("CLI_TIMEOUT", "等待回复超时，可以重试或切换工具。") from exc
        if isinstance(exc, OSError):
            raise jobs.JobError("CLI_FAILED", "无法启动模型工具，请重新检测。") from exc
        raise
    finally:
        _active.pop(job_id, None)


def stop(job_id):
    if task := _active.get(job_id):
        task.cancel()
