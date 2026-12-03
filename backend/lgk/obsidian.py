import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode

from . import db, jobs, library

BEGIN = "<!-- lgk:begin -->"
END = "<!-- lgk:end -->"


def vaults():
    config = Path.home() / "Library/Application Support/obsidian/obsidian.json"
    try:
        vault_list = json.loads(config.read_text()).get("vaults", {})
    except (OSError, ValueError):
        return []
    return [{"name": Path(item["path"]).name, "path": item["path"]}
            for item in vault_list.values() if Path(item["path"]).is_dir()]


def directory(vault, value):
    root = Path(vault).expanduser().resolve()
    target = (root / value).resolve()
    if not root.is_dir() or not target.is_relative_to(root):
        raise jobs.JobError("OBSIDIAN_PATH", "请选择有效的库和库内目录。")
    return target


def sanitize(text):
    return str(text).replace(BEGIN, "&lt;!-- lgk:begin --&gt;").replace(END, "&lt;!-- lgk:end --&gt;")


def quote(text):
    return "\n".join(f"> {line}" for line in sanitize(text).splitlines())


def timestamp(seconds):
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def markdown(content):
    lines = [f"# {sanitize(content['title'])}", "",
             f"作者：{sanitize(content['author'])}", f"原文：<{content['url']}>", ""]
    if content["body"]:
        lines += ["## 作者原文", "", sanitize(content["body"]), ""]
    if content["images"]:
        lines += ["## 原图", ""]
        for number, url in enumerate(content["images"], start=1):
            lines += [f"![图 {number}](<{url}>)", ""]
    for key, title in (("transcript", "原始文稿"), ("polished", "整理文稿")):
        if content[key]:
            lines += [f"## {title}", ""]
            for segment in content[key]["segments"]:
                lines += [f"**{timestamp(segment['start'])}** {sanitize(segment['text'])}", ""]
    if content["analyses"]:
        lines += ["## AI 分析", ""]
        for row in content["analyses"]:
            if row["kind"] == "full":
                body = json.loads(row["body"])
                lines += [f"**{sanitize(row['author'])}**", "", sanitize(body.get("summary", "")), ""]
                for point in body.get("points", []):
                    lines += [f"- {sanitize(point.get('text', ''))}", quote(point["quote"]), ""]
            else:
                lines += [f"**{sanitize(row['author'])}**", "", sanitize(row["body"]), ""]
    if content["ideas"]:
        lines += ["## 我的灵感", ""]
        for idea in content["ideas"]:
            if idea["quote"]:
                lines += [quote(idea["quote"]), ""]
            if idea["analysis_id"]:
                lines += ["*采纳自 AI 建议*", ""]
            if idea["kind"] == "idea":
                lines += [sanitize(idea["text"]), ""]
    return "\n".join(lines).rstrip()


def file_body(content):
    return f"---\nlgk_id: {content['id']}\n---\n\n{BEGIN}\n{markdown(content)}\n{END}\n"


def filename(title):
    title = re.sub(r'[<>:"/\\|?*#\[\]\x00-\x1f]', " ", title)
    return title.strip(" .")[:55] or "灵感素材"


def atomic_write(path, text):
    temp = path.with_name(f".lgk-{db.uid()}.tmp")
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def synced_path(root, content_id):
    record = db.one("SELECT path FROM obsidian_sync WHERE content_id=? AND directory=?",
                    (content_id, str(root)))
    marker = f"lgk_id: {content_id}"
    candidates = []
    if record:
        candidates.append(Path(record["path"]))
    for candidate in [*candidates, *root.rglob("*.md")]:
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(root) or not candidate.is_file():
            continue
        with candidate.open(encoding="utf-8", errors="replace") as stream:
            if marker in stream.read(2048).splitlines():
                return candidate
    return None


def sync(content_id):
    config = db.setting("obsidian")
    if not config:
        return None
    content = library.full(content_id)
    try:
        root = directory(config["vault"], config["assets"])
        root.mkdir(parents=True, exist_ok=True)
        path = synced_path(root, content_id)
        if not content["favorite"] and path is None:
            return None
        if path is None:
            day = time.strftime("%Y-%m-%d", time.localtime(content["discovered"]))
            path = root / f"{day} {filename(content['title'])} {content_id[:8]}.md"
            if path.exists() or path.is_symlink():
                raise jobs.JobError("OBSIDIAN_CONFLICT", "素材文件名已存在，请在库中处理同名文件再重试。")
            output = file_body(content)
        else:
            old = path.read_text(encoding="utf-8")
            start, end = old.find(BEGIN), old.find(END)
            if not 0 <= start < end:
                raise jobs.JobError("OBSIDIAN_CONFLICT", "素材文件缺少托管区标记，请恢复标记后重试。")
            body = markdown(content)
            if not content["favorite"]:
                body = "> 已取消收藏\n\n" + body
            output = old[:start] + f"{BEGIN}\n{body}\n" + old[end:]
        atomic_write(path, output)
    except OSError as exc:
        raise jobs.JobError("OBSIDIAN_WRITE", "无法写入 Obsidian 目录，请检查目录权限后重试。") from exc
    with db.connect(write=True) as connection:
        connection.execute("INSERT OR REPLACE INTO obsidian_sync VALUES(?,?,?,?)",
                           (content_id, str(root), str(path), time.time()))
    return path


async def run_sync(job_id, payload):
    jobs.progress(job_id, "同步到 Obsidian")
    path = sync(payload["id"])
    return {"synced": bool(path)}


def draft(content_id, excerpt=None):
    config = db.setting("obsidian")
    if not config:
        raise jobs.JobError("OBSIDIAN_NOT_CONFIGURED", "请先在设置中选择 Obsidian 库。")
    content = library.get(content_id)
    with db.connect(write=True) as connection:
        library.mark(connection, content_id, favorite=True)
    source = sync(content_id)
    if source is None:
        raise jobs.JobError("OBSIDIAN_WRITE", "未找到已同步的素材。")
    vault = Path(config["vault"]).expanduser().resolve()
    drafts = directory(vault, config["drafts"])
    try:
        drafts.mkdir(parents=True, exist_ok=True)
        path = drafts / f"{filename(content['title'])} {db.uid()[:8]}.md"
        link = source.relative_to(vault).with_suffix("").as_posix()
        with path.open("x", encoding="utf-8") as stream:
            stream.write(f"---\nlgk_source: {content_id}\n---\n\n# {sanitize(content['title'])}\n\n来源：[[{link}]]\n")
            if excerpt:
                stream.write("\n" + quote(excerpt) + "\n")
    except OSError as exc:
        raise jobs.JobError("OBSIDIAN_WRITE", "无法写入草稿目录，请检查权限。") from exc
    uri = "obsidian://open?" + urlencode({"path": str(path)})
    subprocess.run(["open", uri], check=False)
    return {"uri": uri}
