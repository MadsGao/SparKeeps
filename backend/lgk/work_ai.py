"""Document generation and shared source handling."""

import hashlib
import json
import re
import time

from . import db, jobs, llm

CHUNK_SIZE = 10000


def source(content, transcript):
    if transcript and any(block['text'].strip() for block in transcript['segments']):
        return "transcript", transcript["segments"]
    if content.get("image_text"):
        blocks = [{"text": "".join(lines), "page": i + 1} for i, page in enumerate(content["image_text"]) for lines in page if lines]
        if blocks:
            return "image_text", blocks
    body = (content.get("body") or "").strip()
    if content["kind"] != "video" and body:
        return "article", [{"text": p.strip()} for p in re.split(r"\n+", body) if p.strip()]
    # Prefer the existing body/version so saved AI citations keep their indices.
    article = content.get("article")
    if article and content["kind"] != "video":
        if isinstance(article, str):
            article = json.loads(article)
        lines = [line.strip() for b in article.get("blocks", [])
                 if b.get("type") not in ("video", "image")
                 for line in b.get("text", "").split("\n") if line.strip()]
        if lines:
            return "article", [{"text": line} for line in lines]
    description = (content.get("description") or body).strip()
    return "description", [{"text": description}] if description else []


def version_of(kind, blocks):
    return hashlib.sha256(db.pack([kind, blocks]).encode()).hexdigest()


def current_source(content_id, connection=None):
    if connection is None:
        with db.connect() as connection:
            connection.execute("BEGIN")
            return current_source(content_id, connection)
    content = connection.execute("SELECT * FROM contents WHERE id=?", (content_id,)).fetchone()
    if content is None:
        raise jobs.JobError("NOT_FOUND", "找不到这个作品。")
    raw = connection.execute("SELECT segments FROM transcripts WHERE content_id=? AND kind='full'", (content_id,)).fetchone()
    content = dict(content)
    if content["kind"] == "image":
        row = connection.execute("SELECT pages FROM image_transcripts WHERE content_id=?", (content_id,)).fetchone()
        content["image_text"] = json.loads(row["pages"]) if row else None
    return source(content, {"segments": json.loads(raw["segments"])} if raw else None)


def check_version(connection, content_id, version):
    if version_of(*current_source(content_id, connection)) != version:
        raise jobs.JobError("STALE_SOURCE", "作品原文已更新，请重新生成。")


def document_rows(content_id, version):
    rows = db.rows("SELECT kind,body FROM work_ai_documents WHERE content_id=? AND version=?", (content_id, version))
    return {row["kind"]: json.loads(row["body"]) for row in rows}


def translation_source(connection, content_id, kind, blocks, task):
    """Bind a restored request to this profile's durable source and exact edition."""
    from . import cloud_host
    from cloud.desktop_sync import detail as sync_detail
    profile = cloud_host.current.get()
    if not profile:
        return None
    meta = sync_detail.read(connection, content_id)
    if not meta:
        return None
    if kind not in ("article", "transcript") or not blocks:
        raise jobs.JobError("NO_TEXT", "仅有云端临时字幕，请先在本机准备原稿再翻译。")
    version = version_of(kind, blocks)
    edited = None
    remote = False
    if task == "edited_zh":
        row = connection.execute(
            "SELECT body FROM work_ai_documents WHERE content_id=? AND version=? AND kind='edited'",
            (content_id, version)).fetchone()
        if row:
            edited = json.loads(row[0])
        else:
            rich = meta.get("detail") or {}
            try:
                if rich.get("schema") == 1 and rich.get("source") == sync_detail.source_key(kind, blocks):
                    edited = rich.get("edited")
                    remote = True
            except (KeyError, TypeError, ValueError):
                pass
        if not edited or not all(isinstance(p, dict) and isinstance(p.get("text"), str)
                and p["text"].strip() and isinstance(p.get("heading"), str)
                and type(p.get("index")) is int and type(p.get("end_index")) is int
                and 0 <= p["index"] <= p["end_index"] < len(blocks) for p in edited):
            raise jobs.JobError("STALE_EDITED", "整理稿与本机原稿未匹配，请先同步后重试。")
    binding = version_of("manual", [profile.account, profile.library, content_id, version, task, remote, edited])
    # Cloud editions can change independently of the transcript. Never reuse
    # their translations for a different edition, or import them as local edits.
    return binding, edited, binding if remote else version


def verify_translation(connection, content_id, kind, blocks, task, binding):
    source = translation_source(connection, content_id, kind, blocks, task)
    if (source[0] if source else None) != binding:
        raise jobs.JobError("STALE_SOURCE", "原文或整理稿已更新，请重新打开作品再翻译。")
    return source


def enqueue_document(connection, content_id, kind, blocks, task, refresh=False, default_api=False, binding=None, edition_version=None, *, automatic=False):
    version = version_of(kind, blocks)
    dedupe = f"work_document:{content_id}:{version}:{task}"
    if automatic and connection.execute("SELECT 1 FROM jobs WHERE dedupe=?", (dedupe,)).fetchone():
        return
    return jobs.enqueue(connection, "work_document", {
        **({"automatic": True} if automatic else {}),
        "id": content_id, "version": version, "task": task, "refresh": refresh, "default_api": default_api,
        **({"edition_version": edition_version} if edition_version else {}),
        **({"binding": binding} if binding else {}),
    }, dedupe)


def translatable(kind, blocks):
    # A few embedded English words or names should leave a Chinese transcript in its original view.
    sample = " ".join(block["text"] for block in blocks)
    han = len(re.findall(r"[\u3400-\u9fff]", sample))
    words = len(re.findall(r"[A-Za-z]+", sample))
    other = re.search(r"[\u3040-\u30ff\uac00-\ud7af\u0400-\u052f\u0600-\u06ff]", sample)
    return kind in ("transcript", "article") and (bool(other) or words > han) and bool(sample.strip())


def protected_document(connection, content_id, version, task):
    """A regeneration must not detach highlights or invalidate an existing translated edition."""
    if task == "edited" and connection.execute(
        "SELECT 1 FROM work_ai_documents WHERE content_id=? AND version=? AND kind='edited_zh'",
        (content_id, version)
    ).fetchone():
        return True
    if task == "overview":
        return False
    for row in connection.execute(
        "SELECT anchor FROM ideas WHERE content_id=? AND deleted IS NULL AND anchor IS NOT NULL", (content_id,)
    ):
        anchor = json.loads(row[0])
        if not isinstance(anchor, dict):
            continue
        fragments = anchor.get("fragments") or []
        if task == "edited" and not fragments and anchor.get("layer") == "ai":
            return True
        keys = {"edited", "image-edited", "edited_zh"} if task == "edited" else {task}
        if any(isinstance(part, dict) and str(part.get("source")).split(":")[0] in keys for part in fragments):
            return True
    return False


def automatic_tasks(connection, content_id, kind, blocks):
    from . import cloud_host, video_downloads
    from cloud.desktop_sync import detail as sync_detail
    flags = video_downloads.setting(connection, "auto_documents", {})
    if not any(flags.values()) or not blocks or kind == "description":
        return set()
    row = connection.execute("SELECT discovered,historical,ignored,link_pending FROM contents WHERE id=?",
                             (content_id,)).fetchone()
    if not row or any(row[k] for k in ("historical", "ignored", "link_pending")):
        return set()
    meta = sync_detail.read(connection, content_id) if cloud_host.current.get() else {}
    tasks = set()
    for task in ("edited", "overview", "translation"):
        if not flags.get(task) or flags[task] > row["discovered"] or not supports_document(kind, task):
            continue
        if task == "translation" and not translatable(kind, blocks):
            continue
        if task == "overview":
            if meta.get("summary") or connection.execute(
                "SELECT 1 FROM analyses WHERE content_id=? AND kind='full' AND agent_id IS NULL", (content_id,)
            ).fetchone():
                continue
        elif (task == "edited" and (meta.get("detail") or {}).get("edited")) or connection.execute(
            "SELECT 1 FROM work_ai_documents WHERE content_id=? AND kind=?", (content_id, task)
        ).fetchone():
            continue
        if not protected_document(connection, content_id, version_of(kind, blocks), task):
            tasks.add(task)
    return tasks


def enqueue_automatic(connection, content_id):
    kind, blocks = current_source(content_id, connection)
    for task in sorted(automatic_tasks(connection, content_id, kind, blocks)):
        bound = translation_source(connection, content_id, kind, blocks, task) if task == "translation" else None
        enqueue_document(connection, content_id, kind, blocks, task,
                         binding=bound[0] if bound else None, automatic=True)


def detail(content, transcript):
    kind, blocks = source(content, transcript)
    version = version_of(kind, blocks)
    latest = {}
    for row in db.rows(
        """SELECT * FROM jobs WHERE kind='work_document' AND json_extract(payload,'$.id')=?
           AND json_extract(payload,'$.version')=? ORDER BY created DESC""", (content["id"], version)
    ):
        latest.setdefault(json.loads(row["payload"])["task"], jobs.with_preview(row))
    return {
        "source": kind, "version": version, "available": bool(blocks),
        "translatable": translatable(kind, blocks),
        "documents": document_rows(content["id"], version),
        "jobs": latest,
    }


def chunks(entries, limit=CHUNK_SIZE):
    batch, length = [], 0
    for entry in entries:
        size = len(db.pack(entry))
        if batch and length + size > limit:
            yield batch
            batch, length = [], 0
        batch.append(entry)
        length += size
    if batch:
        yield batch


def model_source(blocks):
    for index, block in enumerate(blocks):
        text = block["text"]
        # Text posts can contain a single exceptionally long paragraph.
        for offset in range(0, len(text), CHUNK_SIZE // 2):
            yield {"index": index, "text": text[offset:offset + CHUNK_SIZE // 2]}


def compact(value):
    return re.sub(r"\s+", "", value)


def citation(kind, blocks, candidate):
    if not isinstance(candidate, dict) or not isinstance(candidate.get("quote"), str):
        return None
    quote = candidate["quote"].strip()
    needle = compact(quote)
    if not needle or len(quote) > 500:
        return None
    index = candidate.get("index")
    indexes = [index] if type(index) is int and 0 <= index < len(blocks) else range(len(blocks))
    for start in indexes:
        combined = ""
        for end in range(start, min(start + 8, len(blocks))):
            combined += compact(blocks[end]["text"])
            offset = combined.find(needle)
            if offset < 0:
                continue
            if offset >= len(compact(blocks[start]["text"])):
                break
            return {
                "quote": quote, "source": kind, "index": start, "end_index": end,
                "start": blocks[start].get("start"),
            }
    return None


def nonempty(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ""


async def complete_json(purpose, instruction, data, question=None):
    if question is None:
        model, text = await llm.complete(purpose, instruction, db.pack(data))
    else:
        model, text = await llm.complete(purpose, instruction, db.pack(data), question=question)
    return model, llm.object_response(text)


def json_prefix(text):
    text = text.lstrip()
    return text.partition("\n")[2].lstrip() if text.startswith("```") else text


def string_preview(text, key):
    # Decode only complete escape sequences while the JSON string is still open.
    match = re.match(r'\{\s*"' + key + r'"\s*:\s*"((?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*)', text)
    if match:
        value = json.loads('"' + match[1] + '"')
        return value.encode(errors="ignore").decode().strip()
    return ""


def document_preview(text, task):
    text = json_prefix(text)
    if task == "overview":
        return {"summary": string_preview(text, "summary")[:1800]}
    match = re.match(r'\{\s*"paragraphs"\s*:\s*\[\s*', text)
    if not match:
        return {}
    decoder = json.JSONDecoder()
    offset = match.end()
    paragraphs = []
    while offset < len(text) and text[offset] == "{":
        try:
            row, end = decoder.raw_decode(text, offset)
        except ValueError:
            draft = string_preview(text[offset:], "text")
            if draft:
                paragraphs.append({"heading": "", "text": draft})
            break
        paragraphs.append({"heading": nonempty(row.get("heading"), 150), "text": nonempty(row.get("text"), 12000)})
        separator = re.match(r"\s*,\s*", text[end:])
        if separator is None:
            break
        offset = end + separator.end()
    return {"paragraphs": paragraphs}


async def stream_document(job_id, task, purpose, instruction, blocks):
    last_update = 0

    def on_text(text):
        nonlocal last_update
        now = time.monotonic()
        if now - last_update < .15:
            return
        last_update = now
        preview = document_preview(text, task)
        if preview.get("summary") or preview.get("paragraphs"):
            jobs.previews[job_id] = preview

    model, text = await llm.complete_stream(purpose, instruction, db.pack({"source": list(model_source(blocks))}), on_text)
    return model, llm.object_response(text)


async def context(job_id, blocks, question=None):
    batches = list(chunks(model_source(blocks)))
    if len(batches) <= 1:
        return {"source": batches[0] if batches else []}
    evidence = []
    for number, batch in enumerate(batches, 1):
        jobs.progress(job_id, f"阅读原文 {number}/{len(batches)}")
        _, digest = await complete_json(
            "analysis", '阅读这部分原文，保留观点、例子和论据。存在问题时，优先摘录相关证据。'
            '返回 {"notes":"不超过600字","quotes":[{"index":0,"quote":"复述前先逐字引用原文"}]}，最多四条引语。',
            {"source": batch}, question,
        )
        quotes = digest.get("quotes")
        evidence.append({
            "notes": nonempty(digest.get("notes"), 800),
            "quotes": [
                {"index": row.get("index"), "quote": nonempty(row.get("quote"), 180)}
                for row in quotes[:4] if isinstance(row, dict) and type(row.get("index")) is int
            ] if isinstance(quotes, list) else [],
        })
    while len(db.pack(evidence)) > 28000:
        condensed = []
        for batch in chunks(evidence, limit=24000):
            _, digest = await complete_json(
                "analysis", '合并这些原文笔记，兼顾各部分的观点。保留原文索引与逐字引语。'
                '返回 {"notes":"不超过1600字","quotes":[{"index":0,"quote":"原文"}]}，最多六条引语。',
                {"evidence": batch}, question,
            )
            quotes = digest.get("quotes")
            condensed.append({
                "notes": nonempty(digest.get("notes"), 1600),
                "quotes": [
                    {"index": row.get("index"), "quote": nonempty(row.get("quote"), 180)}
                    for row in quotes[:6] if isinstance(row, dict) and type(row.get("index")) is int
                ] if isinstance(quotes, list) else [],
            })
        evidence = condensed
    return {"evidence": evidence}


async def overview(job_id, content_id, kind, blocks, version, *, automatic=False):
    from . import library

    jobs.progress(job_id, "生成摘要与观点")
    from .delivery_guard import model as checked_model
    model, response = await checked_model(job_id,"overview",stream_document,
        job_id, "overview", "analysis", '用简体中文写两三句摘要，概括作者的主要判断及理由。提取一至五条不同的作者观点，'
        '每条先给一句结论，再解释作者为什么这样说，并附可逐字核对的原语言引文及其开始处的原文 index。提出两个或三个具体、可直接讨论的延伸问题，'
        '围绕论据、应用或创作切入，避免只列关键词。返回 JSON '
        '{"summary":"...","points":[{"text":"一句结论","explanation":"简短解释","index":0,"quote":"原文"}],"topics":["可以直接向 AI 提问的问题？"]}。先输出 summary 字段。',
        blocks,
    )
    summary = nonempty(response.get("summary"), 1800)
    if not summary:
        raise jobs.JobError("LLM_FORMAT", "模型未生成摘要，请重试。")
    points, topics = response.get("points"), response.get("topics")
    topics = [nonempty(topic, 180) for topic in topics[:3]] if isinstance(topics, list) else []
    result = {"summary": summary, "topics": list(dict.fromkeys(filter(None, topics))),
              "points": [], "version": version, "source": kind}
    for point in points[:5] if isinstance(points, list) else []:
        reference = citation(kind, blocks, point)
        text = nonempty(point.get("text"), 1000) if isinstance(point, dict) else ""
        if reference and text:
            result["points"].append({"text": text, "explanation": nonempty(point.get("explanation"), 600), **reference})
    with db.connect(write=True) as connection:
        check_version(connection, content_id, version)
        if automatic and "overview" not in automatic_tasks(connection, content_id, kind, blocks):
            return
        existing = connection.execute(
            "SELECT id,body FROM analyses WHERE content_id=? AND kind='full' AND agent_id IS NULL", (content_id,)
        ).fetchone()
        if existing and not json.loads(existing["body"]).get("version"):
            connection.execute("UPDATE analyses SET kind='historical_full' WHERE id=?", (existing["id"],))
            existing = None
        if existing:
            connection.execute("UPDATE analyses SET author=?,model=?,body=?,created=? WHERE id=?",
                               (model, model, db.pack(result), time.time(), existing["id"]))
        else:
            connection.execute("INSERT INTO analyses VALUES (?,?,?,?,?,?,?,?)",
                               (db.uid(), content_id, model, None, model, db.pack(result), "full", time.time()))
        library.reindex(connection, content_id)


async def translate_article(job_id, blocks):
    # Keep model indices unique across chunks and only store complete paragraphs.
    parts, owners = [], []
    for i, block in enumerate(blocks):
        text = block["text"]
        if re.fullmatch("─{3,}", text):
            continue
        start = 0
        while start < len(text):
            end = min(len(text), start + 2000)
            if end < len(text):
                split = max(text.rfind(c, start + 1000, end) for c in "\n。.!? ")
                if split >= 0:
                    end = split + 1
            part, start = text[start:end], end
            if part.strip():
                parts.append({"text": part})
                owners.append(i)
    if not parts:
        raise jobs.JobError("NO_TEXT", "没有可翻译的正文。")
    def assembled(translated):
        grouped = [[] for _ in blocks]
        for i, part in zip(owners, translated):
            grouped[i].append(part["text"])
        # A partial final paragraph stays hidden until its last piece arrives.
        stop = owners[len(translated)] if len(translated) < len(owners) else len(blocks)
        return [{"text": "".join(group) or block["text"]} for group, block in zip(grouped[:stop], blocks)]

    model, translated = await translate(job_id, parts, assembled, len(blocks))
    return model, assembled(translated)


def edited_pairs(edited, entries):
    result = []
    offset = 0
    for p in edited:
        width = 2 if p["heading"] else 1
        if offset + width > len(entries):
            break
        result.append({**p, "heading": entries[offset]["text"] if width == 2 else "",
                       "text": entries[offset + width - 1]["text"]})
        offset += width
    return result


async def translate(job_id, blocks, assemble=list, total=None, edited=None):
    result = []
    total = total or len(blocks)
    rows = [{"index": i, "text": row["text"]} for i, row in enumerate(blocks)]
    batches = [rows[:1 if not edited or not edited[0]["heading"] else 2]]
    for chunk in chunks(rows[len(batches[0]):], 5000):
        batches.extend(chunk[i:i + 8] for i in range(0, len(chunk), 8))
    jobs.progress(job_id, f"正在翻译文稿 · 0/{total}")
    from .delivery_guard import model as checked_model
    for index, batch in enumerate(batches):
        model, response = await checked_model(job_id, f"translation:{index}", complete_json,
            "polish", '结合前后句准确翻译成简体中文，保留具体语义。输出 {"segments":[{"index":0,"text":"译文"}]}。'
            '每个索引对应一条非空译文，顺序与输入一致，保持已是中文的内容。',
            batch,
        )
        entries = response.get("segments")
        if not isinstance(entries, list) or len(entries) != len(batch) or any(
            not isinstance(entry, dict) or entry.get("index") != row["index"]
            or not nonempty(entry.get("text"), 12000) for entry, row in zip(entries, batch)
        ):
            raise jobs.JobError("LLM_FORMAT", "译文与原文段落未能对齐，请重试。")
        result.extend({**blocks[row["index"]], "text": entry["text"].strip()}
                      for row, entry in zip(batch, entries))
        ready = assemble(result)
        jobs.translation_preview(job_id, {"pairs": ready, "total": total,
                                          **({"editedSource": edited} if edited else {})})
        jobs.progress(job_id, f"正在翻译文稿 · {len(ready)}/{total}")
    return model, result


async def edit(job_id, blocks):
    jobs.progress(job_id, "正在整理文稿")
    from .delivery_guard import model as checked_model
    model, response = await checked_model(job_id, "edited", stream_document,
        job_id, "edited", "polish", '通读全文，用原文语言按作者原先论述顺序整理成可阅读的文稿。'
        '去掉口头填充和重复表达，保留具体例子、推理、转折和限定词。按主题添加简洁的小标题。'
        '返回 JSON {"paragraphs":[{"text":"整理后的段落","heading":"可为空","first":0,"last":1}]}。'
        '按示例顺序输出字段，每段给出原文起止 index，连续覆盖全部原文索引，每个索引只归入一段。相同索引的输入属于同一原文段。',
        blocks,
    )
    result = []
    paragraphs = response.get("paragraphs")
    expected = 0
    for paragraph in paragraphs if isinstance(paragraphs, list) else []:
        if not isinstance(paragraph, dict):
            break
        first, last = paragraph.get("first"), paragraph.get("last")
        text = nonempty(paragraph.get("text"), 12000)
        if type(first) is not int or type(last) is not int or first != expected or not first <= last < len(blocks) or not text:
            break
        result.append({"heading": nonempty(paragraph.get("heading"), 150), "text": text, "index": first,
                       "end_index": last, "start": blocks[first].get("start")})
        expected = last + 1
    else:
        if expected == len(blocks):
            return model, result
    raise jobs.JobError("LLM_FORMAT", "整理稿的来源段落未能对齐，请重试。")


def supports_document(kind, task):
    return task == "overview" or kind == "transcript" or (kind, task) in {
        ("image_text", "edited"), ("article", "translation"),
    }


async def generate(job_id, payload):
    content_id, task = payload["id"], payload["task"]
    kind, blocks = current_source(content_id)
    version = version_of(kind, blocks)
    if version != payload["version"]:
        raise jobs.JobError("STALE_SOURCE", "作品原文已更新，请重新生成。")
    if payload.get("automatic"):
        with db.connect() as connection:
            if task not in automatic_tasks(connection, content_id, kind, blocks):
                return {"content_id": content_id, "skipped": True}
    if not blocks or not supports_document(kind, task):
        raise jobs.JobError("NO_TEXT", "请先准备作品原文。")
    if task == "overview":
        existing = db.one("SELECT body FROM analyses WHERE content_id=? AND kind='full' AND agent_id IS NULL",
                          (content_id,))
        if existing and json.loads(existing["body"]).get("version") == version and not payload.get("refresh"):
            return {"content_id": content_id}
        await overview(job_id, content_id, kind, blocks, version, automatic=payload.get("automatic"))
    else:
        documents = document_rows(content_id, version)
        storage_version = version
        if task in ("translation", "edited_zh"):
            with db.connect() as connection:
                bound = verify_translation(connection, content_id, kind, blocks, task, payload.get("binding"))
            if bound and task == "edited_zh":
                _, documents["edited"], storage_version = bound
                if storage_version != version:
                    documents.pop(task, None)
                    documents.update(document_rows(content_id, storage_version))
        if task in documents and not payload.get("refresh"):
            return {"content_id": content_id}
        if payload.get("refresh"):
            with db.connect() as connection:
                if protected_document(connection, content_id, version, task):
                    raise jobs.JobError("DOCUMENT_PROTECTED", "已有标注或配套译文，已保留现有文稿。")
        if task == "edited":
            model, result = await edit(job_id, blocks)
        elif task == "translation":
            model, result = await (translate_article if kind == "article" else translate)(job_id, blocks)
        else:
            if "edited" not in documents:
                raise jobs.JobError("NO_EDITED", "请先生成 AI 整理稿。")
            edited = documents["edited"]
            if payload.get("edition_version") and version_of("edited", edited) != payload["edition_version"]:
                raise jobs.JobError("STALE_EDITED", "整理稿已更新，请重新打开作品。")
            entries = [{"text": text} for p in edited for text in (p["heading"], p["text"]) if text]
            model, entries = await translate(job_id, entries, lambda rows: edited_pairs(edited, rows),
                                             len(edited), edited)
            result = edited_pairs(edited, entries)
        with db.connect(write=True) as connection:
            check_version(connection, content_id, version)
            if payload.get("automatic") and task not in automatic_tasks(connection, content_id, kind, blocks):
                return {"content_id": content_id, "skipped": True}
            if payload.get("refresh") and protected_document(connection, content_id, version, task):
                raise jobs.JobError("DOCUMENT_PROTECTED", "已有标注或配套译文，已保留现有文稿。")
            if task in ("translation", "edited_zh"):
                verify_translation(connection, content_id, kind, blocks, task, payload.get("binding"))
            if task == "edited_zh" and storage_version == version:
                latest = connection.execute(
                    "SELECT body FROM work_ai_documents WHERE content_id=? AND version=? AND kind='edited'",
                    (content_id, version),
                ).fetchone()
                if latest is None or json.loads(latest["body"]) != edited:
                    raise jobs.JobError("STALE_EDITED", "整理稿已更新，请重新翻译。")
            connection.execute("""INSERT INTO work_ai_documents VALUES (?,?,?,?,?)
                               ON CONFLICT(content_id,version,kind) DO UPDATE SET body=excluded.body,model=excluded.model""",
                               (content_id, storage_version, task, db.pack(result), model))
    return {"content_id": content_id}


# Compatibility for older integrations. Document generation never loads chat tools.
def conversation(content_id=None, *, chat_id=None):
    from .work_chat import conversation as history
    return history(content_id, chat_id=chat_id)


async def answer(job_id, payload):
    from .work_chat import answer as respond
    return await respond(job_id, payload)
