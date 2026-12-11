import json
import re

BEGIN = "<!-- lgk:begin -->"
END = "<!-- lgk:end -->"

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
