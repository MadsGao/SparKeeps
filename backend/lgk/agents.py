import hashlib
import json
import secrets
import time
from typing import Literal

import keyring
from keyring.errors import KeyringError
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from . import db, jobs, library, metrics

server = FastMCP(
    "灵感库", stateless_http=True, json_response=True, log_level="WARNING",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "testserver"],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
    ),
)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def find(token):
    return db.one("SELECT * FROM agents WHERE token_hash=? AND revoked IS NULL", (digest(token),))


TOKEN_SERVICE = "灵感库 Agent 投递令牌"


def store_token(agent_id, token):
    try:
        keyring.set_password(TOKEN_SERVICE, db.credential_key(agent_id), token)
    except KeyringError as exc:
        raise jobs.JobError("TOKEN_KEYCHAIN", "无法写入 macOS 钥匙串，请检查钥匙串是否可用。") from exc


def read_token(agent_id):
    agent = db.one("SELECT token_hash,token_saved FROM agents WHERE id=? AND revoked IS NULL", (agent_id,))
    if not agent:
        raise jobs.JobError("NOT_FOUND", "找不到这个 Agent，或令牌已吊销。")
    if not agent["token_saved"]:
        return {"token": None}
    try:
        token = keyring.get_password(TOKEN_SERVICE, db.credential_key(agent_id))
    except KeyringError as exc:
        raise jobs.JobError("TOKEN_KEYCHAIN", "无法读取 macOS 钥匙串，请检查钥匙串是否可用。") from exc
    return {"token": token if token and secrets.compare_digest(digest(token), agent["token_hash"]) else None}


def issue(name, scopes, *, pairing_id=None):
    token = "lgk_" + secrets.token_urlsafe(32)
    agent_id = pairing_id or db.uid()
    with db.connect(write=True) as connection:
        connection.execute("INSERT INTO agents(id,name,token_hash,scopes,created,token_saved) VALUES(?,?,?,?,?,?)",
                           (agent_id, name, digest(token), db.pack(scopes), time.time(), pairing_id is None))
        if pairing_id is None:
            store_token(agent_id, token)
        else:
            # Only the receiving CLI stores the secret. The desktop keeps its digest.
            connection.execute("INSERT INTO agent_calls VALUES(?,?,?,?)",
                               (db.uid(), agent_id, "cli.pair.ok", time.time()))
    return {"id": agent_id, "token": token}


def rotate(agent_id):
    token = "lgk_" + secrets.token_urlsafe(32)
    with db.connect(write=True) as connection:
        agent = connection.execute(
            "UPDATE agents SET token_hash=?,token_saved=1 WHERE id=? AND revoked IS NULL RETURNING id",
            (digest(token), agent_id),
        ).fetchone()
        if not agent:
            raise jobs.JobError("NOT_FOUND", "找不到这个 Agent，或令牌已吊销。")
        store_token(agent_id, token)
    return {"token": token}


def revoke(agent_id):
    with db.connect(write=True) as connection:
        agent = connection.execute("SELECT token_saved FROM agents WHERE id=? AND revoked IS NULL", (agent_id,)).fetchone()
        connection.execute("UPDATE agents SET revoked=?,token_saved=0 WHERE id=? AND revoked IS NULL", (time.time(), agent_id))
        if agent and agent["token_saved"]:
            try:
                keyring.delete_password(TOKEN_SERVICE, db.credential_key(agent_id))
            except KeyringError:
                pass


def access(ctx, tool, scope):
    request = ctx.request_context.request
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    agent = find(token)
    scopes = json.loads(agent["scopes"]) if agent else []
    if not scopes or (scope is not None and scope not in scopes):
        raise ValueError("此令牌没有执行该操作的权限。")
    with db.connect(write=True) as connection:
        connection.execute("INSERT INTO agent_calls VALUES(?,?,?,?)", (db.uid(), agent["id"], tool, time.time()))
    return agent


@server.tool()
def lgk_ping(ctx: Context) -> dict:
    """验证本机灵感库连接。"""
    agent = access(ctx, "lgk_ping", None)
    return {"ok": True, "agent": agent["name"]}


@server.tool()
def submit_content(url: str, ctx: Context, note: str | None = None,
                   capture_mode: Literal["direct", "browser"] = "direct") -> dict:
    """传 url 即可保存，视频按自动转写设置处理。browser 仅适用于新抖音视频。用 get_job_status 查询进度。"""
    agent = access(ctx, "submit_content", "submit")
    return library.submission(library.submit_url(url, agent["id"], note[:500] if note else None,
        capture_mode=capture_mode))


@server.tool()
def get_job_status(job_id: str, ctx: Context) -> dict:
    """查询自己的投递。state 仅表示解析，capture.state 表示信息、封面和文稿进度，原视频单独查看 capture.video。"""
    agent = access(ctx, "get_job_status", "submit")
    row = library.receipt_job(job_id, agent["id"]) or db.one(
        """SELECT * FROM jobs WHERE id=? AND kind='submit' AND json_extract(payload,'$.agent_id')=?
           AND json_extract(payload,'$.id') IS NULL""", (job_id, agent["id"]))
    if not row:
        raise ValueError("找不到此 Agent 投递的任务。")
    status = library.receipt_status(job_id, row)
    if row["state"] == "done" and (status["result"] or {}).get("content_id"):
        content_id = status["result"]["content_id"]
        stages = db.rows(
            """SELECT * FROM jobs WHERE json_extract(payload,'$.id')=? AND kind IN ('process','analyze','cover','video')
               ORDER BY created DESC LIMIT 8""", (content_id,),
        )
        status["processing"] = [jobs.public(item) for item in stages]
    return status


@server.tool()
def search_inspirations(query: str, ctx: Context) -> list[dict]:
    """搜索灵感库，结果注明命中的内容层。"""
    access(ctx, "search_inspirations", "read")
    return library.search(query[:200].strip()) if query.strip() else []


@server.tool()
def get_content(content_id: str, ctx: Context) -> dict:
    """读取一条素材的原始内容、AI 分析和用户灵感。"""
    access(ctx, "get_content", "read")
    result = library.full(content_id)
    for field in ("jobs", "media", "sources"):
        result.pop(field, None)
    return result


@server.tool()
def get_own_overview(ctx: Context, days: int = 7) -> dict:
    """读取各平台的整体表现和统计周期。"""
    access(ctx, "get_own_overview", "read")
    return metrics.overview(30 if days == 30 else 7)


@server.tool()
def add_agent_analysis(content_id: str, body: str, ctx: Context, suggest_as_idea: bool = False) -> dict:
    """写入注明来源的 AI 分析，可提交用户采纳审批。"""
    agent = access(ctx, "add_agent_analysis", "analysis")
    library.get(content_id)
    if not body.strip() or len(body) > 30000:
        raise ValueError("分析正文需要在 1 至 30000 字之间。")
    analysis_id = db.uid()
    with db.connect(write=True) as connection:
        connection.execute("INSERT INTO analyses VALUES(?,?,?,?,?,?,?,?)",
                           (analysis_id, content_id, agent["name"], agent["id"], None, body, "agent", time.time()))
        library.reindex(connection, content_id)
        result = {"analysis_id": analysis_id}
        if suggest_as_idea:
            approval_id = db.uid()
            connection.execute("INSERT INTO approvals VALUES(?,?,?,?,'pending',?,NULL)",
                               (approval_id, agent["id"], content_id, analysis_id, time.time()))
            result.update(approval_id=approval_id, state="pending_approval")
    return result


@server.tool()
def get_approval_status(approval_id: str, ctx: Context) -> dict:
    """读取此 Agent 发起的审批状态。"""
    agent = access(ctx, "get_approval_status", "analysis")
    row = db.one("SELECT id,state,decided FROM approvals WHERE id=? AND agent_id=?", (approval_id, agent["id"]))
    if row is None:
        raise ValueError("找不到此 Agent 的审批。")
    return row
