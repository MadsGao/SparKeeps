"""Optional runtimes pinned by the installed desktop application."""
import asyncio
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from . import db, jobs

manifest_path = os.environ.get("LGK_COMPONENT_MANIFEST")
manifest = json.loads(Path(manifest_path).read_text()) if manifest_path else {}
root = Path(os.environ.get("LGK_COMPONENT_ROOT", db.DATA / "components"))
installation_lock = asyncio.Lock()
groups = {"capture": ("driver", "browser"), "driver": ("driver",), "asr": ("asr",)}


def path(name):
    return root / name / manifest[name]["sha256"]


def ready(name):
    return not manifest or (path(name) / ".complete").is_file()


def require(group):
    if any(not ready(name) for name in groups[group]):
        raise jobs.JobError("COMPONENT_" + group.upper(), "等待安装功能组件", wait=True)


def status():
    return {name: {"bytes": entry["bytes"], "installed": ready(name),
                   "downloaded": entry["bytes"] if ready(name) else partial_size(name)}
            for name, entry in manifest.items()}


def partial_size(name):
    part = path(name).with_suffix(".part")
    return part.stat().st_size if part.exists() else 0


def install_one(name, report):
    if ready(name):
        return
    entry = manifest[name]
    if tuple(map(int, platform.mac_ver()[0].split(".")[:2])) < tuple(map(int, entry["minimum"].split("."))):
        raise jobs.JobError("COMPONENT_SYSTEM", "此组件需要 macOS " + entry["minimum"])
    target = path(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    offset = partial_size(name)
    size = entry["bytes"]
    if offset > size:
        part.unlink()
        offset = 0
    if shutil.disk_usage(target.parent).free < size - offset:
        raise jobs.JobError("DISK_SPACE", "下载空间不足，清理空间后可继续")
    if offset < size:
        request = urllib.request.Request(entry["url"], headers={"Range": f"bytes={offset}-"} if offset else {})
        with urllib.request.urlopen(request, timeout=45) as stream:
            resume = offset and stream.status == 206
            if resume and not stream.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                raise OSError("断点位置不匹配")
            with part.open("ab" if resume else "wb") as out:
                while chunk := stream.read(1024 * 1024):
                    out.write(chunk)
                    report(f"正在下载 {name} · {out.tell() * 100 // size}%")
                    if out.tell() > size:
                        break
    with part.open("rb") as stream:
        valid = part.stat().st_size == size and hashlib.file_digest(stream, "sha256").hexdigest() == entry["sha256"]
    if not valid:
        if part.stat().st_size < size:
            raise OSError("下载未完成")
        part.unlink()
        raise jobs.JobError("COMPONENT_CHECKSUM", "组件校验失败，请重新下载")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp) / "runtime"
        folder.mkdir()
        with tarfile.open(part) as archive:
            archive.extractall(folder, filter="data")
        if name == "driver":
            command = [folder / "driver/node", folder / "driver/package/cli.js", "--version"]
        elif name == "browser":
            binary = next(folder.glob("chromium-*/*/*.app/Contents/MacOS/*"))
            command = [binary, "--version"]
        else:
            command = [sys.executable, "-B", "-c", "import mlx_whisper,mlx.core as mx; mx.eval(mx.array([1]))"]
        subprocess.run(command, check=True, timeout=45, env={**os.environ,"PYTHONPATH":str(folder)},
                       stdout=subprocess.DEVNULL)
        (folder / ".complete").touch()
        folder.rename(target)
    part.unlink()


async def install(job_id, payload):
    group = payload["group"]
    try:
        async with installation_lock:
            for name in groups[group]:
                await asyncio.to_thread(install_one, name, lambda step: jobs.progress(job_id, step))
    except (OSError, tarfile.TarError, subprocess.SubprocessError, StopIteration) as exc:
        raise jobs.JobError("COMPONENT_INSTALL", "组件安装未完成，请检查网络和磁盘空间后重试") from exc
    with db.connect(write=True) as connection:
        for key, names in groups.items():
            if all(ready(n) for n in names):
                connection.execute(
                    "UPDATE jobs SET state='queued',due=0,error_code=NULL,error=NULL "
                    "WHERE kind!='login' AND state='waiting' AND error_code=?",
                    ("COMPONENT_" + key.upper(),))
