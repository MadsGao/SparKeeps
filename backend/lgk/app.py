import asyncio
import fcntl
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import douyin_sync, cloud_host, routines, douyin_cli, components, article_video, agents, api, cli_bridge, cli_pairing, covers, db, image_text, jobs, library, metrics, platforms, releases, speech, video_downloads, work_ai, work_chat

os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(db.DATA / "browser-engines"))
os.environ.setdefault("HF_HOME", str(db.DATA / "hf"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

ASSETS = db.ROOT / "prototype"


async def browser_login(job_id, payload):
    result = await platforms.login(job_id, payload)
    platform, role = payload["platform"], payload["role"]
    jobs.resume_account(platform, role)
    if role == "owner":
        for days in (7, 30):
            jobs.submit("metrics", {"platform": platform, "days": days, "summary_only": days == 7}, f"metrics:{platform}:{days}")
    return result


def schedule():
    library.schedule()
    metrics.schedule()


def worker_pool(stop=None):
    def worker(handlers, schedule=None):
        return jobs.work(handlers, schedule, stop=stop)

    return [
        asyncio.create_task(douyin_sync.watch(stop)),
        asyncio.create_task(worker({
            "monitor": library.monitor, "monitor_detail": library.monitor_detail, "brief": library.brief,
            "gallery": covers.gallery, "analyze": library.analyze,
            "selection": library.selected_analysis, "metrics": metrics.refresh, "local": speech.local,
        }, schedule)),
        asyncio.create_task(worker({"iris_routine": routines.execute, "douyin_routine": douyin_cli.daily})),
        *(asyncio.create_task(worker({"submit": library.resolve_job})) for _ in range(2)),
        *(asyncio.create_task(worker({"process": library.process})) for _ in range(2)),
        asyncio.create_task(worker({"cover": covers.fetch})),
        *(asyncio.create_task(worker({"video": library.video})) for _ in range(3)),
        asyncio.create_task(worker({"image_text": image_text.recognize, "article_video": article_video.transcribe})),
        *(asyncio.create_task(worker({"work_document": work_ai.generate})) for _ in range(3)),
        asyncio.create_task(worker({"work_chat": work_chat.answer})),
        asyncio.create_task(worker({
            "login": browser_login, "youtube_login": metrics.youtube_login,
        })),
        asyncio.create_task(worker({"install": speech.install, "component": components.install})),
    ]


async def profile_workers():
    # Each pool inherits one immutable profile context. Never rebind a running
    # handler to the next login. Stale to_thread callbacks fail in db.connect.
    while True:
        profile = cloud_host.active
        if profile is None:
            await asyncio.sleep(0.5)
            continue
        token = cloud_host.current.set(profile)
        pool = []
        stop = asyncio.Event()
        try:
            await asyncio.to_thread(jobs.reset_interrupted)
            await asyncio.to_thread(components.resume_ready)
            await asyncio.to_thread(speech.resume_ready)
            pool = worker_pool(stop)
            while profile is cloud_host.active and all(not task.done() for task in pool):
                await asyncio.sleep(0.5)
        except Exception as error:
            if profile is cloud_host.active:
                logging.getLogger(__name__).error("Account queue recovery failed (%s)", type(error).__name__)
                await asyncio.sleep(5)
        finally:
            # Cancelling an await does not stop a thread or child process.
            # During account changes drain the existing handlers before
            # allowing any subsequent generation to recover this database.
            stop.set()
            if asyncio.current_task().cancelling():  # service shutdown only
                for task in pool:
                    task.cancel()
            await asyncio.gather(*pool, return_exceptions=True)
            cloud_host.current.reset(token)


@asynccontextmanager
async def lifespan(app):
    db.DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (db.DATA / "service.lock").open("a") as lock:
        # A quitting desktop backend can release its listening socket before
        # it has finished shutting down its workers and released the data lock.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (8 if os.environ.get("LGK_DESKTOP_BUILD") else 0)
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if loop.time() >= deadline:
                    raise
                await asyncio.sleep(0.1)
        db.initialize()
        library.recover_links()
        platforms.clean_interrupted()
        jobs.reset_interrupted()
        await asyncio.to_thread(video_downloads.reclaim_removed)
        await asyncio.to_thread(components.resume_ready)
        await asyncio.to_thread(speech.resume_ready)
        async with agents.server.session_manager.run():
            tasks = worker_pool()
            tasks.append(asyncio.create_task(routines.tick()))
            tasks.append(asyncio.create_task(profile_workers()))
            await asyncio.to_thread(cloud_host.restore)
            tasks.append(asyncio.create_task(cloud_host.pump()))
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(api.router)
app.include_router(cli_bridge.router)
app.include_router(cli_pairing.router)
app.include_router(cloud_host.router)
app.include_router(routines.router)
app.include_router(douyin_cli.router)
app.include_router(douyin_sync.router)
mcp_app = agents.server.streamable_http_app()


@app.middleware("http")
async def local_access(request: Request, call_next):
    host = request.headers.get("host", "")
    if host.rsplit(":", 1)[0] not in {"localhost", "127.0.0.1", "testserver"}:
        return JSONResponse({"detail": "灵感库仅接受本机访问。"}, 403)
    origin = request.headers.get("origin")
    if origin and origin != f"http://{host}":
        return JSONResponse({"detail": "禁止跨站访问。"}, 403)
    path = request.url.path
    if path.startswith("/api/v1/") and path != "/api/v1/session" and not api.session_ok(request):
        return JSONResponse({"detail": "请先打开灵感库面板并登录。"}, 401)
    if path.startswith("/api/v1/") and path != "/api/v1/session":
        # Pin database access to this request. Scheduled local jobs never inherit
        # the global account, and an old tab cannot save into a new profile.
        profile = cloud_host.active
        scope = request.headers.get("x-sparkeeps-profile")
        if (scope is not None or request.method != "GET") and (scope or "") != cloud_host.scope():
            return JSONResponse({"detail": "账户已切换，请刷新页面。", "code": "PROFILE_CHANGED"}, 409)
        token = cloud_host.current.set(profile)
        try:
            if request.method not in ("GET","HEAD") and not path.startswith("/api/v1/desktop/"):
                try:
                    with jobs.transaction():
                        response = await call_next(request)
                except HTTPException as error:
                    return JSONResponse({"detail":error.detail},error.status_code)
            else:
                response = await call_next(request)
        finally:
            cloud_host.current.reset(token)
        if request.method == "GET" and scope is not None and scope != cloud_host.scope():
            return JSONResponse({"detail": "账户已切换，请刷新页面。", "code": "PROFILE_CHANGED"}, 409)
        response.headers["Cache-Control"] = "no-store"
    else:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(RequestValidationError)
def invalid_request(request, exc):
    return JSONResponse({"detail": "请检查所填写的内容。"}, 422)


@app.exception_handler(jobs.JobError)
def job_error(request, exc):
    return JSONResponse({"detail": exc.message, "code": exc.code}, 404 if exc.code == "NOT_FOUND" else 422)


@app.get("/healthz")
def health():
    return {"service": "lingganku", "ok": True, "build": os.environ.get("LGK_DESKTOP_BUILD")}


app.add_api_route("/release-notes", releases.release_notes, methods=["GET"])


@app.get("/agent/setup.md", response_class=PlainTextResponse)
def agent_setup(request: Request):
    return f"""# 灵感库 MCP
在同一台 Mac 连接 {request.base_url}mcp，使用 Streamable HTTP。
请求头 Authorization 设为 Bearer 加上用户交付的专属令牌。
先调用 lgk_ping。用户私信分享作品时，提取作品链接调用 submit_content。
只传 url 即可保存。视频按自动转写设置处理，平台拒绝访问时停止。读取文稿还需读取资料权限。
可以使用 get_job_status 查询解析、转写与分析是否完成。
只投递用户指定会话中的分享链接，备注可选。
"""


@app.get("/")
def index():
    path = ASSETS / "index.html"
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


for directory in ("assets", "css", "js"):
    app.mount("/" + directory, StaticFiles(directory=ASSETS / directory), name=directory)


class Application:
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/mcp":
            headers = dict(scope["headers"])
            token = headers.get(b"authorization", b"").decode("latin1")
            bearer = token.removeprefix("Bearer ")
            if bearer == token or not agents.find(bearer):
                response = JSONResponse({"error": "Agent 令牌无效或已吊销。"}, 401,
                                        headers={"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
            await mcp_app(scope, receive, send)
            return
        await app(scope, receive, send)


application = Application()
