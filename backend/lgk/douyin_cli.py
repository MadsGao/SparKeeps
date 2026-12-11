"""Local, user-authorized Douyin reads and opt-in daily imports."""
import asyncio
import base64
import hashlib
import io
import json
import os
import platform
import re
import shutil
import tarfile
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Literal

from . import db, jobs, library, platforms

router = APIRouter(prefix="/api/v1/douyin-cli")
ZONE = ZoneInfo("Asia/Shanghai")
SOURCES = {"favorites": "收藏", "likes": "点赞"}
DEFAULT = {"sources": [], "time": "22:00", "since": {}, "last": "", "error": ""}
HASHES = {"arm64": "351c05d24ce3836610558c044b9b66b67c502bdac2ff24fdf1fbec1b93d2ef80",
          "amd64": "e53c80fb16eefb2d40d405da945bafff8ebaf58aa524d78f02617c0b118bf051"}
lock = asyncio.Lock()


def fail(message):
    return jobs.JobError("DOUYIN_CLI", message)


def executable():
    local = db.DATA / "components" / "douyin-cli" / "douyin-open-cli"
    for path in (local, Path.home() / ".local/bin/douyin-open-cli", shutil.which("douyin-open-cli")):
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return Path(path)
    return None


@router.post("/install")
async def install():
    if executable():
        return {"installed": True}
    arch = {"x86_64": "amd64", "arm64": "arm64"}.get(platform.machine())
    if platform.system() != "Darwin" or arch not in HASHES:
        raise fail("请先从抖音开放平台安装适用于本机的 CLI。")
    pkg = f"douyin-open-cli-1.0.8-darwin-{arch}.tar.gz"
    async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
        response = await client.get("https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/" + pkg)
    if response.status_code != 200 or hashlib.sha256(response.content).hexdigest() != HASHES[arch]:
        raise fail("下载或校验失败，请稍后重试。")
    dest = db.DATA / "components" / "douyin-cli"
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(response.content)) as archive, tempfile.NamedTemporaryFile(dir=dest) as tmp:
        shutil.copyfileobj(archive.extractfile("douyin-open-cli"), tmp)
        tmp.flush()
        os.chmod(tmp.name, 0o700)
        try:
            os.link(tmp.name, dest / "douyin-open-cli")
        except FileExistsError:
            pass
    return {"installed": True}


async def call(*args):
    path = executable()
    if not path:
        raise fail("请先在设置中安装并授权抖音 CLI。")
    proc = await asyncio.create_subprocess_exec(str(path), *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    try:
        raw, _ = await asyncio.wait_for(proc.communicate(), 90)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    try:
        obj = json.loads(raw)
    except ValueError:
        raise fail("抖音 CLI 未返回有效结果，请检查连接和授权。")
    if isinstance(obj, dict):
        error = obj.get("error")
        code = error.get("code") if isinstance(error, dict) else obj.get("code")
        if code in {"AUTH_REQUIRED", "AUTH_SCOPE_INSUFFICIENT", "SCOPE_INSUFFICIENT", "AUTH_SCOPE_REQUIRED"}:
            raise jobs.JobError("DOUYIN_AUTH", "需要重新扫码授权抖音。")
    if not isinstance(obj, dict) or proc.returncode or obj.get("ok") is False or obj.get("error"):
        raise fail("抖音 CLI 读取失败，请检查网络、账号权限或重新扫码。")
    return obj.get("data", obj)


async def access(sources):
    """Return the next interactive step or None when these reads are authorized."""
    if not executable():
        return "install"
    state = await call("auth", "status")
    if "user.video.engagement.records" in (state.get("missing_scopes") or []):
        return "authorize"
    if state.get("logged_in") and not state.get("token_expired"):
        return None
    if state.get("token_expired") or state.get("credential_status") == "expired":
        # Business commands can renew an expired token. Probe only the requested scope.
        source = sources[0]
        scale = 1000 if source == "likes" else 1_000_000
        end = int(time.time() * scale)
        try:
            await call("user", source, "--count", "1", "--min-time", str(end-scale), "--max-time", str(end))
            return None
        except jobs.JobError as exc:
            if exc.code != "DOUYIN_AUTH":
                raise
        return "expired"
    return "authorize"


@router.get("/status")
async def status():
    state = await call("auth", "status") if executable() else {}
    return {"installed": bool(executable()), "connected": state.get("logged_in") is True}


async def iris_connection_info():
    if not executable():
        summary = "本机尚未安装抖音 CLI，可以在设置中安装并授权。"
    else:
        try:
            state = await call("auth", "status")
            if state.get("token_expired") or state.get("credential_status") == "expired":
                summary = "抖音 CLI 当前凭证已过期。读取时会尝试续期，必要时会提示扫码。"
            elif not state.get("logged_in"):
                summary = "抖音 CLI 已安装，当前尚未登录。"
            elif "user.video.engagement.records" in (state.get("missing_scopes") or []):
                summary = "抖音 CLI 已登录，还需要授权读取点赞和收藏记录。"
            else:
                summary = "抖音 CLI 已连接，当前授权有效。"
        except (jobs.JobError, OSError, TimeoutError):
            summary = "抖音 CLI 已安装，本次查询未能确认授权状态。"
    return summary + "\n\n你可以让我查实时粉丝数、查看账号报表、搜索作品或用户、读取收藏和点赞，也可以把视频导入灵感库。具体命令和参数可从本机 CLI 查询。发布作品、回复评论等操作会先展示内容和参数，确认后执行。"


@router.post("/auth/{step}")
async def auth(step: Literal["begin", "complete"], force: bool = False):
    flags = ["--force"] if force and step == "begin" else []
    result = await call("auth", "login", "--" + step, *flags)
    state = result.get("status")
    public = {"status": state}
    if state == "pending" and step == "begin":
        path = Path(result.get("qr_image_path", ""))
        if not path.is_file() or path.stat().st_size > 2_000_000:
            raise fail("未取得本次授权二维码。")
        png = path.read_bytes()
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise fail("授权二维码无效。")
        public["qr"] = "data:image/png;base64," + base64.b64encode(png).decode()
    if state == "success":
        async with lock:
            plan = routine()
            if plan["error"]:
                plan["error"] = ""
                with db.connect(write=True) as connection:
                    db.set_value(connection, "douyin-routine", plan)
    if state not in {"pending", "success"}:
        raise fail("授权尚未完成，请重新获取二维码。")
    return public


def midnight():
    return datetime.now(ZONE).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def normalize(obj):
    return {k.lower().replace("_", ""): v for k, v in obj.items()} if isinstance(obj, dict) else {}


async def collect(source, start, end):
    unit = 1_000 if source == "likes" else 1_000_000
    low, high = int(start * unit), int(end * unit)
    posts = {}
    while high > low:
        result = normalize(await call("user", source, "--count", "30", "--min-time", str(low), "--max-time", str(high)))
        for _ in range(3):
            if "data" not in result or not isinstance(result["data"], dict):
                break
            if result.get("errorcode") or result.get("statuscode"):
                raise fail("抖音未能读取作品列表。")
            result = normalize(result["data"])
        if result.get("errorcode") or result.get("statuscode"):
            raise fail("抖音未能读取作品列表。")
        items = next((result[k] for k in ("videos", "videolist", "videoinfolist", "videoinfos", "awemelist", "itemlist", "items", "list") if k in result), None)
        if not isinstance(items, list):
            raise fail("抖音返回的列表格式尚未识别，同步进度已保留。")
        for raw in items:
            item = normalize(raw)
            item = normalize(item.get("videoinfo") or item.get("awemeinfo")) or item
            key = str(item.get("videoid") or item.get("awemeid") or item.get("itemid") or "")
            if not re.fullmatch("[0-9]{1,20}", key):
                raise fail("作品缺少可核对的 ID，同步进度已保留。")
            title = str(item.get("title") or item.get("desc") or f"抖音作品 {key}")
            author = normalize(item.get("author")).get("nickname") or ""
            posts[key] = platforms.Content("douyin", key, f"https://www.douyin.com/video/{key}", title, author, "video", description=title)
        if result.get("hasmore") in (False, 0, "0"):
            break
        try:
            cursor = int(result["cursor"])
        except (KeyError, ValueError, TypeError):
            raise fail("抖音未返回可核对的分页进度。")
        if cursor >= high:
            raise fail("抖音分页进度异常，请稍后重试。")
        high = cursor
    return posts


def store_posts(connection, posts, source):
    added = 0
    for post in posts.values():
        if connection.execute("SELECT 1 FROM deleted_subscription_posts WHERE platform=? AND external_id=?", (post.platform, post.external_id)).fetchone():
            continue
        cid, new = library.insert_content(connection, post)
        marker = f"douyin-cli:{source}:{post.external_id}"
        connection.execute("INSERT OR IGNORE INTO sources VALUES (?,?, 'share', NULL, ?, ?)",
                           (marker, cid, "抖音" + SOURCES[source], time.time()))
        if new:
            jobs.enqueue(connection, "submit", {"url": post.url, "note": "抖音 CLI 收录"}, "douyin-enrich:" + cid)
        else:
            connection.execute("UPDATE contents SET historical=0 WHERE id=?", (cid,))
        library.reindex(connection, cid)
        added += int(new)
    return added


@router.get("/routine")
def routine():
    return db.setting("douyin-routine") or DEFAULT.copy()


class Plan(BaseModel):
    sources: list[Literal["likes", "favorites"]]
    time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")


@router.put("/routine")
async def configure(plan: Plan):
    async with lock:
        old = routine()
        identity = (await call("auth", "status")).get("open_id") if plan.sources else None
        if plan.sources and not identity:
            raise fail("请先在设置的「抖音 CLI 授权」中连接账号。")
        since = old["since"] if old.get("account") == identity else {}
        updated = {**DEFAULT, "account": identity, "sources": sorted(set(plan.sources)), "time": plan.time,
                   "since": {s: since.get(s, midnight()) for s in plan.sources},
                   "generation": db.uid()}
        with db.connect(write=True) as connection:
            db.set_value(connection, "douyin-routine", updated)
        return updated


def schedule():
    plan = routine()
    now = datetime.now(ZONE)
    hour, minute = map(int, plan["time"].split(":"))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < due:
        due -= timedelta(days=1)
    if plan["sources"] and min(plan["since"].values()) < due.timestamp() and not plan["error"]:
        jobs.submit("douyin_routine", {"generation": plan["generation"]}, "douyin-routine")


async def daily(job_id, payload):
    async with lock:
        plan = routine()
        today = datetime.now(ZONE).date().isoformat()
        if payload["generation"] != plan.get("generation"):
            return
        end = time.time()
        try:
            identity = (await call("auth", "status")).get("open_id")
            if not identity or (plan.get("account") and plan["account"] != identity):
                raise fail("请确认抖音授权账号并重新保存例行任务。")
            plan["account"] = identity
            for src in plan["sources"]:
                posts = await collect(src, plan["since"][src], end)
                with db.connect(write=True) as connection:
                    store_posts(connection, posts, src)
                    plan["since"][src] = end
                    db.set_value(connection, "douyin-routine", plan)
        except Exception:
            plan["error"] = "同步中断，检查授权后可重试。"
            with db.connect(write=True) as connection:
                db.set_value(connection, "douyin-routine", plan)
            raise
        plan.update(last=today, error="")
        with db.connect(write=True) as connection:
            db.set_value(connection, "douyin-routine", plan)


def import_intent(question):
    question = question.replace("我们的灵感库", "灵感库").replace("的视频都", "的视频").replace("视频都", "视频")
    question = re.sub(r"导入(?:进|到)", "导入", question)
    action = r"(?:导入|同步|收录|存到|存进|保存到?|添加到?|放到|放进|放入|收进|加入)"
    src = r"(?:收藏|点赞|点过赞|喜欢)(?:(?:和|与|、)(?:收藏|点赞|喜欢))?"
    subject = rf"(?:我|今天|今日|在|抖音|上|的)*{src}(?:过|了|的|这些|视频|作品)*"
    command = rf"(?:请|麻烦|帮我|请帮我)*(?:把|将)?(?:{subject}{action}(?:我的)?灵感库|{action}{subject}(?:到灵感库)?)"
    if not re.fullmatch(command + r"[。！!]?", question) or not any(day in question for day in ("今天", "今日")):
        return []
    return [s for s, word in SOURCES.items() if word in question or (s == "likes" and ("喜欢" in question or "点过赞" in question))]


def read_intent(question):
    if "抖音" not in question or not any(day in question for day in ("今天", "今日")):
        return []
    if not re.search(r"查看|看看|列出|哪些|多少|查询|列一下|看一下|告诉我", question):
        return []
    return [s for s, word in SOURCES.items() if word in question or (s == "likes" and "喜欢" in question)]


def required_sources(question):
    return import_intent(question) or read_intent(question)


def asks_cli_info(question):
    if not re.search(r"抖音.{0,8}cli|douyin[- ](?:open[- ])?cli", question, re.I):
        return False
    return bool(re.search(r"能力|功能|权限|状态|连上|连好|过期|授权了吗|能做|能干|(?:能|可以).*?(?:什么|哪些)", question))


def tool_sources(tool):
    sources = tool.get("sources")
    if tool.get("action") not in ("douyin_list_today", "douyin_import_today"):
        return []
    if not isinstance(sources, list) or not sources or not all(isinstance(s, str) and s in SOURCES for s in sources):
        return []
    return list(dict.fromkeys(sources))


def task_prompt(tool):
    sources = tool_sources(tool)
    if not sources:
        return None
    subject = "今天抖音" + "和".join(SOURCES[s] for s in sources)
    return "把" + subject + "的视频导入灵感库" if tool["action"] == "douyin_import_today" else "查看" + subject


def selected_records(indices, records):
    if indices == "all":
        return records
    if not isinstance(indices, list) or not all(type(i) is int and 1 <= i <= len(records) for i in indices):
        return []
    return [records[i - 1] for i in dict.fromkeys(indices)]


async def run_chat_tool(turn):
    tool = turn["douyin_tool"]
    sources = tool["sources"]
    start, end = turn["douyin_window"]
    if tool["action"] == "douyin_import_today":
        return await import_today(sources, start, end)
    if tool["action"] == "douyin_import_listed":
        added = 0
        with db.connect(write=True) as conn:
            for record in tool["records"]:
                key = record["id"]
                post = platforms.Content("douyin", key, f"https://www.douyin.com/video/{key}",
                                         record["title"], record["author"], "video", description=record["title"])
                added += store_posts(conn, {key: post}, record["source"])
        return f"已检查所选的 {len(tool['records'])} 条记录，新增入库 {added} 条。"
    lines, records = [], []
    for src in sources:
        posts = await collect(src, start, end)
        lines.append(f"抖音{SOURCES[src]}共 {len(posts)} 条。")
        for key, post in list(posts.items())[:30]:
            records.append({"source":src, "id":key, "title":post.title, "author":post.author})
            lines.append(f"{len(records)}. {post.title}")
        if len(posts) > 30:
            lines.append("以上列出前 30 条。")
    turn["douyin_records"] = records
    return "\n".join(lines)


async def today_result(question, sources, start=None, end=None):
    if import_intent(question):
        return await import_today(sources, start, end)
    lines = []
    for src in sources:
        posts = await collect(src, midnight() if start is None else start, time.time() if end is None else end)
        lines.append(f"抖音{SOURCES[src]}共 {len(posts)} 条。")
        lines.extend(f"· {post.title}" for post in list(posts.values())[:30])
        if len(posts) > 30:
            lines.append("以上列出前 30 条。")
    return "\n".join(lines)


async def import_today(sources, start=None, end=None):
    total = added = 0
    for src in sources:
        posts = await collect(src, midnight() if start is None else start, time.time() if end is None else end)
        with db.connect(write=True) as connection:
            added += store_posts(connection, posts, src)
        total += len(posts)
    return f"已检查今天的抖音记录 {total} 条，新增入库 {added} 条。"
