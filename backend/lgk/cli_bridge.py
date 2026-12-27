"""Loopback-only CLI adapter. No web-session fallback or arbitrary API forwarding."""
import json
import os
from pathlib import Path
from typing import Literal
import sys
import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import agents, api, cli_install, cloud_host, db, jobs, library, metrics
from .cli_followers import enqueue_refresh, followers

router = APIRouter()
VERSION = "1.0.0"
READ = {"saved", "works", "search", "content", "transcript", "summary", "ideas",
        "notes", "highlights", "tags", "creators", "tasks", "stats followers", "overview"}
WRITE = {"favorite", "idea", "highlight", "comment", "tag", "set-tags"}
SCOPES = {**dict.fromkeys(READ, "read"), **dict.fromkeys(WRITE, "cli_write"),
          "refresh": "cli_refresh", "process": "cli_process", "document": "cli_process",
          "submit": "cli_submit", "receipt": "cli_submit", "analysis": "analysis", "approval": "analysis"}
MUTATIONS = WRITE | {"refresh", "process", "document", "submit", "analysis"}
_pending = {}


@router.get("/api/v1/cli/status")
def status():
    root = Path.home()
    try:
        installation_home()
        supported = cli_install.available()
    except (HTTPException, OSError, KeyError):
        supported = False
    return dict(install_supported=supported, installed=cli_install.installed(root,"cli"),
                skill_installed=cli_install.installed(root,"skill"), version=VERSION, scopes=sorted(set(SCOPES.values()) | {"submit"}),
                commands=["sparkeeps stats followers", "sparkeeps saved", "sparkeeps search --query 关键词",
                          "sparkeeps works", "sparkeeps --help"])


class InstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target: Literal["cli", "skill"]


def installation_home():
    home = Path(os.environ.get("HOME", ""))
    if not home.is_absolute() or home.is_symlink():
        raise HTTPException(403, "无法确认安装目录。")
    preview = "lgk.preview" in sys.modules or api.SESSION == "lgk_dev_19661"
    if preview:
        import pwd
        actual = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
        if (api.SESSION != "lgk_dev_19661" or home.resolve() == actual
                or db.DATA.resolve() != home.resolve() / "data"):
            raise HTTPException(403, "预览仅允许安装到隔离目录。")
    elif not os.environ.get("LGK_DESKTOP_BUILD"):
        raise HTTPException(403, "仅桌面版支持安装。")
    return home


@router.post("/api/v1/cli/install")
def install(request: Request, body: InstallRequest):
    # app.local_access enforces desktop session and profile before this route.
    headers = request.headers
    if (not request.client or request.client.host not in {"127.0.0.1", "::1"}
            or "authorization" in headers or "proxy-authorization" in headers
            or any(k in headers for k in ("forwarded", "x-forwarded-for", "x-real-ip"))
            or headers.getlist("origin") != ["http://" + headers.get("host","")]
            or headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or request.url.hostname not in {"localhost", "127.0.0.1"}):
        raise HTTPException(403, "只能从本机桌面设置安装。")
    if request.query_params:
        raise HTTPException(422, "安装仅接受目标类型。")
    with cloud_host.lock:
        if cloud_host.current.get() is not cloud_host.active or headers.get("x-sparkeeps-profile","") != cloud_host.scope():
            raise HTTPException(409, "账户已切换，请刷新页面。")
        try:
            cli_install.install(installation_home(), [body.target])
        except FileExistsError:
            raise HTTPException(409, "目标已存在，未覆盖。") from None
        except OSError:
            raise HTTPException(422, "安装失败，请检查安装资源和目录权限。") from None
        return status()


class Call(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_max_length=30000)
    command: str = Field(max_length=40)
    id: str | None = Field(None, min_length=1, max_length=128)
    ids: list[str] = Field(default_factory=list, max_length=50)
    query: str = Field("", max_length=200)
    text: str = ""
    tags: list[str] = Field(default_factory=list, max_length=32)
    quote: str | None = Field(None, max_length=2000)
    platform: str | None = Field(None, min_length=1, max_length=40)
    account: str | None = Field(None, min_length=1, max_length=256)
    history: bool = False
    refresh: bool = False
    suggest: bool = False
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=1000000)
    days: int = 7
    confirm: str | None = Field(None, max_length=100)


def select(row, fields):
    return {k: row[k] for k in fields.split() if k in row} if row else None


def page(rows, p, *, sliced=False):
    values = rows if sliced else rows[p.offset:p.offset+p.limit+1]
    return {"items": values[:p.limit], "next_offset": p.offset+p.limit if len(values)>p.limit else None}


def query(p, agent):
    cmd, cid = p.command, p.id
    if cmd == "ping":
        return {"version": VERSION, "scopes": json.loads(agent["scopes"])}
    if cmd == "stats followers":
        return {"items": followers(p.platform, p.account, p.history, p.offset, p.limit)}
    if cmd == "overview":
        if p.days not in (7, 30):
            raise ValueError()
        return {name: select(entry["snapshot"], "identity captured_at fans posts metric value period_start period_end")
                for name,entry in metrics.overview(p.days).items()}
    if cmd in ("saved", "works"):
        rows = library.list_contents("saved" if cmd=="saved" else "all", limit=p.limit+1,
                                     offset=p.offset, query=p.query)
        return page([select(row, "id platform title author kind published discovered favorite summary")
                     for row in rows], p, sliced=True)
    if cmd == "search":
        if not p.query.strip():
            raise ValueError()
        return page(library.search(p.query.strip()), p)
    if cmd in ("content", "transcript", "summary"):
        item = library.full(cid)
        result = select(item, "id title platform author kind published")
        if cmd != "summary":
            result.update(select(item, "body description transcript polished image_text"))
            result["documents"] = item["work_ai"]["documents"]
            result["article_text"] = [block["text"] for block in (item.get("article") or {}).get("blocks",[])
                                      if block.get("text")]
        if cmd != "transcript":
            result.update(select(item, "brief analyses"))
            result["overview"] = None
            for analysis in item["analyses"]:
                if analysis["kind"]=="full" and not analysis["agent_id"]:
                    try:
                        overview = json.loads(analysis["body"])
                    except ValueError:
                        continue
                    if isinstance(overview,dict) and overview.get("version")==item["work_ai"]["version"]:
                        result["overview"] = select(overview,"summary points topics")
                        break
        return result
    if cmd in ("ideas", "highlights", "notes"):
        rows = library.ideas(cid, kind={"ideas":"idea","highlights":"highlight"}.get(cmd))
        if cmd == "notes":
            rows = [c for r in rows for c in r["comments"]]
        return page(rows, p)
    if cmd == "tags":
        return page(api.idea_tags(), p)
    if cmd in ("creators", "tasks"):
        sql = ("SELECT id,name,platform,paused,interval_hours FROM creators ORDER BY name,id"
               if cmd=="creators" else "SELECT id,kind,state,error_code,created FROM jobs ORDER BY created DESC,id")
        if cid:
            sql = sql.replace(" ORDER BY", " WHERE id=? ORDER BY")
        return page(db.rows(sql+" LIMIT ? OFFSET ?", ((cid,) if cid else ())+(p.limit+1,p.offset)), p, sliced=True)
    if cmd == "receipt":
        row = library.receipt_job(cid, agent["id"])
        if not row:
            raise ValueError()
        return select(row, "content_id state error_code created")
    if cmd == "approval":
        return db.one("SELECT id,state,decided FROM approvals WHERE id=? AND agent_id=?", (cid,agent["id"])) or {}
    raise ValueError()


def confirm(p, agent):
    # Called under cloud_host.lock. One use, exact arguments, bound to this agent and profile.
    now = time.monotonic()
    for key in list(_pending):
        if _pending[key][0] <= now:
            del _pending[key]
    payload = p.model_dump(exclude={"confirm"})
    signature = (cloud_host.scope(), agent["token_hash"], agents.digest(db.pack(payload)))
    if p.confirm:
        if _pending.pop(p.confirm, (None,None))[1] != signature:
            raise HTTPException(409)
        return
    if len(_pending) >= 512:
        raise HTTPException(429)
    nonce = secrets.token_urlsafe(24)
    _pending[nonce] = (now+300, signature)
    return dict(preview=p.model_dump(exclude_defaults=True), confirm=nonce, expires_in=300)


def mutate(p, agent):
    cmd, cid = p.command, p.id
    if p.ids and (cid or cmd not in ("favorite", "process") or len(set(p.ids))!=len(p.ids)):
        raise ValueError()
    if cmd == "stats followers":
        if not p.platform or not p.account or not followers(p.platform, p.account):
            raise ValueError()
    if cmd in ("favorite","process"):
        for target in p.ids or [cid]:
            library.get(target)
    if cmd == "submit":
        library.link_identity(p.text.strip())
    if preview := confirm(p, agent):
        return preview
    if cmd == "stats followers":
        job_id = enqueue_refresh(p.platform,p.account,agent["id"])
        return {"job_id":job_id, "items":followers(p.platform,p.account), "refresh":"queued"}
    if cmd in ("favorite","process"):
        with db.connect(write=True) as conn:
            items = []
            for target in p.ids or [cid]:
                jobs.require_content(conn, target)
                item = {"id":target}
                if cmd == "favorite":
                    library.mark(conn, target, favorite=True)
                else:
                    item["job_id"] = library.enqueue_content(conn,"process",target,manual=True)
                items.append(item)
            return {"items":items}
    if cmd in ("idea","highlight"):
        if cmd=="highlight" and (not cid or not (p.quote or "").strip()):
            raise ValueError()
        return api.idea(api.Idea(content_id=cid,text=p.text,quote=p.quote,tags=p.tags,kind=cmd))
    if cmd == "comment":
        return api.add_idea_comment(cid, api.IdeaComment(text=p.text))
    if cmd == "tag":
        return api.create_idea_tag(api.IdeaTag(name=p.text))
    if cmd == "set-tags":
        if not p.tags:
            raise ValueError()
        return api.update_idea(cid,api.IdeaUpdate(tags=p.tags))
    if cmd == "document":
        return api.generate_work_document(cid,api.WorkDocument(task=p.text))
    if cmd == "submit":
        return {"job_id":library.submit_url(p.text,agent["id"])}
    if cmd == "analysis":
        from types import SimpleNamespace
        ctx = SimpleNamespace(request_context=SimpleNamespace(request=agent["request"]))
        return agents.add_agent_analysis(cid,p.text,ctx,p.suggest)
    raise ValueError()


def audit(agent, action, state):
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO agent_calls VALUES(?,?,?,?)",
                     (db.uid(),agent["id"],f"cli.{action}.{state}",time.time()))


def dispatch(request, p):
    bearer = request.headers.get("authorization","")
    agent = agents.find(bearer[7:]) if bearer.startswith("Bearer lgk_") else None
    if not agent:
        raise HTTPException(401)
    action = "refresh" if p.command=="stats followers" and p.refresh else p.command
    if (p.command=="refresh" or action not in {*SCOPES,"ping"} or
            p.refresh and p.command!="stats followers" or p.ids and action not in ("favorite","process")):
        audit(agent, "unknown", "denied")
        raise HTTPException(400)
    scopes = json.loads(agent["scopes"])
    # Legacy submit grants still work. Never add submit to a paired token:
    # MCP checks that separate scope directly and does not use CLI confirmations.
    legacy_submit = action in {"submit", "receipt"} and "submit" in scopes
    if action != "ping" and not legacy_submit and (
            SCOPES[action] not in scopes or action == "refresh" and "read" not in scopes):
        audit(agent, action, "denied")
        raise HTTPException(403)
    agent["request"] = request
    try:
        data = mutate(p, agent) if action in MUTATIONS else query(p, agent)
    except Exception:
        audit(agent, action, "failed")
        raise
    audit(agent, action, "preview" if "confirm" in data else "ok")
    return data


@router.post("/cli/v1/run")
def run(request: Request, body: Call):
    headers = {"Cache-Control":"no-store"}
    try:
        if request.headers.get("origin") is not None or not request.client or request.client.host not in ("127.0.0.1","::1","testclient"):
            raise HTTPException(403)
        with cloud_host.lock:
            profile = cloud_host.active
            token = cloud_host.current.set(profile)
            try:
                result = dispatch(request,body)
                if cloud_host.active is not profile:
                    raise HTTPException(409)
                return JSONResponse({"ok":True,"data":result},headers=headers)
            finally:
                cloud_host.current.reset(token)
    except HTTPException as exc:
        code = exc.status_code
    except jobs.JobError as exc:
        code = 404 if exc.code=="NOT_FOUND" else 422
    except (TypeError,ValueError):
        code = 422
    except Exception:
        code = 500
    return JSONResponse({"ok":False,"error":{400:"INVALID_COMMAND",401:"UNAUTHORIZED",403:"DENIED",
        404:"NOT_FOUND",409:"CONFLICT",422:"INVALID_INPUT",429:"TOO_MANY_PREVIEWS"}.get(code,"FAILED")},code,headers=headers)
