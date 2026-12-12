import json
import re
import time
from dataclasses import asdict
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from . import article_video, covers, db, jobs, llm, platforms, reading, speech


PENDING = "ignored=0 AND read_at IS NULL AND (historical=0 OR queued_at IS NOT NULL) AND coalesce(queued_at,discovered)>=?"
SHARED_LINK = "EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share')"
VISIBLE_CONTENT = """(subscription_verified=1 OR favorite=1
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
    values = asdict(data)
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


def enqueue_content(connection, kind, content_id):
    return jobs.enqueue(connection, kind, {"id": content_id}, f"{kind}:{content_id}")


def submit_url(url, agent_id=None, note=None):
    clean = url.strip()
    if len(clean) > 4096:
        raise jobs.JobError("UNSUPPORTED_LINK", "分享链接过长。")
    platforms.identify(clean)
    return jobs.submit("submit", {"url": clean, "agent_id": agent_id, "note": note})


async def resolve_job(job_id, payload):
    source = db.one("SELECT content_id FROM sources WHERE id=?", (job_id,))
    if source:
        return {"content_id": source["content_id"]}
    jobs.progress(job_id, "识别与获取作品")
    post = await platforms.get_content(payload["url"])
    await covers.cache_avatar(post.platform, post.author_avatar)
    with db.connect(write=True) as connection:
        content_id, _ = insert_content(connection, post)
        connection.execute(
            """UPDATE contents SET card_only=0, discovered=CASE WHEN historical=1 THEN ? ELSE discovered END, historical=0, url=?, kind=?, description=?, body=?, images=?,
                      author=?, title=?, cover=coalesce(?,cover), published=coalesce(?,published),
                      author_avatar=coalesce(?,author_avatar) WHERE id=?""",
            (time.time(), post.url, post.kind, post.description, post.body, db.pack(post.images), post.author,
             post.title, post.cover, post.published, post.author_avatar, content_id),
        )
        if post.article:
            connection.execute("UPDATE contents SET article=? WHERE id=?", (db.pack(post.article), content_id))
        connection.execute("INSERT INTO sources VALUES (?,?,?,?,?,?)",
                           (job_id, content_id, "share", payload["agent_id"], payload["note"], time.time()))
        reindex(connection, content_id)
        if post.platform == "xhs" and post.kind == "image":
            enqueue_content(connection, "gallery", content_id)
        if post.platform == "bilibili" and not covers.local_cover(content_id):
            enqueue_content(connection, "cover", content_id)
        result = {"content_id": content_id}
        if not connection.execute(
            "SELECT 1 FROM transcripts WHERE content_id=? AND kind='full'", (content_id,)
        ).fetchone():
            result["job_id"] = enqueue_content(connection, "process", content_id)
    return result


def get(content_id):
    row = db.one("SELECT * FROM contents WHERE id=?", (content_id,))
    if row is None:
        raise jobs.JobError("NOT_FOUND", "找不到这条素材。")
    return row


def full(content_id):
    from . import work_ai

    result = get(content_id)
    result["reading"] = reading.state(result)
    result["is_article"] = bool(result.get("article"))
    result["article"] = json.loads(result["article"]) if result.get("article") else None
    if result["article"]:
        article_video.attach(content_id, result["article"]["blocks"])
    result["images"] = json.loads(result["images"])
    if result["kind"] == "image":
        transcript = db.one("SELECT pages FROM image_transcripts WHERE content_id=?", (content_id,))
        result["image_text"] = json.loads(transcript["pages"]) if transcript else None
        task = db.one("SELECT * FROM jobs WHERE dedupe=? ORDER BY created DESC LIMIT 1", (f"image_text:{content_id}",))
        result["image_text_job"] = jobs.public(task) if task else None
    result["media"] = f"/api/v1/contents/{content_id}/media" if result["media"] else None
    result["sources"] = db.rows("SELECT kind,agent_id,note,created FROM sources WHERE content_id=?", (content_id,))
    result["brief"] = db.one("SELECT * FROM briefs WHERE content_id=?", (content_id,))
    for key, table, filters in (("transcript", "transcripts", "AND kind='full'"), ("polished", "polished", "")):
        row = db.one(f"SELECT * FROM {table} WHERE content_id=? {filters}", (content_id,))
        if row:
            row["segments"] = json.loads(row["segments"])
        result[key] = row
    result["analyses"] = db.rows("SELECT * FROM analyses WHERE content_id=? ORDER BY created DESC", (content_id,))
    result["work_ai"] = work_ai.detail(result, result["transcript"])
    result["work_chat"] = work_ai.conversation(content_id)
    result["ideas"] = ideas(content_id)
    result["jobs"] = [
        jobs.public(job) for job in db.rows(
            "SELECT * FROM jobs WHERE json_extract(payload,'$.id')=? ORDER BY created DESC LIMIT 12", (content_id,)
        )
    ]
    result.pop("media_expires")
    return covers.with_local_images(result)


# X stores a complete article on the sharing status, or just its canonical URL
# and the author's intro. Keep structured blocks out of paginated feed responses.
ARTICLE_FIELDS = """article IS NOT NULL AS is_article,
    json_extract(article,'$.intro') AS article_intro,
    json_extract(article,'$.url') AS article_url,
    json_array_length(article,'$.blocks') AS article_blocks"""


def feed_cards(rows):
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
    return [covers.with_local_images(row) for row in rows]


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
    rows = db.rows(
        f"""SELECT contents.id,creator_id,subscription_verified,contents.body AS post_body,contents.description AS post_description,json_extract(contents.images,'$[0]') AS preview_image,{ARTICLE_FIELDS},platform,url,title,author,author_avatar,kind,cover,published,discovered,favorite,ignored,read_at,json_array_length(contents.images) AS image_count,
                    CASE WHEN article IS NOT NULL THEN contents.description ELSE coalesce(briefs.body, nullif(contents.description,''), contents.body) END AS summary, briefs.level,
                    EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share') AS shared,
                    EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor') AS monitored
             FROM contents LEFT JOIN briefs ON briefs.content_id=contents.id
             WHERE {where} ORDER BY {order} DESC,contents.id LIMIT ? OFFSET ?""", (*args, limit, offset)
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
    quoted = '"' + query.replace('"', '""') + '"'
    if len(query) >= 3:
        predicate, term = "search_index MATCH ?", quoted
    else:
        predicate, term = "instr(lower(body),lower(?))>0", query
    result = db.rows(
        f"""SELECT DISTINCT contents.id,contents.title,contents.platform,search_index.layer
           FROM search_index JOIN contents ON contents.id=search_index.content_id
           WHERE {VISIBLE_CONTENT} AND {predicate} AND (? IS NULL OR layer=?) LIMIT 80""", (term, layer, layer)
    )
    if layer in {None, "user"}:
        result += db.rows(
            """SELECT id,substr(text,1,80) AS title,NULL AS platform,'idea' AS layer FROM ideas
               WHERE content_id IS NULL AND deleted IS NULL AND kind='idea' AND instr(lower(text),lower(?))>0 LIMIT 35""", (query,)
        )
    return result


def ideas(content_id=None):
    sql = """SELECT ideas.*,contents.title,contents.platform FROM ideas
             LEFT JOIN contents ON contents.id=ideas.content_id WHERE ideas.deleted IS NULL"""
    where, args = (" AND content_id=?", (content_id,)) if content_id else ("", ())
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
    connection.execute(
        """UPDATE contents SET favorited_at=CASE WHEN ?=0 THEN NULL WHEN ?=1 AND favorite=0 THEN ? ELSE favorited_at END,
           favorite=coalesce(?,favorite), ignored=coalesce(?,ignored) WHERE id=?""",
        (favorite, favorite, time.time(), favorite, ignored, content_id),
    )


async def monitor(job_id, payload):
    identity = payload["id"]
    creator = db.one("SELECT * FROM creators WHERE id=?", (identity,))
    if not creator or (creator["paused"] and not payload.get("manual")):
        return
    jobs.progress(job_id, "读取博主主页")
    platform = creator["platform"]
    try:
        name, posts, bio, profile_avatar = await platforms.creator_posts(platform, creator["external_id"], creator["url"])
    except jobs.JobError as exc:
        if exc.wait:
            raise
        with db.connect(write=True) as connection:
            if not connection.execute("SELECT 1 FROM creators WHERE id=?", (identity,)).fetchone():
                return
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
        if connection.execute("SELECT 1 FROM monitor_runs WHERE id=? AND error IS NULL", (job_id,)).fetchone():
            return {"new_count": 0}
        if not connection.execute("SELECT 1 FROM creators WHERE id=?", (identity,)).fetchone():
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


async def hydrate_card(content_id):
    content = get(content_id)
    if content["card_only"]:
        post = await platforms.get_content(content["url"])
        with db.connect(write=True) as connection:
            connection.execute(
                """UPDATE contents SET card_only=0,kind=?,body=?,description=?,title=?,author=?,images=?,
                   cover=coalesce(?,cover),article=coalesce(?,article),author_avatar=coalesce(?,author_avatar)
                   WHERE id=? AND card_only=1""",
                (post.kind, post.body, post.description, post.title, post.author, db.pack(post.images),
                 post.cover, db.pack(post.article) if post.article else None, post.author_avatar, content_id))
            reindex(connection, content_id)
    return get(content_id)


async def monitor_detail(job_id, payload):
    content = await hydrate_card(payload["id"])
    if content["kind"] == "video":
        with db.connect(write=True) as connection:
            if not connection.execute("SELECT 1 FROM transcripts WHERE content_id=? AND kind='full'", (content["id"],)).fetchone():
                enqueue_content(connection, "process", content["id"])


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
        await covers.cache_avatar(post.platform, post.author_avatar)
    with db.connect(write=True) as connection:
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
        if payload.get("auto_transcribe") and kind == "video" and not connection.execute(
            "SELECT 1 FROM transcripts WHERE content_id=? AND kind='full'", (content["id"],)
        ).fetchone():
            enqueue_content(connection, "process", content["id"])
        reindex(connection, content["id"])
    raw = (post.body or post.description or post.title) if post else (
        content["body"] or content["description"] or content["title"]
    )
    text, model = raw[:320], None
    try:
        model, text = await llm.complete("summary", "用原文语言写两三句简介。只输出简介。", raw[:12000])
    except jobs.JobError as exc:
        if exc.code != "LLM_NOT_CONFIGURED":
            raise
    with db.connect(write=True) as connection:
        connection.execute("INSERT OR IGNORE INTO briefs VALUES(?,?,?,?,?)",
                           (content["id"], "metadata", text, model, time.time()))
        reindex(connection, content["id"])


def store_transcript(content_id, engine, model, segments, kind="full"):
    with db.connect(write=True) as connection:
        connection.execute("INSERT OR IGNORE INTO transcripts VALUES (?,?,?,?,?,?)",
                           (content_id, kind, engine, model, db.pack(segments), time.time()))
        reindex(connection, content_id)


async def process(job_id, payload):
    content = get(payload["id"])
    content_id = content["id"]
    if content["kind"] == "video" and not db.one(
        "SELECT 1 FROM transcripts WHERE content_id=? AND kind='full'", (content_id,)
    ):
        jobs.progress(job_id, "查找平台字幕")
        captions = await platforms.subtitles(content)
        if captions:
            store_transcript(content_id, "platform", None, captions)
        else:
            name = speech.verified_model()
            if name is None:
                raise jobs.JobError("ASR_NOT_CONFIGURED", "此视频缺少可用字幕，请启用本地转写。", wait=True)
            media_file = await platforms.prepare_video(job_id, content, audio_only=True)
            jobs.progress(job_id, "本地转写")
            segments = await speech.transcribe(media_file, name)
            store_transcript(content_id, "mlx-whisper", name, segments)
            if media_file.name == "audio.m4a":
                media_file.unlink(missing_ok=True)
    with db.connect(write=True) as connection:
        if content["kind"] == "video":
            media_path = db.DATA / "media" / content_id / "video.mp4"
            if media_path.is_file():
                days = db.setting("cache_days", 7)
                connection.execute("UPDATE contents SET media=?,media_expires=? WHERE id=?",
                                   (media_path.name, time.time() + days * 86400 if days else None, content_id))
        enqueue_content(connection, "analyze", content_id)
    return {"content_id": content_id}


async def analyze(job_id, payload):
    from . import work_ai

    content = get(payload["id"])
    content_id = content["id"]
    raw = db.one("SELECT segments FROM transcripts WHERE content_id=? AND kind='full'", (content_id,))
    segments = json.loads(raw["segments"]) if raw else []
    source_kind, blocks = work_ai.source(content, {"segments": segments} if segments else None)
    if blocks:
        with db.connect(write=True) as connection:
            work_ai.enqueue_document(connection, content_id, source_kind, blocks, "overview")
    if segments and not db.one("SELECT 1 FROM polished WHERE content_id=?", (content_id,)):
        jobs.progress(job_id, "整理文稿")
        polished = []
        needs_review = False
        for start in range(0, len(segments), 30):
            batch = segments[start:start + 30]
            entries = [segment["text"] for segment in batch]
            name, result = await llm.complete(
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


def schedule():
    now = time.time()
    with db.connect(write=True) as connection:
        for row in connection.execute(
            """SELECT id FROM contents WHERE platform='xhs' AND kind='image' AND historical=0 AND ignored=0 AND card_only=0
               AND NOT EXISTS(SELECT 1 FROM jobs WHERE dedupe='gallery:' || contents.id)
               ORDER BY discovered DESC LIMIT 10"""
        ).fetchall():
            enqueue_content(connection, "gallery", row["id"])
        for row in connection.execute(
            """SELECT id FROM contents WHERE platform IN ('douyin','bilibili') AND kind='video' AND historical=0 AND card_only=0
               AND ignored=0 AND NOT EXISTS(SELECT 1 FROM jobs WHERE dedupe='cover:' || contents.id)
               ORDER BY discovered DESC LIMIT 25"""
        ).fetchall():
            enqueue_content(connection, "cover", row["id"])
        for row in connection.execute(
            """SELECT contents.id FROM contents JOIN jobs ON jobs.dedupe='cover:' || contents.id
               WHERE platform='douyin' AND contents.kind='video' AND historical=0 AND ignored=0 AND card_only=0
               AND author_avatar IS NULL AND jobs.state='done'
               AND NOT EXISTS(SELECT 1 FROM jobs AS a WHERE a.dedupe='avatar:' || contents.id)
               ORDER BY discovered DESC LIMIT 10"""
        ).fetchall():
            jobs.enqueue(connection, "cover", {"id": row["id"]}, f"avatar:{row['id']}")
        for row in connection.execute(
            "SELECT id,interval_hours FROM creators WHERE paused=0 AND next_check<=?", (now,)
        ).fetchall():
            enqueue_content(connection, "monitor", row["id"])
            connection.execute("UPDATE creators SET next_check=? WHERE id=?",
                               (now + row["interval_hours"] * 3600, row["id"]))
    expired = db.rows(
        """SELECT id,media FROM contents WHERE media IS NOT NULL AND media_expires<=?
           AND NOT EXISTS (SELECT 1 FROM jobs WHERE state='running' AND dedupe IN
                           ('process:' || contents.id, 'video:' || contents.id))""", (now,)
    )
    for row in expired:
        path = db.DATA / "media" / row["id"] / row["media"]
        path.unlink(missing_ok=True)
        with db.connect(write=True) as connection:
            connection.execute("UPDATE contents SET media=NULL,media_expires=NULL WHERE id=?", (row["id"],))


async def video(job_id, payload):
    content = get(payload["id"])
    if content["kind"] != "video":
        raise jobs.JobError("NOT_VIDEO", "这条素材不包含视频。")
    path = await platforms.prepare_video(job_id, content)
    days = db.setting("cache_days", 7)
    with db.connect(write=True) as connection:
        connection.execute("UPDATE contents SET media=?,media_expires=? WHERE id=?",
                           (path.name, time.time() + days * 86400 if days else None, content["id"]))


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
