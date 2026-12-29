import asyncio
import hashlib
import hmac
import io
import json
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile

import keyring
from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import components, article_video, agents, covers, db, model_cli, iris_search, iris_turn, jobs, library, llm, markdown_export, metrics, work_reports, platforms, reading, speech, work_ai, video_downloads

from . import video_settings

router = APIRouter(prefix="/api/v1")
SESSION = "lgk_session"


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def signature(secret, value):
    return hmac.new(bytes.fromhex(secret), value.encode(), hashlib.sha256).hexdigest()


def session_ok(request):
    auth = db.setting("auth")
    value, _, signed = request.cookies.get(SESSION, "").partition(".")
    if not auth or not value.isdigit() or len(value) != 10:
        return False
    return int(value) > time.time() and hmac.compare_digest(signed, signature(auth["secret"], value))


class Password(BaseModel):
    password: str = Field(min_length=8, max_length=160)


@router.get("/session")
def session(request: Request):
    from . import cloud_host
    authenticated = session_ok(request)
    return {"configured": bool(db.setting("auth")), "authenticated": authenticated,
            "profile": cloud_host.scope() if authenticated else ""}


@router.post("/session")
def login(body: Password, response: Response):
    with db.connect(write=True) as connection:
        row = connection.execute("SELECT value FROM settings WHERE key='auth'").fetchone()
        if row:
            auth = json.loads(row["value"])
            if not hmac.compare_digest(auth["password"], password_hash(body.password, auth["salt"])):
                raise HTTPException(401, "本机口令不正确。")
        else:
            salt = secrets.token_hex(16)
            auth = {"salt": salt, "password": password_hash(body.password, salt), "secret": secrets.token_hex(32)}
            db.set_value(connection, "auth", auth)
    from . import cli_pairing
    cli_pairing.invalidate()
    age = 30 * 86400
    expiration = str(int(time.time()) + age)
    response.set_cookie(SESSION, expiration + "." + signature(auth["secret"], expiration),
                        httponly=True, samesite="strict", max_age=age)
    return {"authenticated": True}


class Submit(BaseModel):
    url: str = Field(max_length=4096)
    note: str | None = Field(default=None, max_length=500)


@router.post("/contents", status_code=202)
def submit(body: Submit):
    receipt = library.submit_url(body.url, note=body.note)
    return library.submission(receipt)


@router.get("/contents")
def contents(view: Literal["all", "today", "assets", "saved", "collected", "read", "ignored"] = "all",
             source: Literal["all", "share", "monitor", "manual"] = "all",
             offset: int = Query(0, ge=0), q: str = Query("", max_length=120)):
    return library.list_contents(view, source, offset=offset, query=q.strip())


@router.get("/overview/library")
def overview_library():
    return {
        "saved": library.overview_saved(),
        "recent": library.list_contents("saved", limit=12),
        "ideas": library.ideas(kind="idea"),
        "creatorCount": db.one("SELECT count(*) AS count FROM creators")["count"],
    }


@router.get("/reading/counts")
def reading_counts():
    return library.reading_counts()


@router.get("/contents/{content_id}")
def detail(content_id: str):
    return library.full(content_id)


@router.post("/contents/{content_id}/clips/{index}/transcribe")
def transcribe_article_video(content_id: str, index: int):
    key = article_video.clip_key(content_id, article_video.clip(content_id, index))
    with db.connect(write=True) as connection:
        row = connection.execute("SELECT id FROM jobs WHERE dedupe=? AND state='done'", (key,)).fetchone()
        job_id = row["id"] if row else jobs.enqueue(connection, "article_video", {"id": content_id, "index": index, "key": key}, key)
    return {"job_id": job_id}


@router.post("/contents/{content_id}/image-text", status_code=202)
def recognize_image_text(content_id: str):
    content = library.get(content_id)
    if content["kind"] != "image" or not json.loads(content["images"]):
        raise HTTPException(422, "这条作品暂无可识别的图片。")
    return {"job_id": jobs.submit("image_text", {"id": content_id}, f"image_text:{content_id}")}


@router.get("/contents/{content_id}/media")
def media(content_id: str):
    class VideoResponse(FileResponse):
        async def __call__(self, scope, receive, send):
            with video_downloads.lease(content_id):
                if not video_downloads.cached(library.get(content_id)):
                    raise HTTPException(404, "本地视频暂不可用。")
                video_downloads.watched(content_id)
                await super().__call__(scope, receive, send)

    file = video_downloads.cached(library.get(content_id))
    if not file:
        raise HTTPException(404, "本地视频暂不可用。")
    return VideoResponse(file, media_type="video/mp4")


@router.get("/contents/{content_id}/cover")
def content_cover(content_id: str):
    library.get(content_id)
    cover = covers.local_cover(content_id)
    if not cover:
        raise HTTPException(404, "本地封面暂不可用。")
    path, mime = cover
    return FileResponse(path, media_type=mime)


@router.get("/gallery/{key}")
def gallery_image(key: str):
    if len(key) == 64 and all(c in "0123456789abcdef" for c in key):
        if image := covers.local_image("gallery", key):
            return FileResponse(image[0], media_type=image[1])
    raise HTTPException(404, "图片暂不可用。")


@router.get("/avatars/{key}")
def author_avatar(key: str):
    if len(key) == 64 and all(c in "0123456789abcdef" for c in key):
        if image := covers.local_image("avatars", key):
            path, mime = image
            return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=86400"})
    raise HTTPException(404, "本地头像暂不可用。")


class ContentUpdate(BaseModel):
    favorite: bool | None = None
    ignored: bool | None = None
    restore: bool = False


@router.patch("/contents/{content_id}")
def update_content(content_id: str, body: ContentUpdate):
    library.get(content_id)
    with db.connect(write=True) as connection:
        library.mark(connection, content_id, body.favorite, body.ignored)
        if body.restore:
            reading.restore(connection, content_id)
        row = connection.execute("SELECT * FROM contents WHERE id=?", (content_id,)).fetchone()
    return {"ok": True, "favorite": bool(row["favorite"]), "reading": reading.state(row)}


def _delete_material(connection, content_id):
    # A pending suggestion cannot be decided without its source. Keep completed
    # decisions queryable by their agent, without retaining the removed material.
    related = "(content_id=? OR analysis_id IN (SELECT id FROM analyses WHERE content_id=?))"
    keys = (content_id, content_id)
    connection.execute(f"DELETE FROM approvals WHERE state='pending' AND {related}", keys)
    connection.execute(f"UPDATE approvals SET content_id=NULL, analysis_id=NULL WHERE {related}", keys)
    connection.execute("DELETE FROM search_index WHERE content_id=?", (content_id,))
    connection.execute("DELETE FROM contents WHERE id=?", (content_id,))


@router.delete("/contents/{content_id}")
def delete_article(content_id: str, undo: bool = False):
    from . import material_recovery

    with db.connect(write=True) as connection:
        row = connection.execute("SELECT * FROM contents WHERE id=?", (content_id,)).fetchone()
        if not row or (row["kind"] != "video" and not row["article"]) or (row["creator_id"] and row["subscription_verified"]):
            raise HTTPException(404, "找不到这条作品。")
        snapshot = material_recovery.capture(connection, row) if undo else None
        _delete_material(connection, content_id)
        if snapshot:
            token = connection.execute(
                "SELECT token FROM local_recovery WHERE json_extract(content,'$.id')=? ORDER BY rowid DESC LIMIT 1",
                (content_id,),
            ).fetchone()[0]
            connection.execute("UPDATE local_recovery SET content=?,sources=? WHERE token=?", (*snapshot, token))
    video_downloads.reclaim_removed(content_id)
    return {"ok": True, "undo": token} if undo else {"ok": True}


@router.post("/library/recover/{token}")
def recover_work(token: str):
    from . import material_recovery

    with db.connect(write=True) as connection:
        return material_recovery.restore(connection, token)


@router.delete("/subscriptions/posts/{content_id}")
def delete_subscription_post(content_id: str):
    with db.connect(write=True) as connection:
        row = connection.execute("SELECT platform,external_id FROM contents WHERE id=? AND creator_id IS NOT NULL AND subscription_verified=1", (content_id,)).fetchone()
        if not row:
            raise HTTPException(404, "找不到这条订阅帖子。")
        connection.execute("INSERT OR IGNORE INTO deleted_subscription_posts(platform,external_id,deleted_at) VALUES (?,?,?)", (row["platform"],row["external_id"],time.time()))
        _delete_material(connection, content_id)
    video_downloads.reclaim_removed(content_id)
    return {"ok": True}


@router.post("/contents/{content_id}/reading")
def save_reading(content_id: str, body: reading.Checkpoint):
    return reading.save(content_id, body)


class ReaderLanguage(BaseModel):
    bilingual: bool


@router.put("/contents/{content_id}/reading")
def save_reader_language(content_id: str, body: ReaderLanguage):
    library.get(content_id)
    with db.connect(write=True) as connection:
        db.set_value(connection, "reader_language:" + content_id, body.bilingual)
    return body


class ReadingSetting(BaseModel):
    percent: Literal[50, 70, 90]


@router.get("/settings/reading")
def reading_setting():
    return {"percent": reading.threshold()}


@router.put("/settings/reading")
def save_reading_setting(body: ReadingSetting):
    with db.connect(write=True) as connection:
        db.set_value(connection, "read_threshold", body.percent)
    return body


@router.post("/contents/{content_id}/transcribe", status_code=202)
def process(content_id: str):
    library.get(content_id)
    with db.connect(write=True) as connection:
        active = connection.execute("""SELECT id,state FROM jobs WHERE dedupe=?
            AND state IN ('queued','running','waiting')""", ("process:" + content_id,)).fetchone()
        if active:
            return {"job_id": active["id"], "state": active["state"], "reused": True}
        return {"job_id": library.enqueue_content(connection, "process", content_id, manual=True),
                "state": "queued", "reused": False}


@router.post("/contents/{content_id}/video", status_code=202)
def video(content_id: str):
    library.get(content_id)
    with db.connect(write=True) as connection:
        video_downloads.enqueue(connection, content_id)
    return video_downloads.status(content_id)


@router.get("/video-downloads")
def downloads():
    return video_downloads.status()


@router.get("/contents/{content_id}/video")
def video_status(content_id: str):
    return video_downloads.status(content_id)


@router.delete("/contents/{content_id}/video")
def cancel_video(content_id: str):
    video_downloads.cancel(content_id)
    return video_downloads.status(content_id)


@router.post("/contents/{content_id}/video/watched")
def watched(content_id: str, finished: bool = False, active: bool = False):
    library.get(content_id)
    video_downloads.watched(content_id, finished, active)
    return {"ok": True}


@router.get("/videos/cache")
def video_cache():
    return video_downloads.usage()


@router.post("/videos/cache/clear")
def clear_video_cache():
    return video_downloads.usage(clear=True)


class SelectedText(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/contents/{content_id}/analyze-selection", status_code=202)
def analyze_selection(content_id: str, body: SelectedText):
    library.get(content_id)
    return {"job_id": jobs.submit("selection", {"id": content_id, "text": body.text})}


class WorkDocument(BaseModel):
    edition_version: str | None = None
    version: str | None = None
    binding: str | None = None
    task: Literal["overview", "edited", "translation", "edited_zh"]
    refresh: bool = False
    default_api: bool = False


@router.post("/contents/{content_id}/work-ai", status_code=202)
def generate_work_document(content_id: str, body: WorkDocument):
    with db.connect(write=True) as connection:
        kind, blocks = work_ai.current_source(content_id, connection)
        if body.task in ("edited", "overview") and body.version is not None and body.version != work_ai.version_of(kind, blocks):
            raise HTTPException(409, "本机原稿已变化，请重新打开作品。")
        if body.task in ("translation", "edited_zh"):
            try:
                bound = work_ai.verify_translation(connection, content_id, kind, blocks, body.task, body.binding)
            except jobs.JobError as exc:
                raise HTTPException(409, exc.message) from exc
            if (bound or body.version is not None) and body.version != work_ai.version_of(kind, blocks):
                raise HTTPException(409, "本机原文版本已变化，请重新打开作品。")
            if body.task == "edited_zh" and not bound and body.edition_version is not None:
                row = connection.execute(
                    "SELECT body FROM work_ai_documents WHERE content_id=? AND version=? AND kind='edited'",
                    (content_id, body.version)).fetchone()
                if not row or work_ai.version_of("edited", json.loads(row[0])) != body.edition_version:
                    raise HTTPException(409, "整理稿已变化，请重新打开作品。")
            if bound:
                body.refresh = False
        if not blocks or not work_ai.supports_document(kind, body.task):
            raise HTTPException(409, "请先准备作品原文。")
        return {"job_id": work_ai.enqueue_document(connection, content_id, kind, blocks, body.task, body.refresh, body.default_api, body.binding, body.edition_version)}


class AutoDocuments(BaseModel):
    edited: bool = Field(strict=True)
    overview: bool = Field(strict=True)
    translation: bool = Field(strict=True)


@router.get("/settings/auto-documents")
def auto_documents():
    saved = db.setting("auto_documents", {})
    return {key: bool(saved.get(key)) for key in AutoDocuments.model_fields}


@router.put("/settings/auto-documents")
def set_auto_documents(body: AutoDocuments):
    flags = body.model_dump()
    with db.connect(write=True) as connection:
        previous = video_downloads.setting(connection, "auto_documents", {})
        now = time.time()
        db.set_value(connection, "auto_documents", {
            key: (previous.get(key) or now) if enabled else 0 for key, enabled in flags.items()
        })
    return flags


class EngineTest(BaseModel):
    model: str = Field(default="", max_length=200)


@router.post("/settings/engines/{engine}/test")
async def test_engine(engine: Literal["codex", "claude", "grok"], body: EngineTest):
    model, _ = await model_cli.complete(db.uid(), engine, body.model.strip() or None, "回复 OK", lambda _: None)
    return {"ok": True, "model": model, "ready": True}


@router.get("/settings/engines")
@router.get("/iris/engines")
def iris_engines():
    return model_cli.engines()


@router.get("/settings/engines/{engine}/models")
@router.get("/iris/engines/{engine}/models")
async def iris_models(engine: Literal["codex", "claude", "grok"]):
    return {"models": await model_cli.models(engine)}


@router.post("/contents/{content_id}/work-chat/{job_id}/cancel")
async def stop_work_chat(content_id: str, job_id: str):
    return stop_chat_job("id", content_id, job_id)


def stop_chat_job(key, identity, job_id):
    with db.connect(write=True) as connection:
        row = connection.execute("""UPDATE jobs SET state='failed',error_code='CANCELLED',error='已停止回复'
            WHERE id=? AND kind='work_chat' AND json_extract(payload,?)=?
            AND state IN ('queued','running','waiting') AND NOT EXISTS (SELECT 1 FROM work_ai_turns WHERE id=?)
            RETURNING id""", (job_id, "$." + key, identity, job_id)).fetchone()
    if row:
        iris_turn.stop(job_id)
    return {"stopped": bool(row)}


class WorkQuestion(BaseModel):
    engine: Literal["codex", "claude", "grok"] | None = None
    model: str | None = Field(default=None, max_length=160, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]*$")
    question: str = Field(min_length=1, max_length=2000)
    selection: str | None = Field(default=None, max_length=2000)


class IrisProfile(BaseModel):
    name: str = Field(default="Iris", min_length=1, max_length=24)
    shape: Literal["std", "box", "wisp", "tall"] = "std"
    prop: Literal["", "crown", "sprout", "glasses", "hat", "phones", "cap"] = ""
    color: str = Field(default="#e989ab", pattern=r"^#[0-9a-fA-F]{6}$")
    size: Literal["s", "m", "l"] = "m"


@router.get("/iris/profile")
def iris_profile():
    return db.setting("iris_profile", IrisProfile().model_dump())


@router.put("/iris/profile")
def update_iris_profile(body: IrisProfile):
    value = body.model_dump()
    value["name"] = value["name"].strip()
    if not value["name"]:
        raise HTTPException(422, "请输入助理名字。")
    with db.connect(write=True) as connection:
        db.set_value(connection, "iris_profile", value)
    return value


class IrisMessage(WorkQuestion):
    use_settings: bool = False
    content_id: str | None = None
    request_id: str = Field(pattern=r"^[0-9a-f-]{32,36}$")
    selection_time: float | None = Field(default=None, ge=0)


@router.get("/iris/passages/{ref}")
def iris_passage(ref: str, offset: int = Query(0, ge=0)):
    hit = iris_search.read(ref, offset)
    if not hit:
        raise HTTPException(404, "这段资料已更新或移除。")
    return hit[0]


@router.get("/iris/chats")
def iris_chats():
    return db.rows("SELECT * FROM iris_chats WHERE id NOT LIKE 'routine-%' ORDER BY updated DESC,id")


@router.get("/iris/chats/{chat_id}")
def iris_chat(chat_id: str):
    if not db.one("SELECT 1 FROM iris_chats WHERE id=?", (chat_id,)):
        raise HTTPException(404, "找不到这段对话。")
    return work_ai.conversation(chat_id=chat_id)


@router.post("/iris/chats/{chat_id}/messages", status_code=202)
def send_iris_message(chat_id: str, body: IrisMessage):
    question = body.question.strip()
    if not question or not chat_id or len(chat_id) > 90:
        raise HTTPException(422, "请输入问题。")
    if body.content_id:
        library.get(body.content_id)
    with db.connect(write=True) as connection:
        existing = connection.execute("""SELECT id FROM jobs WHERE kind='work_chat'
            AND json_extract(payload,'$.chat_id')=? AND json_extract(payload,'$.request_id')=?""",
            (chat_id, body.request_id)).fetchone()
        if existing:
            return {"job_id": existing["id"]}
        active = connection.execute("""SELECT 1 FROM jobs WHERE kind='work_chat'
            AND json_extract(payload,'$.chat_id')=? AND state IN ('queued','running','waiting')""", (chat_id,)).fetchone()
        if active:
            raise HTTPException(409, "当前对话仍在回复。")
        connection.execute("""INSERT INTO iris_chats VALUES(?,?,?) ON CONFLICT(id)
            DO UPDATE SET updated=excluded.updated""", (chat_id, question[:48], time.time()))
        payload = {**body.model_dump(exclude={"content_id"}), "question": question, "id": body.content_id,
                   "chat_id": chat_id, "assistant_name": iris_profile()["name"]}
        if body.use_settings:
            config = llm.configuration()
            choice = llm.routes(config)["iris"]
            source = choice["source"]
            payload["model"] = choice.get("model") or None
            if source in model_cli.NAMES:
                payload["engine"] = source
            else:
                payload["model"] = payload["model"] or config.get("model")
                payload["engine"] = "api" if config.get("base") and payload["model"] else None
        return {"job_id": jobs.enqueue(connection, "work_chat", payload, "iris:" + chat_id)}


@router.post("/iris/chats/{chat_id}/jobs/{job_id}/cancel")
async def cancel_iris_message(chat_id: str, job_id: str):
    return stop_chat_job("chat_id", chat_id, job_id)


@router.post("/contents/{content_id}/work-chat", status_code=202)
def ask_about_work(content_id: str, body: WorkQuestion):
    library.get(content_id)
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "请输入问题。")
    with db.connect(write=True) as connection:
        dedupe = f"work_chat:{content_id}"
        chat_id = "work-" + content_id
        active = connection.execute("""SELECT payload FROM jobs WHERE kind='work_chat'
            AND json_extract(payload,'$.chat_id')=? AND state IN ('queued','running','waiting')""", (chat_id,)
        ).fetchone()
        payload = {"id": content_id, "question": question, "selection": body.selection.strip() if body.selection else None}
        if body.engine:
            payload.update(engine=body.engine, model=body.model)
        payload["chat_id"] = chat_id
        connection.execute("""INSERT INTO iris_chats VALUES(?,?,?) ON CONFLICT(id)
            DO UPDATE SET updated=excluded.updated""", (payload["chat_id"], question[:48], time.time()))
        if active and json.loads(active["payload"]) != payload:
            raise HTTPException(409, "当前问题仍在等待回答。")
        return {"job_id": jobs.enqueue(connection, "work_chat", payload, dedupe)}


@router.get("/search")
def search(q: str = "", layer: Literal["author", "ai", "user"] | None = None):
    query = q.strip()[:200]
    return library.search(query, layer) if query else []


@router.get("/subscriptions")
def subscription_feed(creator: str = "", since: int | None = None, snapshot: int | None = None, before: float | None = None,
                      after_id: str = "", limit: int = Query(30, ge=1, le=100)):
    where = "creator_id IS NOT NULL AND subscription_verified=1" + (" AND creator_id=?" if creator else "")
    args = (creator,) if creator else ()
    newest = db.one("SELECT coalesce(max(seq),0) AS n FROM subscription_arrivals")["n"]
    snapshot = newest if snapshot is None else snapshot
    if since is not None:
        where += " AND arrival.seq>? AND arrival.notify=1"
        args += (since,)
    rows = db.rows(f"""WITH cards AS (
        SELECT id,creator_id,subscription_verified,platform,url,title,author,author_avatar,kind,cover,published,discovered,
               favorite,cloud_member,body AS post_body,description AS post_description,json_extract(images,'$[0]') AS preview_image,
               {library.ARTICLE_FIELDS},
               coalesce(CASE WHEN length(published)=10 AND published NOT GLOB '*[^0-9]*' THEN cast(published AS integer) END,
                   unixepoch(CASE WHEN length(published)=8 THEN substr(published,1,4)||'-'||
                   substr(published,5,2)||'-'||substr(published,7,2) ELSE published END),
                   0) AS sort_time,
               (SELECT count(*) FROM ideas WHERE content_id=contents.id AND deleted IS NULL AND kind='idea'
                   AND quote IS NULL AND analysis_id IS NULL AND work_turn_id IS NULL) AS comment_count
        FROM contents LEFT JOIN subscription_arrivals arrival ON arrival.content_id=contents.id
        WHERE {where} AND NOT EXISTS (SELECT 1 FROM hidden_subscription_posts h WHERE h.content_id=contents.id)
        AND coalesce(arrival.seq,0)<=?)
        SELECT * FROM cards WHERE ? IS NULL OR (sort_time,id)<(?,?)
        ORDER BY sort_time DESC,id DESC LIMIT ?""", (*args, snapshot, before, before, after_id, limit+1))
    return {"items": library.feed_cards(rows[:limit]), "more": len(rows)>limit,
            "snapshot": snapshot, "latest": newest}


@router.post("/contents/{content_id}/original")
async def original(content_id: str):
    await library.hydrate_card(content_id)
    return library.full(content_id)


@router.get("/creators")
def creators():
    rows = db.rows(
        """SELECT creators.*,
                  (SELECT author_avatar FROM contents WHERE creator_id=creators.id AND author_avatar IS NOT NULL
                   AND author_avatar != '' ORDER BY discovered DESC LIMIT 1) AS avatar,
                  run.error, coalesce(run.error_code, job.error_code) AS error_code, run.account_key
           FROM creators LEFT JOIN monitor_runs run ON run.id=(
               SELECT r.id FROM monitor_runs r LEFT JOIN jobs j ON j.id=r.id
               WHERE r.creator_id=creators.id AND (r.error IS NULL OR j.state IS NULL OR j.state='failed')
               ORDER BY r.checked DESC, r.rowid DESC LIMIT 1)
           LEFT JOIN jobs job ON job.id=run.id ORDER BY creators.name"""
    )
    now = time.time()
    active_weeks = db.rows(
        """SELECT DISTINCT creator_id, CAST((? - checked) / 604800 AS INTEGER) AS week
           FROM monitor_runs WHERE new_count > 0 AND checked BETWEEN ? AND ?""",
        (now, now - 7 * 604800 + 1, now),
    )
    by_creator = {}
    for week in active_weeks:
        by_creator.setdefault(week["creator_id"], set()).add(week["week"])
    for creator in rows:
        creator["avatar"] = creator["profile_avatar"] or creator["avatar"]
        creator["avatar"] = covers.cached_avatar_url(creator["avatar"]) or creator["avatar"]
        creator["weeks"] = [week in by_creator.get(creator["id"], ()) for week in range(6, -1, -1)]
    return rows


@router.post("/creators")
async def add_creator(body: Submit):
    platform, identity, url = await platforms.creator(body.url.strip())
    with db.connect(write=True) as connection:
        row = connection.execute(
            """INSERT INTO creators(id,platform,external_id,url,name,next_check) VALUES(?,?,?,?,?,?)
               ON CONFLICT(platform,external_id) DO UPDATE SET url=excluded.url RETURNING id""",
            (db.uid(), platform, identity, url, identity, time.time() + 86400),
        ).fetchone()
        return {"id": row["id"], "job_id": library.enqueue_content(connection, "monitor", row["id"], manual=True)}


class CreatorUpdate(BaseModel):
    paused: bool | None = None
    interval_hours: int | None = Field(default=None, ge=6, le=168)


@router.delete("/creators/{creator_id}")
def unsubscribe_creator(creator_id: str):
    with db.connect(write=True) as connection:
        connection.execute("DELETE FROM creators WHERE id=?", (creator_id,))
        jobs.finish_inactive_details(connection)
    return {"ok": True}


@router.patch("/creators/{creator_id}")
def update_creator(creator_id: str, body: CreatorUpdate):
    with db.connect(write=True) as connection:
        row = connection.execute(
            """UPDATE creators SET paused=coalesce(?,paused),interval_hours=coalesce(?,interval_hours)
               WHERE id=? RETURNING id""", (body.paused, body.interval_hours, creator_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "找不到该博主。")
        if body.paused:
            jobs.finish_inactive_details(connection)
    return {"ok": True}


@router.post("/creators/{creator_id}/check", status_code=202)
def check_creator(creator_id: str):
    if not db.one("SELECT id FROM creators WHERE id=?", (creator_id,)):
        raise HTTPException(404, "找不到该博主。")
    return {"job_id": jobs.submit("monitor", {"id": creator_id, "manual": True}, f"monitor:{creator_id}")}


@router.get("/ideas")
def ideas(content_id: str | None = None):
    return library.ideas(content_id)


class IdeaTag(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@router.get("/idea-tags")
def idea_tags():
    return [row["name"] for row in db.rows("SELECT name FROM idea_tag_catalog ORDER BY name")]


@router.post("/idea-tags")
def create_idea_tag(body: IdeaTag):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "请输入标签名称。")
    with db.connect(write=True) as connection:
        connection.execute("INSERT OR IGNORE INTO idea_tag_catalog(name) VALUES (?)", (name,))
    return {"name": name}


def normalize_idea_tags(values):
    tags = list(dict.fromkeys(tag.strip() for tag in values))
    if any(not tag or len(tag) > 40 for tag in tags):
        raise HTTPException(422, "标签名称需为 1 至 40 个字符。")
    return tags


class Idea(BaseModel):
    tags: list[str] = Field(default_factory=list, max_length=32)
    content_id: str | None = None
    text: str = Field(default="", max_length=30000)
    quote: str | None = Field(default=None, max_length=2000)
    anchor: dict | None = None
    analysis_id: str | None = None
    work_turn_id: str | None = None
    kind: Literal["idea", "highlight"] = "idea"


@router.post("/ideas")
def idea(body: Idea):
    if body.content_id:
        library.get(body.content_id)
    tags = normalize_idea_tags(body.tags)
    if body.analysis_id:
        analysis = db.one("SELECT id FROM analyses WHERE id=? AND content_id=?", (body.analysis_id, body.content_id))
        if analysis is None:
            raise HTTPException(404, "找不到可采纳的 AI 分析。")
    if not body.text.strip() and not (body.quote and body.kind == "highlight"):
        raise HTTPException(422, "请写下你的想法。")
    with db.connect(write=True) as connection:
        if body.work_turn_id and not connection.execute("SELECT 1 FROM work_ai_turns WHERE id=? AND content_id IS ?",
                                                        (body.work_turn_id, body.content_id)).fetchone():
            raise HTTPException(404, "找不到可采纳的 Iris 回复。")
        return {"id": library.save_idea(connection, body.content_id, body.text.strip(),
                                      body.quote, body.anchor, body.analysis_id, body.kind, body.work_turn_id, tags)}


class IdeaComment(BaseModel):
    text: str = Field(min_length=1, max_length=30000)


@router.post("/ideas/{idea_id}/comments", status_code=201)
def add_idea_comment(idea_id: str, body: IdeaComment):
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "请写下留言。")
    with db.connect(write=True) as connection:
        if not connection.execute("SELECT 1 FROM ideas WHERE id=? AND deleted IS NULL", (idea_id,)).fetchone():
            raise HTTPException(404, "找不到这条灵感。")
        comment = {"id": db.uid(), "idea_id": idea_id, "text": text, "created": time.time()}
        connection.execute("INSERT INTO idea_comments VALUES (:id,:idea_id,:text,:created)", comment)
    return comment


class IdeaUpdate(BaseModel):
    tags: list[str] | None = Field(default=None, max_length=32)
    starred: bool | None = None
    text: str | None = Field(default=None, max_length=30000)


def reindex_idea(connection, idea):
    if idea["content_id"]:
        library.reindex(connection, idea["content_id"])


@router.patch("/ideas/{idea_id}")
def update_idea(idea_id: str, body: IdeaUpdate):
    tags = normalize_idea_tags(body.tags) if body.tags is not None else None
    with db.connect(write=True) as connection:
        row = connection.execute("SELECT * FROM ideas WHERE id=? AND deleted IS NULL", (idea_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "找不到这条灵感。")
        text = body.text.strip() if body.text is not None else None
        if text == "" and not row["quote"]:
            raise HTTPException(422, "请写下你的想法。")
        connection.execute("""UPDATE ideas SET starred_at=CASE WHEN ?=0 THEN NULL WHEN ?=1 AND starred=0 THEN ?
                              ELSE starred_at END, starred=coalesce(?,starred), text=coalesce(?,text) WHERE id=?""",
                           (body.starred, body.starred, time.time(), body.starred, text, idea_id))
        if tags is not None:
            connection.executemany("INSERT OR IGNORE INTO idea_tag_catalog(name) VALUES (?)", ((tag,) for tag in tags))
            connection.execute("UPDATE ideas SET tags=? WHERE id=?", (db.pack(tags), idea_id))
        if text is not None:
            reindex_idea(connection, row)
    return {"ok": True}


@router.delete("/ideas/{idea_id}")
@router.post("/ideas/{idea_id}/restore")
def change_idea_visibility(idea_id: str, request: Request):
    deleted = time.time() if request.method == "DELETE" else None
    with db.connect(write=True) as connection:
        row = connection.execute("SELECT * FROM ideas WHERE id=?", (idea_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "找不到这条灵感。")
        if (row["deleted"] is None) != (deleted is None):
            connection.execute("UPDATE ideas SET deleted=? WHERE id=?", (deleted, idea_id))
            reindex_idea(connection, row)
    return {"ok": True}


@router.get("/jobs")
def job_list():
    return [jobs.public(row) for row in db.rows("SELECT * FROM jobs ORDER BY created DESC LIMIT 50")]


# Only expose display fields. Payloads and results can contain private text and credentials.
_TASK_FIELDS = """
    SELECT j.id,j.kind,j.state,j.step,j.created,j.attempts,j.error_code,j.error,j.wait_account,
           CASE WHEN j.kind='process' THEN j.first_error END first_error,
           CASE WHEN j.kind='process' AND j.state='done' THEN json_extract(j.result,'$.transcript_outcome')
                WHEN j.kind='process' AND j.state='failed' AND j.error_code='NO_SPEECH'
                THEN CASE WHEN instr(j.error,'静音')>0 THEN 'NO_SPEECH' ELSE 'UNCLEAR_SPEECH' END END outcome,
           coalesce(c.title,author.name) title,c.url,c.id content_id,c.favorite,
           coalesce(c.platform,author.platform,json_extract(j.payload,'$.platform')) platform,
           json_extract(j.payload,'$.group') IN ('capture','driver') capture,
           json_extract(j.payload,'$.manual') manual,
           json_extract(j.payload,'$.bytes') downloaded,json_extract(j.payload,'$.total') total,
           CASE WHEN j.kind='install' THEN json_extract(j.payload,'$.model') END model
      FROM jobs j
      LEFT JOIN contents c ON c.id=json_extract(j.payload,'$.id')
      LEFT JOIN creators author ON j.kind='monitor' AND author.id=json_extract(j.payload,'$.id')
"""
_LATEST_TASK = """
    NOT EXISTS (SELECT 1 FROM jobs n WHERE n.dedupe=j.dedupe
                AND (n.created,n.rowid)>(j.created,j.rowid))
"""
_CANCEL_QUEUE = {"video", "process", "cover", "analyze", "monitor", "metrics", "component", "install",
                 "gallery", "image_text", "brief", "submit", "work_document"}


@router.get("/jobs/active")
def active_jobs():
    rows = db.rows(_TASK_FIELDS + f"""
        WHERE j.state IN ('queued','running') OR (
          j.state IN ('waiting','failed') AND coalesce(j.error_code,'') NOT IN ('CANCELLED','REMOVED')
          AND (j.kind!='process' OR coalesce(j.error_code,'')!='NO_SPEECH')
          AND (
            (c.id IS NOT NULL AND j.kind IN ('submit','process','cover','video')
             AND j.dedupe NOT LIKE 'avatar:%' AND (j.kind!='submit' OR c.link_pending=1))
            OR (j.state='waiting' AND (j.error_code IN ('COMPONENT_CAPTURE','COMPONENT_DRIVER','COMPONENT_CAPTURE_DAMAGED','ASR_NOT_CONFIGURED','MODEL_CONFIRM','PROFILE_INTERRUPTED')
                OR j.wait_account IS NOT NULL) AND (j.kind!='submit' OR EXISTS(
                SELECT 1 FROM submissions WHERE job_id=j.id)))
            OR (j.created>=? AND j.kind IN ('component','install','analyze','work_document','local','image_text','brief'))
          ) AND {_LATEST_TASK})
        ORDER BY (j.state='running') DESC,(j.state='queued') DESC,j.created DESC,j.rowid DESC""",
        (time.time() - 86400,))
    for row in rows:
        row["can_cancel"] = row["state"] == "queued" and row["kind"] in _CANCEL_QUEUE
    return rows


@router.get("/jobs/recent")
def recent_jobs():
    rows = db.rows(_TASK_FIELDS + f"""
        WHERE (j.state='done' OR (j.kind='process' AND j.state='failed' AND j.error_code='NO_SPEECH'))
          AND j.kind NOT IN ('cover','gallery','monitor_detail')
          AND json_extract(j.result,'$.skipped') IS NULL
          AND (j.kind NOT IN ('submit','process','video','analyze','work_document') OR c.id IS NOT NULL)
          AND {_LATEST_TASK}
        ORDER BY j.created DESC,j.rowid DESC LIMIT 20""")
    for row in rows:
        if row["outcome"]:
            row.update(state="done", error_code=None, error=None)
    return rows


@router.post("/jobs/{job_id}/cancel-queued")
def cancel_queued_job(job_id: str):
    with db.connect(write=True) as connection:
        job = connection.execute("SELECT kind FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not job or job["kind"] not in _CANCEL_QUEUE:
            raise HTTPException(409, "该任务无法在这里取消。")
        changed = connection.execute("""UPDATE jobs SET state='failed',error_code='CANCELLED',
            error='已取消',step=NULL,wait_account=NULL WHERE id=? AND state='queued'""", (job_id,))
        if not changed.rowcount:
            raise HTTPException(409, "任务已离开队列，请查看最新状态。")
    return {"ok": True}


@router.post("/desktop/prepare-restart")
async def prepare_desktop_restart():
    return await jobs.drain()


@router.post("/desktop/cancel-restart")
def cancel_desktop_restart(ticket: str):
    return {"cancelled": jobs.cancel_desktop_restart(ticket)}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str):
    row = library.receipt_job(job_id) or db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row:
        raise HTTPException(404, "找不到任务。")
    return library.receipt_status(job_id, row)


@router.post("/jobs/{job_id}/retry")
def job_retry(job_id: str, confirm_model: bool = False):
    row = library.receipt_job(job_id) or db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row or row["state"] not in {"waiting", "failed"}:
        raise HTTPException(409, "此任务当前不能重试。")
    if row["kind"] == "install":
        return enqueue_model_install(**json.loads(row["payload"]))
    if row["kind"] == "component":
        return install_component(json.loads(row["payload"])["group"])
    if row["kind"] == "video":
        cid = json.loads(row["payload"])["id"]
        if not db.one("SELECT 1 FROM contents WHERE id=?", (cid,)):
            raise HTTPException(409, "原作品已删除。")
        return video(cid)
    if row["kind"] == "process":
        payload = json.loads(row["payload"])
        cid = payload["id"]
        with db.connect(write=True, enqueue=True) as connection:
            if not connection.execute("SELECT 1 FROM contents WHERE id=?", (cid,)).fetchone():
                raise HTTPException(409, "原作品已删除。")
            if library.full_text(cid, connection):
                raise HTTPException(409, "文稿已生成，无需重试。")
            latest = connection.execute("""SELECT id,state FROM jobs WHERE dedupe=?
                ORDER BY created DESC,rowid DESC LIMIT 1""", (row["dedupe"],)).fetchone()
            if latest and latest["state"] in {"queued", "running", "waiting"} and latest["id"] != row["id"]:
                return {"job_id": latest["id"], "state": latest["state"], "reused": True}
            if not latest or latest["id"] != row["id"] or latest["state"] not in {"failed", "waiting"}:
                raise HTTPException(409, "任务状态已变化，请查看最新结果。")
            if latest["state"] == "waiting":
                connection.execute("""UPDATE jobs SET state='queued',due=?,wait_account=NULL,
                    payload=json_set(payload,'$.manual',json('true')) WHERE id=?""", (time.time(), row["id"]))
                return {"job_id": row["id"], "state": "queued", "reused": False}
            retry_id = jobs.enqueue(connection, "process", {**payload, "manual": True, "retry_of": row["id"]}, row["dedupe"])
            return {"job_id": retry_id, "state": "queued", "reused": False}
    if row["kind"] in {"cover", "submit"}:
        payload = json.loads(row["payload"])
        cid = payload.get("id")
        if cid and not payload.get("avatar"):
            card = db.one("SELECT * FROM contents WHERE id=?", (cid,))
            if not card:
                raise HTTPException(409, "原作品已删除。")
            if ((row["kind"] == "cover" and covers.local_cover(cid))
                    or (row["kind"] == "submit" and not card["link_pending"] and not card["card_only"]
                        and db.one("SELECT 1 FROM jobs WHERE dedupe=? AND state='done'", (row["dedupe"],)))):
                raise HTTPException(409, "此项已完成，无需重试。")
    if row["kind"] == "submit":
        with db.connect(write=True) as connection:
            try:
                changed = connection.execute("""UPDATE jobs SET state='queued',due=?,error=NULL,error_code=NULL,attempts=0
                     WHERE id=? AND state IN ('waiting','failed') AND EXISTS(SELECT 1 FROM submissions WHERE job_id=jobs.id)""",
                     (time.time(),row["id"])).rowcount
            except sqlite3.IntegrityError:
                changed = 0
            if not changed:
                raise HTTPException(409, "原投递已失效或正在处理。")
        return {"job_id": job_id}
    with db.connect(write=True) as connection:
        if connection.execute("""SELECT 1 FROM content_jobs j WHERE j.id=?
                AND NOT EXISTS (SELECT 1 FROM contents WHERE id=j.content_id)""", (job_id,)).fetchone():
            raise HTTPException(409, "原作品已删除。")
        if row["state"] == "waiting":
            now = connection.execute("SELECT error_code FROM jobs WHERE id=? AND state='waiting'",(job_id,)).fetchone()
            if not now:
                raise HTTPException(409, "任务状态已变化。")
            if now[0]=="MODEL_CONFIRM":
                if not confirm_model:
                    raise HTTPException(409, "上次请求可能已计费，请在任务中心确认是否重新请求。")
                connection.execute("DELETE FROM delivery_calls WHERE job=? AND result IS NULL",(job_id,))
                connection.execute("UPDATE jobs SET error_code=NULL,error=NULL WHERE id=?", (job_id,))
            changed = connection.execute("UPDATE jobs SET state='queued',due=? WHERE id=? AND state='waiting'",
                                         (time.time(), job_id)).rowcount
            if not changed:
                raise HTTPException(409, "任务状态已变化。")
            return {"job_id": job_id}
        payload = json.loads(row["payload"])
        if row["kind"] == "monitor":
            payload["manual"] = True
        return {"job_id": jobs.enqueue(connection, row["kind"], payload, row["dedupe"])}


@router.get("/components")
def component_status():
    return components.status()


@router.get("/settings/components")
def component_settings():
    tasks = {}
    for task in db.rows("""SELECT kind,payload,id,state,step,error FROM jobs
                          WHERE kind IN ('component','install')
                          ORDER BY state IN ('queued','running','waiting') DESC, created DESC, rowid DESC"""):
        payload = json.loads(task.pop("payload"))
        model = task.pop("kind") == "install"
        key = payload.get("model" if model else "group")
        if key == "driver":
            key = "capture"
        if key:
            tasks.setdefault("verify:" + key if model and not payload.get("activate", True) else key, task)
    return {"runtimes": components.status(), "tasks": tasks}


@router.post("/settings/components/detect")
def detect_components():
    components.resume_ready()
    speech.resume_ready()
    return {**component_settings(), "asr": asr()}


@router.post("/components/{group}/install", status_code=202)
def install_component(group: Literal["asr", "driver", "capture"]):
    if group == "driver":
        group = "capture"
    with db.connect(write=True) as connection:
        if group == "capture":
            old_job = connection.execute("""SELECT id FROM jobs WHERE dedupe='component:driver'
                AND state IN ('queued','running','waiting')""").fetchone()
            if old_job:
                return {"job_id": old_job["id"]}
        return {"job_id": jobs.enqueue(connection, "component", {"group": group}, "component:" + group)}


@router.get("/settings/asr")
def asr():
    return {**speech.status(), "auto_transcribe_monitored": db.setting("auto_transcribe_monitored", False)}


class ASRPreferences(BaseModel):
    auto_transcribe_monitored: bool = Field(strict=True)


@router.put("/settings/asr")
def asr_preferences(body: ASRPreferences):
    with db.device(write=True) as connection:
        db.set_value(connection, "auto_transcribe_monitored", body.auto_transcribe_monitored)
    return body.model_dump()


class ASRInstall(BaseModel):
    model: Literal["large-v3-turbo", "small"]
    activate: bool = Field(default=True, strict=True)
    allow_download: bool = Field(default=True, strict=True)


@router.post("/settings/asr/install", status_code=202)
def install(body: ASRInstall):
    return enqueue_model_install(**body.model_dump())


def enqueue_model_install(model, activate=True, allow_download=True):
    with db.connect(write=True) as connection:
        old_job = connection.execute("""SELECT id FROM jobs WHERE dedupe='install'
            AND state IN ('queued','running','waiting') AND json_extract(payload,'$.model')=?""",
            (model,)).fetchone() if activate else None
        payload = {"model": model, "activate": activate, "allow_download": activate and allow_download}
        dedupe = ("install:" if activate else "verify:") + model
        job_id = old_job["id"] if old_job else jobs.enqueue(
            connection, "install", payload, dedupe)
    return {"job_id": job_id}


@router.post("/settings/asr/transcribe", status_code=202)
async def local_transcribe(file: UploadFile = File()):
    folder = db.profile_data() / "uploads"
    folder.mkdir(exist_ok=True)
    filename = db.uid() + Path(file.filename or "").suffix[:10]
    path = folder / filename
    try:
        size = 0
        with path.open("wb") as stream:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > 1024**3:
                    raise HTTPException(413, "单个文件需小于 1 GB。")
                stream.write(chunk)
        if size == 0:
            raise HTTPException(422, "文件为空。")
        return {"job_id": jobs.submit("local", {"file": filename})}
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()


class XApiSettings(BaseModel):
    token: str = Field(default="", max_length=4096)
    username: str | None = Field(default=None, max_length=64)


@router.get("/settings/x-api")
def x_api_status():
    profile = db.setting("x-profile") or {}
    return {"configured": bool(platforms.x_api_token()), "username": profile.get("identity", ""),
            "fans": profile.get("fans")}


@router.put("/settings/x-api")
async def save_x_api(body: XApiSettings):
    async with metrics.x_settings_lock:
        entered = (body.username if body.username is not None else
                    (db.setting("x-profile") or {}).get("identity", "")).strip()
        username = entered.removeprefix("@")
        if entered and not re.fullmatch(r"[A-Za-z0-9_]{1,15}", username):
            raise HTTPException(400, "请输入有效的 X 用户名。")
        token = body.token.strip() or platforms.x_api_token()
        if not token or not all(33 <= ord(char) <= 126 for char in token):
            raise HTTPException(400, "请输入有效的 Bearer Token。")
        try:
            profile = await metrics.x_profile(username or "XDevelopers", token)
        except jobs.JobError as exc:
            raise HTTPException(400, exc.message) from exc
        if body.token.strip():
            keyring.set_password("lingganku", db.credential_key("x-api"), token)
        with db.connect(write=True) as connection:
            db.set_value(connection, "x-profile", profile if username else None)
        return x_api_status()


@router.delete("/settings/x-api")
async def remove_x_api():
    async with metrics.x_settings_lock:
        if platforms.x_api_token():
            keyring.delete_password("lingganku", db.credential_key("x-api"))
        with db.connect(write=True) as connection:
            db.set_value(connection, "x-profile", None)
        return x_api_status()


class ModelRoute(BaseModel):
    source: Literal["default", "api", "codex", "claude", "grok"]
    model: str = Field(default="", max_length=200)
    migrate: bool = False


@router.get("/settings/model-routes")
def get_model_routes():
    config = llm.configuration()
    return {"routes": llm.routes(config), "default_model": config.get("model", ""),
            "iris_saved": "iris" in db.setting("model_routes", {})}


@router.put("/settings/model-routes/{purpose}")
def set_model_route(purpose: Literal["iris", "summary", "polish", "analysis"], body: ModelRoute):
    model = body.model.strip()
    if body.source == "api" and not model:
        raise HTTPException(422, "请选择或填写要固定使用的 API 模型。")
    with db.connect(write=True) as connection:
        saved = db.setting("model_routes", {})
        if not body.migrate or purpose not in saved:
            saved[purpose] = {"source": body.source, "model": "" if body.source == "default" else model}
            db.set_value(connection, "model_routes", saved)
            jobs.wake(connection, "LLM_NOT_CONFIGURED")
    return get_model_routes()


@router.get("/settings/llm")
def get_llm():
    config = llm.configuration()
    return {**config, "source": "desktop"} if llm.uses_desktop_config() else config


class LLMConfig(BaseModel):
    base: str = Field(max_length=500)
    model: str = Field(default="", max_length=200)
    summary: str = Field(default="", max_length=200)
    polish: str = Field(default="", max_length=200)
    analysis: str = Field(default="", max_length=200)
    key: str | None = Field(default=None, max_length=2048)


def gateway_key(body, *, saving=False):
    if body.key:
        return body.key
    previous = llm.configuration().get("base", "").rstrip("/")
    if previous and llm.validated_base(body.base) != previous:
        if saving and keyring.get_password(llm.SERVICE, llm.secret_name()):
            raise HTTPException(422, "接口地址已更改，请为新连接填写密钥。")
        return ""
    return None


@router.put("/settings/llm")
async def set_llm(body: LLMConfig):
    if llm.uses_desktop_config():
        raise HTTPException(409, "请在桌面版设置中修改 AI 配置。")
    config = body.model_dump(exclude={"key"})
    previous = llm.configuration()
    for purpose in ("summary", "polish", "analysis", "iris"):
        if purpose not in body.model_fields_set and purpose in previous:
            config[purpose] = previous[purpose]
    config["base"] = llm.validated_base(body.base)
    if gateway_key(body, saving=True):
        await asyncio.to_thread(keyring.set_password, llm.SERVICE, llm.secret_name(), body.key)
    with db.connect(write=True) as connection:
        db.set_value(connection, "llm", config)
        jobs.wake(connection, "LLM_NOT_CONFIGURED")
    return config


@router.post("/settings/llm/models")
async def model_list(body: LLMConfig):
    config = LLMConfig(**llm.configuration()) if llm.uses_desktop_config() else body
    response, status = await llm.request(config.model_dump(), "GET", "/models", key=gateway_key(config), include_status=True)
    entries = response.get("data") if isinstance(response, dict) else None
    if not isinstance(entries, list):
        raise HTTPException(502, "模型目录缺少 data 列表，无法统计条目。")
    models = [item["id"] for item in entries if isinstance(item, dict) and isinstance(item.get("id"), str)]
    return {"models": models, "raw_count": len(entries), "parsed_count": len(models), "upstream_status": status,
            "path": "/models", "has_more": response.get("has_more") if isinstance(response.get("has_more"), bool) else None}


@router.post("/settings/llm/test")
async def test_llm(body: LLMConfig):
    if llm.uses_desktop_config():
        body = LLMConfig(**llm.configuration())
    await llm.request(body.model_dump(), "POST", "/chat/completions",
                      {"model": body.model, "messages": [{"role": "user", "content": "回复 OK"}]},
                      key=gateway_key(body))
    return {"ok": True}


@router.get("/settings/video")
def video_preferences():
    return video_settings.preferences()


@router.put("/settings/video")
def save_video_preferences(body: video_settings.VideoSettings):
    return video_settings.preferences(body)


# Old clients use the same policy without overwriting unrelated preferences.
class Cache(BaseModel):
    days: Literal[0, 1, 3, 7, 15, 30]


@router.get("/settings/cache")
def cache():
    return {"days": video_settings.preferences().video_cache_days}


@router.put("/settings/cache")
def save_cache(body: Cache):
    video_settings.preferences(video_settings.VideoSettings(video_cache_days=body.days))
    return body


@router.get("/accounts")
def accounts():
    return {"accounts": db.rows("SELECT * FROM accounts"), "youtube_oauth": metrics.youtube_config()}


@router.post("/accounts/{platform}/{role}/login", status_code=202)
def open_login(platform: str, role: Literal["scout", "owner"]):
    if platform == "youtube":
        if role == "scout":
            return {"public": True}
        return {"job_id": jobs.submit("youtube_login", {}, "youtube_login")}
    if platform not in platforms.HOME:
        raise HTTPException(404, "找不到这个平台。")
    return {"job_id": jobs.submit("login", {"platform": platform, "role": role}, f"login:{platform}:{role}")}


@router.get("/own/overview")
def data_center(days: Literal["7", "30"] = "7", performance: bool = False):
    return metrics.overview(int(days), include_works=True, performance=performance)


@router.get("/own/{platform}/works/{work_id}/report")
def work_report(platform: str, work_id: str):
    return work_reports.cached(platform, work_reports.current_owner(platform, work_id), work_id)


@router.post("/own/{platform}/works/{work_id}/report")
async def refresh_work_report(platform: str, work_id: str):
    return await work_reports.refresh(platform, work_id)


@router.post("/own/{platform}/refresh", status_code=202)
def refresh(platform: str, days: Literal["7", "30"] = "7"):
    if platform not in platforms.NAMES:
        raise HTTPException(404, "找不到这个平台。")
    return {"job_id": jobs.submit("metrics", {"platform": platform, "days": int(days)}, f"metrics:{platform}:{days}")}


class Agent(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[Literal["submit", "read", "analysis", "cli_write", "cli_refresh", "cli_process"]] = Field(min_length=1)


@router.post("/agents")
def agent(body: Agent, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return agents.issue(body.name.strip(), sorted(set(body.scopes)))


@router.get("/agents")
def agent_list():
    return {
        "agents": db.rows("SELECT id,name,scopes,created,revoked,token_saved FROM agents ORDER BY created DESC"),
        "calls": db.rows("""SELECT agent_calls.agent_id,agent_calls.tool,agent_calls.created,agents.name FROM agent_calls
                            JOIN agents ON agents.id=agent_calls.agent_id ORDER BY agent_calls.created DESC LIMIT 30"""),
        "approvals": db.rows("""SELECT approvals.*,analyses.body,agents.name,contents.title FROM approvals
                          LEFT JOIN analyses ON analyses.id=approvals.analysis_id
                          JOIN agents ON agents.id=approvals.agent_id
                          LEFT JOIN contents ON contents.id=approvals.content_id ORDER BY approvals.created DESC LIMIT 30"""),
    }


@router.get("/agents/{agent_id}/token")
def agent_token(agent_id: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return agents.read_token(agent_id)


@router.post("/agents/{agent_id}/token")
def rotate_agent_token(agent_id: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return agents.rotate(agent_id)


@router.delete("/agents/{agent_id}")
def revoke(agent_id: str):
    agents.revoke(agent_id)
    return {"ok": True}


class Approval(BaseModel):
    approve: bool


@router.post("/approvals/{approval_id}")
def decide(approval_id: str, body: Approval):
    with db.connect(write=True) as connection:
        row = connection.execute(
            """UPDATE approvals SET state=?,decided=? WHERE id=? AND state='pending'
               RETURNING content_id,analysis_id""",
            ("approved" if body.approve else "rejected", time.time(), approval_id),
        ).fetchone()
        if not row:
            raise HTTPException(409, "此建议已经处理。")
        if body.approve:
            analysis = connection.execute("SELECT body FROM analyses WHERE id=?", (row["analysis_id"],)).fetchone()
            library.save_idea(connection, row["content_id"], analysis["body"], analysis_id=row["analysis_id"])
    return {"ok": True}


@router.get("/export")
def export_data(format: Literal["json", "markdown"] = "json", source: Literal["all", "share", "monitor"] = "all",
                view: Literal["all", "today", "assets"] = "all"):
    entries = library.list_contents(view=view, source=source, limit=-1)
    free = [item for item in library.ideas() if not item["content_id"]] if source == view == "all" else []
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        if format == "json":
            archive.writestr("lingganku.json", db.pack({
                "version": 1, "contents": [library.full(item["id"]) for item in entries],
                "free_ideas": free,
            }))
        else:
            for item in entries:
                title = markdown_export.filename(item["title"])
                archive.writestr(f"{title} {item['id'][:8]}.md", markdown_export.file_body(library.full(item["id"])))
            if free:
                archive.writestr("随手灵感.md", "# 随手灵感\n\n" + "\n\n---\n\n".join(
                    markdown_export.sanitize(idea["text"]) for idea in free
                ))
    return Response(output.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="lingganku-{format}.zip"'})
