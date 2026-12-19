"""Embed the release Markdown in the staged desktop index."""
import argparse
import plistlib
import re
from datetime import datetime
from pathlib import Path

from lgk.releases import markdown

SLOT = "<!-- desktop release notes -->"


def bundle_release_notes(plist, notes_dir, index, *, check=False):
    with plist.open("rb") as stream:
        version = plistlib.load(stream)["CFBundleShortVersionString"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"Invalid desktop version: {version!r}")
    path = notes_dir / f"v{version}.md"
    date, _, body = path.read_text(encoding="utf-8").partition("\n\n")
    heading = rf"## 灵感库 {re.escape(version)}(?: build \d+)?"
    if not re.fullmatch(heading, body.split("\n", 1)[0]) or not body.partition("\n")[2].strip():
        raise ValueError(f"{path}: expected nonempty release notes headed by 灵感库 {version}")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?", date):
        raise ValueError(f"{path}: expected a release date or UTC publication timestamp")
    datetime.fromisoformat(date)
    html = markdown.render(body)
    article = (
        f'<article class="github-release" data-bundled-release data-update="release-v{version}" '
        f'data-version="v{version}"><time datetime="{date}"></time><div>{html}</div></article>'
    )
    document = index.read_text(encoding="utf-8")
    if check:
        if SLOT in document or document.count(article) != 1:
            raise ValueError(f"{index}: missing or mismatched bundled release v{version}")
    else:
        if document.count(SLOT) != 1:
            raise ValueError(f"{index}: expected one bundled release slot")
        index.write_text(document.replace(SLOT, article), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plist", type=Path)
    parser.add_argument("notes", type=Path)
    parser.add_argument("index", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        bundle_release_notes(args.plist, args.notes, args.index, check=args.check)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"桌面更新日志：{exc}\n")
