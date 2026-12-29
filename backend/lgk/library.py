import asyncio
import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from .capture_topics import fields as caption_fields
from . import article_video, cloud_host, covers, db, jobs, llm, platforms, reading, speech, video_downloads


PENDING = "ignored=0 AND read_at IS NULL AND (historical=0 OR queued_at IS NOT NULL) AND coalesce(queued_at,discovered)>=?"
SHARED_LINK = "EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share')"
WEB_DELIVERY = "EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND id LIKE 'web:%')"
VISIBLE_CONTENT = """(subscription_verified=1 OR cloud_member=1 OR favorite=1
    OR EXISTS(SELECT 1 FROM ideas WHERE content_id=contents.id AND deleted IS NULL)
    OR EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share'))"""



def today_window():
    today = date.today()
    return tuple(datetime.combine(day, datetime.min.time()).timestamp()
                 for day in (today, today + timedelta(days=1)))


def reading_counts():
    start, end = today_window()
    row = db.one(
        f"""SELECT count(*) FILTER(WHERE historical=0 AND discovered>=? AND discovered<?) AS collected,
            count(*) FILTER(WHERE pending) AS pending,
            count(*) FILTER(WHERE manual_pending) AS manual_pending,
            count(*) FILTER(WHERE pending AND EXISTS(SELECT 1 FROM sources WHERE content_id=c.id AND kind='monitor')) AS monitor,
            count(*) FILTER(WHERE pending AND EXISTS(SELECT 1 FROM sources WHERE content_id=c.id AND kind='share')) AS shared
            FROM (SELECT id,historical,discovered,({PENDING}) AS pending,
                  (ignored=0 AND read_at IS NULL AND {SHARED_LINK}) AS manual_pending FROM contents WHERE {VISIBLE_CONTENT}) c""",
        (start, end, time.time() - 7 * 86400),
    )
    return row


def insert_content(connection, data, creator_id=None, historical=False):
    if creator_id and connection.execute(
        "SELECT 1 FROM deleted_subscription_posts WHERE platform=? AND external_id=?",
        (data.platform, data.external_id),
    ).fetchone():
        return None, False
    content_id = db.uid()
    values = caption_fields(asdict(data), captured=True)
    values.update(id=content_id, creator_id=creator_id, discovered=time.time(),
                  historical=int(historical), images=db.pack(data.images))
    row = connection.execute(
        """INSERT INTO contents(id, platform, external_id, creator_id, url, title, author, kind,
                  body, description, cover, images, published, discovered, historical, author_avatar)
           VALUES (:id,:platform,:external_id,:creator_id,:url,:title,:author,:kind,
                   :body,:description,:cover,:images,:published,:discovered,:historical,:author_avatar)
           ON CONFLICT(platform,external_id) DO NOTHING RETURNING id""", values
    ).fetchone()
    if row:
        if data.video_width and data.video_height:
            connection.execute("UPDATE contents SET video_width=?, video_height=? WHERE id=?",
                               (data.video_width, data.video_height, row["id"]))
        if data.article:
            connection.execute("UPDATE contents SET article=? WHERE id=?", (db.pack(data.article), row["id"]))
        return row["id"], True
    stored = connection.execute(
        "SELECT id FROM contents WHERE platform=? AND external_id=?", (data.platform, data.external_id)
    ).fetchone()
    if creator_id:
        connection.execute(
            """UPDATE contents SET creator_id=coalesce(creator_id,?),
                   published=coalesce(nullif(published,''),?) WHERE id=?""", (creator_id, data.published, stored["id"])
        )
    return stored["id"], False


def enqueue_content(connection, kind, content_id, *, manual=False):
    if kind != "monitor":
        jobs.require_content(connection, content_id)
    if kind == "process" and not manual and completed_empty_transcript(connection, content_id):
        return None
    payload = {"id": content_id}
    if kind in {"process", "monitor"}:
        payload["manual"] = manual
    return jobs.enqueue(connection, kind, payload, f"{kind}:{content_id}")


def canonical_submission_url(url):
    return platforms.douyin_work_url(url) if platforms.identify(url) == "douyin" else url


def link_identity(url):
    url = canonical_submission_url(url)
    platform = platforms.identify(url)
    key = platforms.content_id(platform, url)
    parsed = urlsplit(url)
    if not key and parsed.hostname in {"v.douyin.com", "b23.tv", "xhslink.com", "xhslink.cn", "t.co"} and parsed.path.strip("/"):
        key = "short:" + hashlib.sha256((parsed.hostname + parsed.path).encode()).hexdigest()
    if not key or len(url) > 4096 or any(c.isspace() for c in url):
        raise jobs.JobError("INVALID_CONTENT", "请提供单条作品的分享链接。")
    return platform, key


def save_link(connection, payload, *, original=None, cloud_id=None):
    source_url = payload["url"]
    url = canonical_submission_url(source_url)
    platform, key = link_identity(url)
    canonical_video = url == "https://www.douyin.com/video/" + key
    modal = source_url != url and "?modal_id=" in source_url
    mode = payload.get("capture_mode", "direct")
    if mode not in {"direct", "browser"} or mode == "browser" and not re.fullmatch(
            r"https://www[.]douyin[.]com/video/[0-9]+", url):
        raise jobs.JobError("INVALID_CONTENT", "浏览器采集仅支持抖音公开视频的完整作品链接。")
    existing = connection.execute("SELECT id,capture_mode,media FROM contents WHERE platform=? AND external_id=?",
                                  (platform, key)).fetchone()
    # A modal share describes a single work. Resolve only its
    # canonical public work page, just as for an explicit browser submission.
    removed = connection.execute("SELECT 1 FROM removed_links WHERE platform=? AND external_id=?",
                                 (platform, key)).fetchone() if mode == "browser" or modal else None
    if not existing and not removed and modal and mode == "direct":
        mode = "browser"
        payload = {**payload, "capture_mode": mode}
    if cloud_id and existing:
        from .delivery_guard import release_identity
        if not release_identity(connection,existing["id"]):
            raise jobs.JobError("LINK_CONFLICT", "这条作品已存在，请在桌面版核对。")
        existing=None
    if existing and mode == "direct":
        for kind in ("submit", "process"):
            latest = connection.execute("""SELECT state,error_code FROM jobs
                WHERE dedupe=? ORDER BY created DESC,rowid DESC LIMIT 1""", (kind + ":" + existing["id"],)).fetchone()
            if latest and latest["error_code"] in {"PLATFORM_DENIED", "PLATFORM_RATE_LIMIT", "CHALLENGE",
                                                  "LOGIN_REQUIRED", "ACCESS_UNCONFIRMED", "PLATFORM_VERIFICATION"}:
                if (kind == "process" and latest["error_code"] == "PLATFORM_DENIED"
                        and video_downloads.cached(existing)):
                    # Reuse only this sender's resolved receipt. No new metadata,
                    # cover or media request after a refusal.
                    saved = connection.execute("""SELECT s.id FROM sources s
                        JOIN submissions b ON b.receipt=s.id JOIN jobs j ON j.id=b.job_id
                        WHERE s.content_id=? AND s.agent_id IS ? AND s.note IS ?
                        AND j.state='done' ORDER BY s.rowid LIMIT 1""",
                        (existing["id"], payload.get("agent_id"), payload.get("note"))).fetchone()
                    if saved:
                        if (video_downloads.setting(connection, "auto_transcribe", True)
                                and not full_text(existing["id"], connection)
                                and not completed_empty_transcript(connection, existing["id"])):
                            jobs.enqueue(connection, "process", {"id": existing["id"], "local_only": True},
                                         "process:" + existing["id"])
                        return saved["id"]
                raise jobs.JobError(latest["error_code"], "平台访问受限，本地转写不会更改作品访问权限。")
    # URL-only resubmission keeps the original reader even when no ASR job
    # exists yet (e.g. auto-transcription was off at the first save).
    resume = bool(existing and existing["capture_mode"] == "browser" and mode == "direct")
    if resume:
        mode = "browser"
        payload = {**payload, "capture_mode": mode}
    if existing and existing["capture_mode"] != mode:
        raise jobs.JobError("LINK_CONFLICT", "这条作品已有采集记录，不能切换采集模式。")
    if existing and mode == "browser" and not resume:
        receipt = connection.execute("""SELECT s.id FROM sources s JOIN submissions b ON b.receipt=s.id
            WHERE s.content_id=? AND s.agent_id IS ? AND s.note IS ? ORDER BY s.rowid LIMIT 1""",
            (existing["id"], payload.get("agent_id"), payload.get("note"))).fetchone()
        if receipt:
            return receipt["id"]  # Idempotent read, never restart a denied download.
        raise jobs.JobError("LINK_CONFLICT", "浏览器采集仅适用于新作品，请查看已有任务。")
    if mode == "browser" and removed:
        raise jobs.JobError("INVALID_CONTENT", "浏览器采集仅适用于新作品。")
    if original is None:
        previous = connection.execute("""SELECT s.id,s.content_id FROM submissions b JOIN sources s ON s.id=b.receipt
            JOIN jobs j ON j.id=b.job_id JOIN contents c ON c.id=s.content_id
            WHERE (b.original_url IN (?,?) OR s.content_id=?) AND s.agent_id IS ? AND s.note IS ? AND j.state='done'
            AND c.link_pending=0 ORDER BY s.created DESC,s.rowid DESC LIMIT 1""",
            (source_url, url, existing["id"] if existing and canonical_video else None,
             payload.get("agent_id"),payload.get("note"))).fetchone()
        if previous:
            enqueue_missing(connection, previous["content_id"])
            return previous["id"]
        # Keep separate receipts per submitter, but reuse the resolved work and transcript.
        if existing and full_text(existing["id"], connection):
            done = connection.execute("""SELECT j.id FROM jobs j JOIN submissions b ON b.job_id=j.id
                JOIN sources s ON s.id=b.receipt WHERE s.content_id=? AND j.state='done'
                AND json_extract(j.result,'$.content_id')=? LIMIT 1""", (existing["id"], existing["id"])).fetchone()
            if done:
                receipt = db.uid()
                connection.execute("INSERT INTO sources VALUES (?,?,?,?,?,?)",
                    (receipt, existing["id"], "share", payload.get("agent_id"), payload.get("note"), time.time()))
                connection.execute("INSERT INTO submissions VALUES(?,?,?)", (receipt, done["id"], source_url))
                return receipt
    now = original["created"] if original else time.time()
    if cloud_id:
        # Upgrade the existing UUID in place, preserving all links and notes.
        changed = connection.execute("""UPDATE contents SET platform=?,external_id=?,url=?,kind='video'
            WHERE id=? AND platform='cloud' AND cloud_member=1 AND url=? AND link_pending=0""",
            (platform,key,url,cloud_id,source_url))
        if changed.rowcount!=1:
            raise jobs.JobError("LINK_CONFLICT","云端链接已更改。")
        content_id, fresh = cloud_id, True
    else:
        content_id, fresh = insert_content(connection, platforms.Content(
            platform, key, url, platforms.NAMES[platform] + " · " + key.split(":")[-1][:22],
            "", "video"))
    if fresh:
        connection.execute("UPDATE contents SET link_pending=1,card_only=1,discovered=?,capture_mode=? WHERE id=?", (now, mode, content_id))
        reindex(connection, content_id)
    connection.execute("UPDATE contents SET receipt_seq=CASE WHEN historical THEN (SELECT max(receipt_seq)+1 FROM contents) ELSE receipt_seq END,discovered=CASE WHEN historical THEN ? ELSE discovered END,historical=0 WHERE id=?", (now, content_id))
    # Keep the first save's intent across metadata delays, retries and duplicate senders.
    payload = {**payload, "id": content_id, "url": url,
               "auto_transcribe": video_downloads.setting(connection, "auto_transcribe", True)}
    dedupe = "submit:" + content_id
    if original:
        job_id = original["id"]
        connection.execute("UPDATE jobs SET payload=?,dedupe=? WHERE id=?", (db.pack(payload), dedupe, job_id))
    else:
        # Snapshot the first submission, even when another sender shares the pending URL.
        if fresh and video_downloads.setting(connection, "auto_download", False):
            payload["auto_download"] = True
        # enqueue returns the existing job without replacing its original payload.
        job_id = jobs.enqueue(connection, "submit", payload, dedupe)
    prior = connection.execute("""SELECT s.id FROM sources s JOIN submissions b ON b.receipt=s.id
        WHERE b.job_id=? AND s.agent_id IS ? AND s.note IS ?""", (job_id, payload.get("agent_id"), payload.get("note"))).fetchone()
    if prior:
        return prior["id"]
    receipt = db.uid() if connection.execute("SELECT 1 FROM sources WHERE id=?", (job_id,)).fetchone() else job_id
    connection.execute("INSERT INTO sources VALUES (?,?,?,?,?,?)",
                       (receipt, content_id, "share", payload.get("agent_id"), payload.get("note"), now))
    connection.execute("INSERT INTO submissions VALUES(?,?,?)", (receipt, job_id, source_url))
    return receipt


def submit_url(url, agent_id=None, note=None, *, capture_mode="direct"):
    with db.connect(write=True) as connection:
        payload = {"url": url.strip(), "agent_id": agent_id, "note": note}
        if capture_mode != "direct":
            payload["capture_mode"] = capture_mode
        return save_link(connection, payload)


def receipt_job(receipt, agent=None):
    return db.one("""SELECT j.*,s.content_id FROM submissions b JOIN jobs j ON j.id=b.job_id
        JOIN sources s ON s.id=b.receipt WHERE b.receipt=? AND (? IS NULL OR s.agent_id=?)""",
        (receipt, agent, agent))


def recover_links():
    # Back up before touching legacy rows. Never infer ownership from a matching URL.
    if db.setting("saved_links_v1"):
        return
    if (not (db.DATA / "backups/links-before-026.sqlite3").exists() and
            db.one("SELECT 1 FROM jobs WHERE kind='submit' AND state='waiting' AND error_code='COMPONENT_CAPTURE'")):
        folder = db.DATA / "backups"
        folder.mkdir(mode=0o700, exist_ok=True)
        with db.connect() as src, closing(sqlite3.connect(folder / ("links-" + db.uid() + ".sqlite3"))) as dst:
            src.backup(dst)
    with db.connect(write=True) as conn:
        completed = set()
        for previous in conn.execute("SELECT payload FROM jobs WHERE kind='submit' AND state='done'"):
            try:
                url = json.loads(previous["payload"])["url"]
                if isinstance(url, str):
                    completed.add(link_identity(url))
            except (KeyError, TypeError, ValueError, jobs.JobError):
                continue
        for row in conn.execute("""SELECT * FROM jobs WHERE kind='submit' AND state='waiting'
                AND error_code='COMPONENT_CAPTURE' AND dedupe IS NULL AND coalesce(result,'null')='null'
                AND NOT EXISTS(SELECT 1 FROM sources WHERE sources.id=jobs.id) ORDER BY created,rowid""").fetchall():
            try:
                p = json.loads(row["payload"])
                if not isinstance(p, dict) or set(p) != {"url","agent_id","note"} or not isinstance(p["url"], str):
                    continue
                platform, key = link_identity(p["url"])
            except (ValueError, TypeError, jobs.JobError):
                continue
            if key.startswith("short:") or not isinstance(p["note"], (str, type(None))):
                continue
            if not isinstance(p["agent_id"], str) or not conn.execute("""SELECT 1 FROM agents,json_each(agents.scopes) scope
                    WHERE agents.id=? AND revoked IS NULL AND scope.value='submit'""", (p["agent_id"],)).fetchone():
                continue
            if any(conn.execute(f"SELECT 1 FROM {table} WHERE platform=? AND external_id=?", (platform,key)).fetchone()
                   for table in ("removed_links", "deleted_subscription_posts", "contents")):
                continue
            if (platform, key) in completed:
                continue
            save_link(conn, p, original=row)
        db.set_value(conn, "saved_links_v1", True)


async def resolve_job(job_id, payload):
    row = db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if row:
        payload = json.loads(row["payload"])
        if row["state"] in ("queued","running","done") and row["result"] and json.loads(row["result"]):
            if receipt_job(job_id):
                return json.loads(row["result"])
            raise jobs.JobError("REMOVED", "作品已删除。")
        if not receipt_job(job_id) or row["state"] not in ("queued","running"):
            raise jobs.JobError("REMOVED", "原投递已失效。")
    jobs.progress(job_id, "已保存，正在补全作品")
    if row and payload.get("id"):
        with db.connect(write=True) as connection:
            current = connection.execute("""SELECT c.id FROM contents c JOIN sources s ON s.content_id=c.id
                WHERE s.id=? AND c.id=? AND c.link_pending=0 AND c.card_only=0 AND c.url=?""",
                (job_id, payload["id"], payload["url"])).fetchone()
            if current:
                result = {"content_id": current["id"]}
                if task := enqueue_missing(connection, current["id"], transcribe=payload.get("auto_transcribe")):
                    result["job_id"] = task
                connection.execute("UPDATE jobs SET result=? WHERE id=?", (db.pack(result), job_id))
                return result
    platform, key = link_identity(payload["url"])
    if payload.get("capture_mode") == "browser":
        jobs.progress(job_id, "从抖音公开作品页读取信息")
        post = await platforms.douyin_page("https://www.douyin.com/video/" + key, key)
    else:
        post = await platforms.get_content(payload["url"])
    if row and not receipt_job(job_id):
        raise jobs.JobError("REMOVED", "原投递已失效。")
    await covers.cache_avatar(post.platform, post.author_avatar)
    if row and payload.get("id"):
        from . import cloud_host, web_delivery
        profile = cloud_host.current.get()
        if profile:
            await asyncio.to_thread(web_delivery.authorize_job,profile,payload["id"],job_id)
    with db.connect(write=True) as connection:
        if row:
            content_id = payload["id"]
            source = connection.execute("""SELECT c.* FROM contents c JOIN sources s ON c.id=s.content_id
                JOIN jobs j ON j.id=s.id WHERE s.id=? AND c.id=? AND j.state IN ('queued','running')""",
                (job_id,content_id)).fetchone()
            if not source or source["platform"] != post.platform:
                raise jobs.JobError("REMOVED", "原投递已失效。")
            if source["external_id"] != post.external_id:
                pair = (post.platform,post.external_id)
                if connection.execute("SELECT 1 FROM removed_links WHERE platform=? AND external_id=? AND removed>=?", (*pair,row["created"])).fetchone():
                    raise jobs.JobError("REMOVED", "作品已删除。")
                existing = connection.execute("SELECT id,capture_mode FROM contents WHERE platform=? AND external_id=?", pair).fetchone()
                # A short URL starts in direct mode before its destination is known.
                # When both receipts actually used the same public work page, merge.
                same_page = (existing and existing["capture_mode"] == "browser"
                             and source["external_id"].startswith("short:") and post.public_page)
                if existing and existing["capture_mode"] != source["capture_mode"] and not same_page:
                    raise jobs.JobError("LINK_CONFLICT", "作品已使用另一种采集模式。")
                if existing:
                    # Never discard annotations when merging a redirect.
                    related = ("ideas", "analyses", "work_ai_documents", "work_ai_turns", "transcripts", "approvals")
                    if (source["favorite"] or source["read_at"] or source["reading_version"] or source["ignored"]
                            or not source["link_pending"] or any(connection.execute(
                                f"SELECT 1 FROM {table} WHERE content_id=?", (content_id,)).fetchone() for table in related)):
                        raise jobs.JobError("LINK_CONFLICT", "已收录同一作品，保留两张卡片上的修改。")
                    target = existing["id"]
                    # Redirects may finish out of order. Preserve the first receipt
                    # without moving a user's explicit queue or reading timestamps.
                    connection.execute("""UPDATE contents SET discovered=?,receipt_seq=?,historical=0
                        WHERE id=? AND (historical=1 OR (discovered,receipt_seq)>(?,?))""",
                        (source["discovered"], source["receipt_seq"], target,
                         source["discovered"], source["receipt_seq"]))
                    connection.execute("UPDATE sources SET content_id=? WHERE content_id=?", (target,content_id))
                    connection.execute("UPDATE jobs SET payload=json_set(payload,'$.id',?) WHERE id=?", (target,job_id))
                    connection.execute("DELETE FROM search_index WHERE content_id=?", (content_id,))
                    connection.execute("DELETE FROM contents WHERE id=?", (content_id,))
                    content_id = target
                else:
                    connection.execute("UPDATE contents SET external_id=? WHERE id=?", (post.external_id,content_id))
        else:
            existing = connection.execute("SELECT id FROM contents WHERE platform=? AND external_id=?",
                                          (post.platform,post.external_id)).fetchone()
            if not existing:
                raise jobs.JobError("REMOVED", "原投递已失效。")
            content_id = existing["id"]
            connection.execute("INSERT INTO sources VALUES (?,?,?,?,?,?)",
                               (job_id, content_id, "share", payload["agent_id"], payload["note"], time.time()))
        connection.execute(
            """UPDATE contents SET link_pending=0,card_only=0, discovered=CASE WHEN historical=1 THEN ? ELSE discovered END, historical=0, url=?, kind=?, description=?, body=?, images=?,
                      author=?, title=?, cover=coalesce(?,cover), published=coalesce(?,published),
                      video_width=coalesce(?,video_width), video_height=coalesce(?,video_height),
                      author_avatar=coalesce(?,author_avatar) WHERE id=?""",
            (time.time(), post.url, post.kind, post.description, post.body, db.pack(post.images), post.author,
             post.title, post.cover, post.published, post.video_width, post.video_height, post.author_avatar, content_id),
        )
        if post.public_page and post.platform == "douyin" and post.kind == "video":
            connection.execute("UPDATE contents SET capture_mode='browser' WHERE id=?", (content_id,))
        if post.article:
            connection.execute("UPDATE contents SET article=? WHERE id=?", (db.pack(post.article), content_id))
        reindex(connection, content_id)
        if post.platform == "xhs" and post.kind == "image":
            enqueue_content(connection, "gallery", content_id)
        result = {"content_id": content_id}
        video_downloads.resolved(connection, content_id, post.kind)
        if (post.kind == "video" and payload.get("auto_download")
                and not video_downloads.latest(connection, content_id)):
            video_downloads.enqueue(connection, content_id, manual=False)
        if task := enqueue_missing(connection, content_id, initial=True, transcribe=payload.get("auto_transcribe")):
            result["job_id"] = task
        # Persist the checkpoint with the card so a crash before worker completion is safe.
        connection.execute("UPDATE jobs SET result=? WHERE id=?", (db.pack(result),job_id))
    return result


def valid_segments(segments):
    return isinstance(segments, list) and bool(segments) and all(
        isinstance(cue, dict) and isinstance(cue.get("text"), str) and cue["text"].strip()
        and isinstance(cue.get("start"), (int, float)) and isinstance(cue.get("end"), (int, float))
        and 0 <= cue["start"] < cue["end"] < float("inf") for cue in segments
    )


def full_text(content_id, connection=None):
    query = "SELECT * FROM transcripts WHERE content_id=? AND kind='full'"
    row = (connection.execute(query, (content_id,)).fetchone() if connection else db.one(query, (content_id,)))
    if row:
        try:
            cues = json.loads(row["segments"])
        except (ValueError, TypeError):
            return None
        if valid_segments(cues):
            return {**dict(row), "segments": cues, "language": row["model"] if row["engine"] == "platform" else None}


def empty_transcript_reason(job):
    if job and job["state"] == "done" and job["result"]:
        result = json.loads(job["result"])
        reason = result.get("transcript_outcome") if isinstance(result, dict) else None
        if reason in speech.EMPTY_RESULTS:
            return reason
    if job and job["state"] == "failed" and job["error_code"] == "NO_SPEECH":
        return "NO_SPEECH" if "静音" in (job["error"] or "") else "UNCLEAR_SPEECH"


def completed_empty_transcript(connection, content_id):
    row = connection.execute("""SELECT state,error_code,error,result FROM jobs WHERE dedupe=?
        AND ((state='done' AND json_extract(result,'$.transcript_outcome') IN ('NO_AUDIO_TRACK','NO_SPEECH','UNCLEAR_SPEECH'))
            OR (state='failed' AND error_code='NO_SPEECH'))
        ORDER BY created DESC,rowid DESC LIMIT 1""", ("process:" + content_id,)).fetchone()
    return empty_transcript_reason(row)


def enqueue_missing(connection, content_id, initial=False, *, transcribe=None):
    row = connection.execute("SELECT kind,cover FROM contents WHERE id=?", (content_id,)).fetchone()
    if (row["kind"] == "video" or row["cover"]) and not covers.local_cover(content_id):
        enqueue_content(connection, "cover", content_id)
    if transcribe is None:  # Legacy receipts and a new submission of an already resolved URL.
        transcribe = video_downloads.setting(connection, "auto_transcribe", True)
    if row["kind"] == "video" and not transcribe:
        return
    if (initial or row["kind"] == "video") and not full_text(content_id, connection):
        return enqueue_content(connection, "process", content_id)


def get(content_id):
    row = db.one("SELECT * FROM contents WHERE id=?", (content_id,))
    if row is None:
        raise jobs.JobError("NOT_FOUND", "找不到这条素材。")
    from .media_identity import resolve
    return resolve(row)


def capture_status(content_id, receipt=None):
    card = get(content_id)
    latest = {}
    for job in db.rows("""SELECT * FROM jobs WHERE json_extract(payload,'$.id')=?
                       AND kind IN ('submit','process','cover','video')
                       AND coalesce(dedupe,'') NOT LIKE 'avatar:%' ORDER BY created DESC,rowid DESC""", (content_id,)):
        latest.setdefault(job["kind"], job)
    if receipt:
        latest["submit"] = receipt

    def stage(kind, ready, required=True):
        if not required:
            return {"state": "not_applicable"}
        if ready:
            return {"state": "done"}
        job = latest.get(kind)
        if not job or job["state"] == "done":
            return {"state": "missing"}
        return {key: job[key] for key in ("id", "state", "step", "error_code", "error")}

    resolved = not card["link_pending"] and not card["card_only"]
    video = card["kind"] == "video"
    transcript = full_text(content_id) if video else None
    stages = {
        "info": stage("submit", resolved),
        "cover": stage("cover", covers.local_cover(content_id), video or bool(card["cover"])),
        "transcript": stage("process", transcript, video),
    }
    if video and stages["transcript"]["state"] == "missing":
        submission = latest.get("submit")
        enabled = json.loads(submission["payload"]).get("auto_transcribe") if submission else None
        if enabled is None:
            enabled = db.setting("auto_transcribe" if submission else "auto_transcribe_monitored", bool(submission))
        if not enabled:
            stages["transcript"] = {"state": "off"}
    if transcript:
        stages["transcript"].update({k: transcript[k] for k in ("engine", "language", "model")})
    elif video and (reason := empty_transcript_reason(latest.get("process"))):
        stages["transcript"] = {"state": "done", "outcome": reason}
    states = {part["state"] for part in stages.values()}
    overall = next((s for s in ("failed", "waiting", "running", "queued", "missing") if s in states), "done")
    stages["video"] = stage("video", video_downloads.cached(card), video)
    return {"state": overall, "mode": card["capture_mode"], **stages}


def receipt_status(receipt, row):
    status = {**jobs.with_preview(row), "id": receipt}
    if row.get("content_id"):
        status["capture"] = capture_status(row["content_id"], row)
    return status


def submission(receipt):
    row = receipt_job(receipt)
    return {"job_id": receipt, "saved": True, "content_id": row["content_id"],
            "capture": capture_status(row["content_id"], row)}


def full(content_id):
    from . import work_ai

    result = get(content_id)
    result["saved"] = True
    result["capture"] = capture_status(content_id)
    result["reading"] = reading.state(result)
    result["is_article"] = bool(result.get("article"))
    result["article"] = json.loads(result["article"]) if result.get("article") else None
    if result["article"]:
        article_video.attach(content_id, result["article"]["blocks"])
    result["images"] = json.loads(result["images"])
    if result["kind"] == "image":
        transcript = db.one("SELECT pages FROM image_transcripts WHERE content_id=?", (content_id,))
        result["image_text"] = json.loads(transcript["pages"]) if transcript else None
        task = db.one("SELECT * FROM jobs WHERE dedupe=? ORDER BY created DESC,rowid DESC LIMIT 1", (f"image_text:{content_id}",))
        result["image_text_job"] = jobs.public(task) if task else None
    result["media"] = f"/api/v1/contents/{content_id}/media" if result["capture"]["video"]["state"] == "done" else None
    result["sources"] = db.rows("SELECT kind,agent_id,note,created FROM sources WHERE content_id=?", (content_id,))
    result["brief"] = db.one("SELECT * FROM briefs WHERE content_id=?", (content_id,))
    result["transcript"] = full_text(content_id)
    result["polished"] = db.one("SELECT * FROM polished WHERE content_id=?", (content_id,))
    if result["polished"]:
        result["polished"]["segments"] = json.loads(result["polished"]["segments"])
    result["analyses"] = db.rows("SELECT * FROM analyses WHERE content_id=? ORDER BY created DESC,rowid DESC", (content_id,))
    from .web_delivery import restored_detail, restored_documents
    meta = restored_detail(result)
    if result["kind"] == "video" and result["cloud_member"]:
        summary = (meta.get("summary") or "").strip()
        description = (result["description"] or "").strip()
        result["description_is_summary"] = (
            description == summary if summary
            else bool(db.one(f"SELECT {WEB_DELIVERY} AS delivered FROM contents WHERE id=?", (content_id,))["delivered"])
        )
    result["work_ai"] = work_ai.detail(result, result["transcript"])
    restored_documents(result, meta)
    ai = result["work_ai"]
    if not ai.get("restored") and ai["documents"].get("edited"):
        ai["edition_version"] = work_ai.version_of("edited", ai["documents"]["edited"])
    result["reader_bilingual"] = db.setting("reader_language:" + content_id)
    result["work_chat"] = work_ai.conversation(content_id)
    result["ideas"] = ideas(content_id)
    result["jobs"] = [
        jobs.public(job) for job in db.rows(
            "SELECT * FROM jobs WHERE json_extract(payload,'$.id')=? ORDER BY created DESC,rowid DESC LIMIT 12", (content_id,)
        )
    ]
    result.pop("media_expires")
    return covers.with_local_images(caption_fields(result))


# X stores a complete article on the sharing status, or just its canonical URL
# and the author's intro. Keep structured blocks out of paginated feed responses.
ARTICLE_FIELDS = """article IS NOT NULL AS is_article,
    json_extract(article,'$.intro') AS article_intro,
    json_extract(article,'$.url') AS article_url,
    json_array_length(article,'$.blocks') AS article_blocks"""


def feed_cards(rows):
    rows = [caption_fields(row) for row in rows]
    # Resolve link-only statuses in one query. A platform article number is
    # never a local content ID, and ambiguous matches cannot identify a reader.
    targets = {row["article_url"] for row in rows if row["platform"] == "x"
               and not row["article_blocks"] and row["article_url"]}
    linked = {}
    if targets:
        placeholders = ",".join("?" for _ in targets)
        matches = db.rows(f"""SELECT id, title, cover, description AS post_description,
            body AS post_body, json_extract(article,'$.url') AS article_url
            FROM contents WHERE platform='x' AND article IS NOT NULL
            AND json_array_length(article,'$.blocks')>0 AND {VISIBLE_CONTENT}
            AND json_extract(article,'$.url') IN ({placeholders})""", tuple(targets))
        for match in matches:
            url = match.pop("article_url")
            linked[url] = None if url in linked else match
    for row in rows:
        if row["platform"] == "x" and not row["article_blocks"] and row["article_url"] in linked:
            row["linked_article"] = linked[row["article_url"]]
    from .account_cache import cover_bindings
    bindings = cover_bindings([row["id"] for row in rows])
    return [covers.with_local_images(row, binding=bindings.get(row["id"], {})) for row in rows]


# One row per work, dated by the first explicit save.
SAVED_WORK = f"""(cloud_member=1 OR (favorite=1 AND creator_id IS NULL AND NOT EXISTS(
    SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor')) OR {SHARED_LINK})"""
SAVED_DATE = """coalesce((SELECT min(stamp) FROM (
            SELECT created AS stamp FROM sources WHERE content_id=contents.id AND kind='share'
            UNION ALL SELECT favorited_at WHERE favorite=1)), discovered) AS saved_at"""


def overview_saved():
    # Calendar, full list and daily review share this compact index.
    rows = db.rows(f"""SELECT id,title,platform,author,{SAVED_DATE},cloud_member,kind,
        CASE WHEN instr(title,'#') OR instr(title,'＃') OR title='' THEN description END AS description,
        CASE WHEN instr(title,'#') OR instr(title,'＃') OR title='' THEN body END AS body,
        article IS NOT NULL AS article
        FROM contents WHERE {VISIBLE_CONTENT} AND {SAVED_WORK}
        ORDER BY saved_at DESC,receipt_seq DESC""")
    for row in rows:
        clean = caption_fields(row)
        row["title"] = clean["title"]
        # A video without a title may have only a transcript in the body slot.
        fallback = None if row["kind"] == "video" and not row["article"] else clean["body"]
        row["brief"] = None if row["title"] else clean["description"] or fallback
        for key in ("body", "description", "article", "cloud_member", "kind"):
            row.pop(key)
    return rows


def list_contents(view="all", source="all", limit=100, offset=0, query=""):
    clauses = [VISIBLE_CONTENT]
    args = []
    if view == "today" and source == "manual":
        clauses.append("ignored=0 AND read_at IS NULL")
    elif view == "today":
        clauses.append(PENDING)
        args.append(time.time() - 7 * 86400)
    if view == "assets":
        clauses.append("favorite=1")
    saved = ""
    if view == "saved":
        clauses.append(SAVED_WORK)
        saved = SAVED_DATE + ","
    if view == "collected":
        clauses.append("historical=0 AND ignored=0 AND discovered>=? AND discovered<?")
        args.extend(today_window())
    if view == "read":
        clauses.append("read_at IS NOT NULL AND ignored=0")
    if view == "ignored":
        clauses.append("ignored=1")
    if query:
        clauses.append("(instr(lower(title),lower(?))>0 OR instr(lower(author),lower(?))>0)")
        args.extend((query, query))
    if source == "manual":
        clauses.append(SHARED_LINK)
    elif source in {"share", "monitor"}:
        clauses.append("EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind=?)")
        args.append(source)
    where = " AND ".join(clauses) or "1"
    order = "coalesce(queued_at,discovered)" if view == "today" else "read_at" if view == "read" else "discovered"
    if view == "saved":
        order = "saved_at"
    rows = db.rows(
        f"""SELECT {saved}contents.id,contents.link_pending,contents.cloud_member,{WEB_DELIVERY} AS web_delivery,creator_id,subscription_verified,contents.body AS post_body,contents.description AS post_description,json_extract(contents.images,'$[0]') AS preview_image,{ARTICLE_FIELDS},platform,url,title,author,author_avatar,kind,cover,published,discovered,favorite,ignored,read_at,json_array_length(contents.images) AS image_count,
                    CASE WHEN article IS NOT NULL THEN contents.description ELSE coalesce(briefs.body, nullif(contents.description,''), contents.body) END AS summary, briefs.level,
                    EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share') AS shared,
                    EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor') AS monitored
             FROM contents LEFT JOIN briefs ON briefs.content_id=contents.id
             WHERE {where} ORDER BY {order} DESC,contents.receipt_seq DESC LIMIT ? OFFSET ?""", (*args, limit, offset)
    )
    return feed_cards(rows)


def reindex(connection, content_id):
    content = connection.execute("SELECT * FROM contents WHERE id=?", (content_id,)).fetchone()
    if not content:
        return
    connection.execute("DELETE FROM search_index WHERE content_id=?", (content_id,))
    original = "\n".join(content[key] or "" for key in ("title", "description", "body", "author"))
    for table in ("transcripts", "polished"):
        condition = "AND kind='full'" if table == "transcripts" else ""
        row = connection.execute(f"SELECT segments FROM {table} WHERE content_id=? {condition}", (content_id,)).fetchone()
        if row:
            if table == "transcripts" and not full_text(content_id, connection):
                continue
            original += "\n" + "\n".join(item["text"] for item in json.loads(row["segments"]))
    if content["kind"] == "image":
        image_text = connection.execute("SELECT pages FROM image_transcripts WHERE content_id=?", (content_id,)).fetchone()
        if image_text:
            original += "\n" + "\n".join("".join(lines) for page in json.loads(image_text["pages"]) for lines in page)
    connection.execute("INSERT INTO search_index VALUES (?, 'author', ?)", (content_id, original))
    for table, column, layer in (("briefs", "body", "ai"), ("analyses", "body", "ai"), ("ideas", "text || coalesce(quote, '')", "user")):
        active = " AND deleted IS NULL" if table == "ideas" else ""
        connection.execute(
            f"INSERT INTO search_index SELECT content_id, ?, {column} FROM {table} WHERE content_id=?{active}",
            (layer, content_id),
        )


def search(query, layer=None):
    return _search_rows(query, layer, db.rows)


def _search_rows(query, layer, rows):
    quoted = '"' + query.replace('"', '""') + '"'
    if len(query) >= 3:
        predicate, term = "search_index MATCH ?", quoted
    else:
        predicate, term = "instr(lower(search_index.body),lower(?))>0", query
    result = rows(
        f"""SELECT DISTINCT contents.id,contents.title,contents.platform,search_index.layer
           FROM search_index JOIN contents ON contents.id=search_index.content_id
           WHERE {VISIBLE_CONTENT} AND {predicate} AND (? IS NULL OR layer=?) LIMIT 80""", (term, layer, layer)
    )
    if layer in {None, "user"}:
        result += rows(
            """SELECT id,substr(text,1,80) AS title,NULL AS platform,'idea' AS layer FROM ideas
               WHERE content_id IS NULL AND deleted IS NULL AND kind='idea' AND instr(lower(text),lower(?))>0 LIMIT 35""", (query,)
        )
    return result


def ideas(content_id=None, *, kind=None):
    sql = """SELECT ideas.*,contents.title,contents.platform FROM ideas
             LEFT JOIN contents ON contents.id=ideas.content_id WHERE ideas.deleted IS NULL"""
    where, args = (" AND content_id=?", (content_id,)) if content_id else ("", ())
    if kind:
        where += " AND ideas.kind=?"
        args += (kind,)
    result = db.rows(sql + where + " ORDER BY ideas.created DESC", args)
    by_id = {idea["id"]: idea for idea in result}
    for idea in result:
        idea["comments"] = []
        idea["tags"] = json.loads(idea["tags"])
        idea["anchor"] = json.loads(idea["anchor"]) if idea["anchor"] else None
    for comment in db.rows("""SELECT c.* FROM idea_comments c JOIN ideas ON ideas.id=c.idea_id
                              WHERE ideas.deleted IS NULL""" + where + " ORDER BY c.created DESC, c.rowid DESC", args):
        if comment["idea_id"] in by_id:
            by_id[comment["idea_id"]]["comments"].append(comment)
    return result


def save_idea(connection, content_id, text, quote=None, anchor=None, analysis_id=None, kind="idea", work_turn_id=None, tags=()):
    idea_id = db.uid()
    connection.executemany("INSERT OR IGNORE INTO idea_tag_catalog(name) VALUES (?)", ((tag,) for tag in tags))
    connection.execute(
        "INSERT INTO ideas(id,content_id,text,quote,anchor,analysis_id,kind,created,work_turn_id,tags) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (idea_id, content_id, text, quote, db.pack(anchor) if anchor else None, analysis_id, kind, time.time(), work_turn_id, db.pack(tags)),
    )
    if content_id:
        reindex(connection, content_id)
    return idea_id


def mark(connection, content_id, favorite=None, ignored=None):
    if favorite is not None and connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='delivery_resaves'").fetchone():
        if favorite:
            connection.execute("""INSERT OR IGNORE INTO delivery_resaves(cid,delivery)
                SELECT w.cid,w.id FROM web_delivery w JOIN contents c ON c.id=w.cid
                JOIN sync_objects o ON o.id=w.id AND o.key='post:'||c.id
                WHERE w.cid=? AND w.receipt IS NOT NULL AND c.favorite=0""",(content_id,))
        else:
            connection.execute("DELETE FROM delivery_resaves WHERE cid=?",(content_id,))
    new_favorite = favorite and connection.execute(
        "SELECT 1 FROM contents WHERE id=? AND favorite=0 AND kind='video' AND creator_id IS NULL AND NOT EXISTS (SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor')", (content_id,)).fetchone()
    connection.execute(
        """UPDATE contents SET favorited_at=CASE WHEN ?=0 THEN NULL WHEN ?=1 AND favorite=0 THEN ? ELSE favorited_at END,
           bookmark_explicit=CASE WHEN ? IS NULL THEN bookmark_explicit ELSE 1 END,
           favorite=coalesce(?,favorite), ignored=coalesce(?,ignored) WHERE id=?""",
        (favorite, favorite, time.time(), favorite, favorite, ignored, content_id),
    )
    if new_favorite and video_downloads.setting(connection, "auto_download", False):
        video_downloads.enqueue(connection, content_id, manual=False)


def completed_monitor(connection, job_id):
    row = connection.execute("SELECT new_count FROM monitor_runs WHERE id=? AND error IS NULL", (job_id,)).fetchone()
    if row:
        return {"new_count": row["new_count"]}


async def monitor(job_id, payload):
    identity = payload["id"]
    with db.connect() as connection:
        if result := completed_monitor(connection, job_id):
            return result
        creator = connection.execute("SELECT * FROM creators WHERE id=?", (identity,)).fetchone()
    if not creator or (creator["paused"] and not payload.get("manual")):
        return
    jobs.progress(job_id, "读取博主主页")
    platform = creator["platform"]
    try:
        name, posts, bio, profile_avatar = await platforms.creator_posts(platform, creator["external_id"], creator["url"])
    except jobs.JobError as exc:
        with db.connect(write=True) as connection:
            if result := completed_monitor(connection, job_id):
                return result
            if not connection.execute("SELECT 1 FROM creators WHERE id=? AND (paused=0 OR ?)",
                                      (identity, bool(payload.get("manual")))).fetchone():
                return
            if exc.wait:
                raise
            account = connection.execute(
                "SELECT identity FROM accounts WHERE platform=? AND role='scout'", (platform,)
            ).fetchone()
            account_key = "xapi" if exc.code.startswith("X_API_") else "scout:" + (account[0] or "" if account else "")
            connection.execute(
                "INSERT OR REPLACE INTO monitor_runs(id,creator_id,checked,error,error_code,account_key) VALUES(?,?,?,?,?,?)",
                (job_id, identity, time.time(), exc.message, exc.code, account_key),
            )
        if platform != "youtube" and exc.code in {"CHALLENGE", "LOGIN_REQUIRED", "CREDENTIAL_MISSING"}:
            platforms.record_account(platform, "scout", "attention", error=exc.message)
        raise
    if platform not in {"youtube", "x"}:
        platforms.record_account(platform, "scout", "ok")
    for avatar in ({post.author_avatar for post in posts} | {profile_avatar}) - {None}:
        await covers.cache_avatar(platform, avatar)
    found = 0
    with db.connect(write=True) as connection:
        if result := completed_monitor(connection, job_id):
            return result
        if not connection.execute("SELECT 1 FROM creators WHERE id=? AND (paused=0 OR ?)",
                                  (identity, bool(payload.get("manual")))).fetchone():
            return
        if platform in {"xhs", "bilibili"}:
            avatar = next((post.author_avatar for post in posts if post.author_avatar), None)
            if avatar:
                connection.execute("UPDATE contents SET author_avatar=? WHERE creator_id=? AND author_avatar IS NOT ?",
                                   (avatar, identity, avatar))
        auto_transcribe = db.setting("auto_transcribe_monitored", False)
        for post in posts:
            content_id, created = insert_content(connection, post, identity, not creator["last_success"])
            if content_id is None:
                continue
            if platform == "bilibili" and not created and post.published:
                connection.execute("UPDATE contents SET published=?,author_avatar=coalesce(?,author_avatar) WHERE id=?",
                                   (post.published, post.author_avatar, content_id))
            connection.execute(
                """INSERT INTO sources SELECT ?,?,'monitor',NULL,NULL,?
                   WHERE NOT EXISTS(SELECT 1 FROM sources WHERE content_id=? AND kind='monitor')""",
                (db.uid(), content_id, time.time(), content_id))
            if platform == "douyin":
                connection.execute(
                    """UPDATE contents SET creator_id=?,subscription_verified=1,author=?,
                       cover=coalesce(?,cover),author_avatar=coalesce(?,author_avatar),
                       published=coalesce(?,published) WHERE id=?
                       AND (creator_id IS ? OR subscription_verified=0)""",
                    (identity, post.author or name, post.cover, post.author_avatar, post.published,
                     content_id, identity))
            if post.cover and not covers.local_cover(content_id):
                enqueue_content(connection, "cover", content_id)
            if not created:
                continue
            reindex(connection, content_id)
            connection.execute("UPDATE contents SET card_only=1 WHERE id=?", (content_id,))
            if creator["last_success"]:
                if auto_transcribe:
                    if post.platform in {"xhs", "x", "douyin"}:
                        jobs.enqueue(connection, "monitor_detail", {"id": content_id}, f"monitor_detail:{content_id}")
                    elif post.kind == "video":
                        enqueue_content(connection, "process", content_id)
                found += 1
        connection.execute("INSERT OR REPLACE INTO monitor_runs(id,creator_id,checked,new_count,error) VALUES (?,?,?,?,NULL)",
                           (job_id, identity, time.time(), found))
        connection.execute(
            "UPDATE creators SET name=?,bio=coalesce(?,bio),profile_avatar=coalesce(?,profile_avatar),last_success=?,next_check=? WHERE id=?",
            (name, bio, profile_avatar, time.time(), time.time() + creator["interval_hours"] * 3600, identity),
        )
    return {"new_count": found}


def detail_active(connection, content_id, job_id):
    return connection.execute("""SELECT 1 FROM active_monitor_cards WHERE id=?
        AND NOT EXISTS (SELECT 1 FROM jobs WHERE id=? AND state IN ('done','failed'))""",
        (content_id, job_id)).fetchone()


async def hydrate_card(content_id, *, monitor_job=None):
    content = get(content_id)
    if content["card_only"]:
        if monitor_job:
            with db.connect() as connection:
                if not detail_active(connection, content_id, monitor_job):
                    return
        post = await platforms.get_content(content["url"])
        with db.connect(write=True) as connection:
            if monitor_job and not detail_active(connection, content_id, monitor_job):
                return
            connection.execute(
                """UPDATE contents SET card_only=0,kind=?,body=?,description=?,title=?,author=?,images=?,
                   cover=coalesce(?,cover),article=coalesce(?,article),author_avatar=coalesce(?,author_avatar),
                   capture_mode=CASE WHEN ? AND link_pending=0 THEN 'browser' ELSE capture_mode END
                   WHERE id=? AND card_only=1""",
                (post.kind, post.body, post.description, post.title, post.author, db.pack(post.images),
                 post.cover, db.pack(post.article) if post.article else None, post.author_avatar,
                 bool(post.public_page and post.platform == "douyin" and post.kind == "video"), content_id))
            reindex(connection, content_id)
    return get(content_id)


async def monitor_detail(job_id, payload):
    automatic = not payload.get("manual")
    content = await hydrate_card(payload["id"], monitor_job=job_id if automatic else None)
    if content and content["kind"] == "video":
        with db.connect(write=True) as connection:
            if automatic and not detail_active(connection, content["id"], job_id):
                return
            if not full_text(content["id"], connection):
                enqueue_content(connection, "process", content["id"])
    elif content:
        from . import work_ai
        with db.connect(write=True) as connection:
            if not automatic or detail_active(connection, content["id"], job_id):
                work_ai.enqueue_automatic(connection, content["id"])


async def brief(job_id, payload):
    content = get(payload["id"])
    if db.one("SELECT 1 FROM briefs WHERE content_id=?", (content["id"],)):
        return
    jobs.progress(job_id, "生成情报简介")
    try:
        post = await platforms.get_content(content["url"])
    except jobs.JobError:
        post = None
    if post:
        get(content["id"])
        await covers.cache_avatar(post.platform, post.author_avatar)
    with db.connect(write=True) as connection:
        jobs.require_content(connection, content["id"])
        if post:
            if post.article:
                connection.execute("UPDATE contents SET article=? WHERE id=?", (db.pack(post.article), content["id"]))
            connection.execute(
                """UPDATE contents SET kind=?,body=?,title=?,author=?,description=?,images=?,
                   cover=coalesce(?,cover),author_avatar=coalesce(?,author_avatar) WHERE id=?""",
                (post.kind, post.body, post.title, post.author, post.description, db.pack(post.images),
                 post.cover, post.author_avatar, content["id"]),
            )
        kind = post.kind if post else content["kind"]
        if payload.get("auto_transcribe") and kind == "video" and not full_text(content["id"], connection):
            enqueue_content(connection, "process", content["id"])
        reindex(connection, content["id"])
    raw = (post.body or post.description or post.title) if post else (
        content["body"] or content["description"] or content["title"]
    )
    text, model = raw[:320], None
    try:
        from .delivery_guard import model as checked_model
        model, text = await checked_model(job_id,"brief",llm.complete,"summary", "用原文语言写两三句简介。只输出简介。", raw[:12000])
    except jobs.JobError as exc:
        if exc.code != "LLM_NOT_CONFIGURED":
            raise
    with db.connect(write=True) as connection:
        jobs.require_content(connection, content["id"])
        connection.execute("INSERT OR IGNORE INTO briefs VALUES(?,?,?,?,?)",
                           (content["id"], "metadata", text, model, time.time()))
        reindex(connection, content["id"])


def store_transcript(content_id, engine, model, segments, kind="full"):
    with db.connect(write=True) as connection:
        jobs.require_content(connection, content_id)
        if not valid_segments(segments):
            raise jobs.JobError("INVALID_TRANSCRIPT", "未获得有效文稿。")
        if kind == "full":
            if full_text(content_id, connection):
                return
            connection.execute("DELETE FROM transcripts WHERE content_id=? AND kind='full'", (content_id,))
        connection.execute("INSERT OR IGNORE INTO transcripts VALUES (?,?,?,?,?,?)",
                           (content_id, kind, engine, model, db.pack(segments), time.time()))
        reindex(connection, content_id)


# Overlap network waits without loading multiple Whisper models on the same GPU.
_inference = asyncio.Lock()


async def generate_transcript(job_id, payload, content):
    content_id = content["id"]
    # A previously denied subtitle request is never repeated for a local
    # recovery. If the cache vanishes, stop instead of fetching more media.
    previous = db.one("""SELECT error_code FROM jobs WHERE dedupe=? AND id<>?
                       ORDER BY created DESC,rowid DESC LIMIT 1""", ("process:" + content_id, job_id))
    local_only = payload.get("local_only", False) or bool(previous and previous["error_code"] in {
        "PLATFORM_DENIED", "LOGIN_REQUIRED", "CHALLENGE", "PLATFORM_RATE_LIMIT", "PLATFORM_VERIFICATION"
    } and video_downloads.cached(content))
    subtitle_error = "字幕不可用"
    if local_only:
        captions = []
    else:
        jobs.progress(job_id, "查找平台字幕")
        try:
            captions = await platforms.subtitles(content)
        except jobs.JobError as exc:
            if exc.code == "PLATFORM_DENIED" and video_downloads.cached(content):
                local_only = True
            elif exc.code not in {"SUBTITLE_FAILED", "NO_FORMAT", "PLATFORM_FETCH",
                                  "PLATFORM_TEMPORARY", "MEDIA_UNAVAILABLE"}:
                raise
            subtitle_error = exc.message
            captions = []
    if platforms.usable_captions(captions):
        store_transcript(content_id, "platform", content.get("_subtitle_language"), captions)
    else:
        get(content_id)
        name = await asyncio.to_thread(speech.verified_model)
        if name is None:
            message = ("此视频缺少可用字幕，请启用本地转写。" if speech.available()
                       else "缺少转写引擎或 FFmpeg，请在设置中启用本地转写。")
            raise jobs.JobError("ASR_NOT_CONFIGURED", message, wait=True)
        from .transcription_media import audio_source
        async with audio_source(job_id, content, local_only=local_only,
                                subtitle_error=subtitle_error) as media_file:
            jobs.progress(job_id, "等待本地转写")
            async with _inference:
                get(content_id)
                jobs.progress(job_id, "本地转写")
                try:
                    segments = await speech.transcribe(media_file, name, terms=speech.title_terms(content.get("title")))
                except TimeoutError as exc:
                    raise jobs.JobError("ASR_TIMEOUT", "本地转写超时，文稿未生成。") from exc
                store_transcript(content_id, "mlx-whisper", name, segments)


async def process(job_id, payload):
    content = get(payload["id"])
    content_id = content["id"]
    if content["link_pending"]:
        raise jobs.JobError("INFO_PENDING", "链接已保存，请先补全作品信息。")
    if content["kind"] == "video" and not full_text(content_id):
        try:
            await generate_transcript(job_id, payload, content)
        except jobs.JobError as exc:
            if exc.code not in speech.EMPTY_RESULTS:
                raise
            return {"content_id": content_id, "transcript_outcome": exc.code}
    # Keep legacy light correction separate from edition and overview jobs.
    with db.connect(write=True) as connection:
        enqueue_content(connection, "analyze", content_id)
        from . import work_ai
        if not cloud_host.current.get() or not connection.execute("SELECT 1 FROM delivery_jobs WHERE job=?", (job_id,)).fetchone():
            work_ai.enqueue_automatic(connection, content_id)
    return {"content_id": content_id}


async def analyze(job_id, payload):
    content_id = get(payload["id"])["id"]
    raw = full_text(content_id)
    segments = raw["segments"] if raw else []
    if segments and not db.one("SELECT 1 FROM polished WHERE content_id=?", (content_id,)):
        jobs.progress(job_id, "轻校订原稿")
        polished = []
        needs_review = False
        for start in range(0, len(segments), 30):
            batch = segments[start:start + 30]
            entries = [segment["text"] for segment in batch]
            from .delivery_guard import model
            name, result = await model(job_id, f'polish:{start}', llm.complete,
                "polish", '逐条只加标点、修正明显同音字，保持数量和顺序。返回 JSON 对象 {"segments":["..."]}。',
                db.pack(entries),
            )
            output = llm.object_response(result).get("segments")
            if not isinstance(output, list) or len(output) != len(batch) or any(not isinstance(x, str) for x in output):
                output = entries
                needs_review = True
            for old, text in zip(batch, output):
                a = re.sub(r"[^\w]", "", old["text"])
                b = re.sub(r"[^\w]", "", text)
                if abs(len(a) - len(b)) > max(len(a), 1) * .15 or SequenceMatcher(None, a, b).ratio() < .75:
                    needs_review = True
                    text = old["text"]
                polished.append({**old, "text": text})
        with db.connect(write=True) as connection:
            connection.execute("INSERT OR IGNORE INTO polished VALUES (?,?,?,?,?)",
                               (content_id, db.pack(polished), needs_review, name, time.time()))
            reindex(connection, content_id)
    if cloud_host.current.get() and db.one("SELECT 1 FROM delivery_jobs WHERE job=?", (job_id,)):
        from . import work_ai
        # Never start a second paid step while the first is uncertain.
        with db.connect(write=True) as connection:
            work_ai.enqueue_automatic(connection, content_id)


_cover_cursor = ""


def repair_covers(limit=10):
    global _cover_cursor
    # Cycle through successful jobs in small batches. A failed repair is left
    # visible for manual retry instead of polling an inaccessible platform.
    rows = db.rows("""SELECT c.id FROM contents c JOIN jobs j ON j.dedupe='cover:' || c.id
                     WHERE j.state='done' AND c.historical=0 AND c.ignored=0 AND c.card_only=0
                       AND NOT EXISTS(SELECT 1 FROM jobs n WHERE n.dedupe=j.dedupe AND n.created>j.created)
                       AND c.id>? ORDER BY c.id LIMIT ?""", (_cover_cursor, limit))
    missing = [row["id"] for row in rows if not covers.local_cover(row["id"])]
    _cover_cursor = rows[-1]["id"] if len(rows) == limit else ""
    if missing:
        with db.connect(write=True) as connection:
            for key in missing:
                if connection.execute("SELECT 1 FROM contents WHERE id=?", (key,)).fetchone():
                    enqueue_content(connection, "cover", key)


def schedule():
    from . import cloud_host
    account = cloud_host.current.get()
    if account is None:
        repair_covers()
    now = time.time()
    with db.connect(write=True) as connection:
        for row in connection.execute(
            """SELECT id FROM contents WHERE platform='xhs' AND kind='image' AND historical=0 AND ignored=0 AND card_only=0
               AND NOT EXISTS(SELECT 1 FROM jobs WHERE dedupe='gallery:' || contents.id)
               ORDER BY discovered DESC LIMIT 10"""
        ).fetchall():
            enqueue_content(connection, "gallery", row["id"])
        # Account projections receive images via the scoped asset bridge.
        # Never cascade platform requests while history is in transit.
        cover_scope = """AND NOT EXISTS (SELECT 1 FROM sync_objects s WHERE s.key='post:'||contents.id
            AND coalesce(json_extract(s.data,'$.native_detail'),0)=0)""" if account else ""
        for row in connection.execute(
            f"""SELECT id FROM contents WHERE (kind='video' OR cover IS NOT NULL) AND historical=0 AND card_only=0
               AND ignored=0 {cover_scope} AND NOT EXISTS(SELECT 1 FROM jobs WHERE dedupe='cover:' || contents.id)
               ORDER BY discovered DESC LIMIT 25"""
        ).fetchall():
            enqueue_content(connection, "cover", row["id"])
        for row in connection.execute(
            f"""SELECT contents.id FROM contents JOIN jobs ON jobs.dedupe='cover:' || contents.id
               WHERE platform='douyin' AND contents.kind='video' AND historical=0 AND ignored=0 AND card_only=0
               AND author_avatar IS NULL AND jobs.state='done' {cover_scope}
               AND NOT EXISTS(SELECT 1 FROM jobs AS a WHERE a.dedupe='avatar:' || contents.id)
               ORDER BY discovered DESC LIMIT 10"""
        ).fetchall():
            jobs.enqueue(connection, "cover", {"id": row["id"], "avatar": True}, f"avatar:{row['id']}")
        for row in connection.execute(
            "SELECT id,interval_hours FROM creators WHERE paused=0 AND next_check<=?", (now,)
        ).fetchall():
            enqueue_content(connection, "monitor", row["id"])
            connection.execute("UPDATE creators SET next_check=? WHERE id=?",
                               (now + row["interval_hours"] * 3600, row["id"]))
    video_downloads.cleanup(now)
    video_downloads.schedule()


async def video(job_id, payload):
    content = get(payload["id"])
    if content["kind"] != "video":
        raise jobs.JobError("NOT_VIDEO", "这条素材不包含视频。")
    return await video_downloads.run(job_id, content)


async def selected_analysis(job_id, payload):
    content_id = payload["id"]
    jobs.progress(job_id, "分析选中文字")
    model, result = await llm.complete(
        "analysis", "结合这段原文解释主旨，明确标记推论，避免编造上下文。使用原文语言。",
        payload["text"],
    )
    with db.connect(write=True) as connection:
        connection.execute(
            "INSERT OR IGNORE INTO analyses VALUES (?,?,?,?,?,?,?,?)",
            (job_id, content_id, model, None, model, result, "selection", time.time()),
        )
        reindex(connection, content_id)
    return {"content_id": content_id}
