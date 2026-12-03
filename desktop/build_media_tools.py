"""Collect the FFmpeg executables and their non-system dynamic libraries."""
import re
import shutil
import subprocess
import sys
from pathlib import Path


def run(*args):
    return subprocess.check_output(args, text=True)


destination = Path(sys.argv[1])
destination.mkdir()
libraries = {}
for tool in ("ffmpeg", "ffprobe"):
    source = shutil.which(tool)
    if source is None:
        raise SystemExit(f"Missing {tool}")
    libraries[tool] = Path(source).resolve()

pending = list(libraries)
while pending:
    name = pending.pop()
    source = libraries[name]
    target = destination / name
    shutil.copyfile(source, target)
    target.chmod(0o755)
    subprocess.run(["codesign", "--remove-signature", target], check=True)
    changes = []
    for line in run("otool", "-L", target).splitlines()[1:]:
        match = re.match(r"\s+(/opt/homebrew/.+) \(compatibility version ", line)
        if not match:
            continue
        original = match[1]
        dependency = Path(original).resolve()
        if dependency == source:
            changes.extend(("-id", f"@loader_path/{name}"))
            continue
        filename = Path(original).name
        if filename not in libraries:
            libraries[filename] = dependency
            pending.append(filename)
        elif libraries[filename] != dependency:
            raise SystemExit(f"Conflicting libraries for {filename}")
        changes.extend(("-change", original, f"@loader_path/{filename}"))
    if changes:
        subprocess.run(["install_name_tool", *changes, target], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", target], check=True, capture_output=True)
