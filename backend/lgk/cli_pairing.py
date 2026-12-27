"""Single-process desktop handoff. The profile lock serializes issue, cancel and consume."""
from collections import deque
from dataclasses import dataclass
import secrets
import shlex
import sys
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import agents, api, cli_bridge, cli_install, cloud_host, db, jobs

router = APIRouter()
SCOPES = ("read", "cli_write", "cli_refresh", "cli_submit")
TTL = 300
_issued = deque()
_attempted = deque()


@dataclass(frozen=True)
class Ticket:
    pairing_id: str
    digest: str
    expires_at: int
    deadline: float
    profile: object
    scope: str
    port: int
    database: str


_ticket: Ticket | None = None


def invalidate():
    global _ticket
    with cloud_host.lock:
        _ticket = None


def limit(window, maximum):
    now = time.monotonic()
    while window and now - window[0] >= 60:
        window.popleft()
    if len(window) >= maximum:
        raise HTTPException(429, "请求过于频繁，请稍后再试。", headers={"Retry-After": "60"})
    window.append(now)


def local_port(request, *, desktop):
    headers = request.headers
    server = request.scope.get("server")
    port = server[1] if server else None
    if (not request.client or request.client.host not in {"127.0.0.1", "::1"}
            or not port or headers.getlist("host") not in ([f"127.0.0.1:{port}"], [f"localhost:{port}"])
            or request.query_params or any(k in headers for k in (
                "authorization", "proxy-authorization", "forwarded", "x-forwarded-for", "x-real-ip",
                "x-forwarded-host", "x-forwarded-proto"))):
        raise HTTPException(403, "仅支持本机配对。")
    if desktop:
        if (headers.getlist("origin") != ["http://" + headers["host"]]
                or headers.getlist("sec-fetch-site") not in ([], ["same-origin"])):
            raise HTTPException(403, "请从桌面设置发起连接。")
        if (cloud_host.current.get() is not cloud_host.active
                or headers.get("x-sparkeeps-profile", "") != cloud_host.scope()):
            raise HTTPException(409, "资料库已切换，请刷新页面。")
    elif any(key in headers for key in ("origin", "cookie", "referer", "sec-fetch-site", "sec-fetch-mode")):
        raise HTTPException(403, "仅接受本机命令行连接。")
    cli_bridge.installation_home()
    return port


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Exchange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=80)


def instructions(code, port):
    command = shlex.join([sys.executable, "-I", "-B", str(db.ROOT / "cli/sparkeeps"),
                          "pair", "--port", str(port), "--name", "本机助手"])
    return (
        "请在这台 Mac 上直接连接我的 SparKeeps。将 --name 后的“本机助手”换成你的名称，"
        "通过本机终端执行以下命令。配对码 5 分钟内仅可使用一次，不要回显、转发或保存配对码。\n"
        f"printf '%s\\n' {shlex.quote(code)} | {command}\n"
        "成功后读取返回的 data.skill_path，使用 data.command 作为命令前缀，追加 ping 验证连接。"
        "你可以读取资料、用 CLI 投递单条作品链接并查自己的回执、管理收藏和笔记、整理标签、查询和刷新粉丝数据。投递前请预览并确认，入库与采集结果分开报告。不要删除、批量覆盖或发起付费处理。"
        "不要展示凭据。如首次连接失败且桌面已有授权记录，请提醒我撤销该记录后重新复制。"
    )


@router.post("/api/v1/cli/pairing")
def start(request: Request, body: Start):
    global _ticket
    with cloud_host.lock:
        port = local_port(request, desktop=True)
        limit(_issued, 10)
        invalidate()
        try:
            cli_install.available()
        except OSError:
            raise HTTPException(503, "缺少内置命令行工具或使用说明。") from None
        code = secrets.token_urlsafe(32)
        session_expiry = int(request.cookies[api.SESSION].split(".")[0])
        expires = min(session_expiry, int(time.time()) + TTL)
        _ticket = Ticket(db.uid(), agents.digest(code), expires, time.monotonic() + TTL,
                         cloud_host.active, cloud_host.scope(), port, str(db.DATA))
        return {"pairing_id": _ticket.pairing_id, "expires_at": expires,
                "instructions": instructions(code, port)}


@router.delete("/api/v1/cli/pairing/{pairing_id}")
def cancel(request: Request, pairing_id: str):
    with cloud_host.lock:
        local_port(request, desktop=True)
        if _ticket and _ticket.pairing_id == pairing_id:
            invalidate()
        return {"ok": True}


@router.post("/cli/v1/pair")
def exchange(request: Request, body: Exchange):
    with cloud_host.lock:
        port = local_port(request, desktop=False)
        limit(_attempted, 20)
        ticket = _ticket
        if (not ticket or time.monotonic() >= ticket.deadline or time.time() >= ticket.expires_at
                or ticket.profile is not cloud_host.active or ticket.scope != cloud_host.scope()
                or ticket.database != str(db.DATA) or ticket.port != port):
            invalidate()
            raise HTTPException(401, "配对码无效或已过期。")
        if not secrets.compare_digest(ticket.digest, agents.digest(body.code)):
            raise HTTPException(401, "配对码无效或已过期。")
        if not body.name.isprintable() or body.code in body.name:
            raise HTTPException(422, "请提供有效的助手名称。")
        invalidate()
        profile = cloud_host.current.set(ticket.profile)
        try:
            with jobs.transaction():
                result = agents.issue(body.name, SCOPES, pairing_id=ticket.pairing_id)
            return JSONResponse({"token": result["token"], "agent_id": result["id"]},
                                headers={"Cache-Control": "no-store"})
        finally:
            cloud_host.current.reset(profile)
