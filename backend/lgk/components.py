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
from .runtime_integrity import CFT_PAIR, CFT_TREE, tree_hash, driver_revision, verify_runtime

manifest_path = os.environ.get("LGK_COMPONENT_MANIFEST")
manifest = json.loads(Path(manifest_path).read_text()) if manifest_path else {}
root = Path(os.environ.get("LGK_COMPONENT_ROOT", db.DATA / "components"))
installation_lock = asyncio.Lock()
groups = {"capture": ("driver", "browser"), "driver": ("driver", "browser"), "asr": ("asr",)}


def path(name):
    return root / name / manifest[name]["sha256"]


# Only legacy ASR archives may reuse a digest computed during this installation.
_verified = {}


def compatible(name):
    entry = manifest[name]
    minimum = tuple(map(int, entry["minimum"].split(".")))
    system = tuple(map(int, platform.mac_ver()[0].split(".")[:2]))
    return system >= minimum and entry.get("arch", platform.machine()) == platform.machine()


def ready(name):
    if not manifest:
        return True
    if name not in manifest or not compatible(name):
        return False
    entry = manifest[name]
    folder = path(name)
    expected = entry.get("tree") or (_verified.get(folder) if name == "asr" else None)
    if name == "browser" and expected != CFT_TREE:
        return False
    if not expected:
        return False
    # A build may change gzip headers without changing the pinned runtime.
    for candidate in [folder, *(p for p in folder.parent.glob("*/") if p != folder and len(p.name) == 64)]:
        if candidate.is_symlink() or not (candidate / ".complete").is_file():
            continue
        try:
            if tree_hash(candidate, installed_browser=name == "browser") == expected:
                if candidate != folder:
                    _reuse[folder] = candidate
                else:
                    _reuse.pop(folder, None)
                return True
        except (OSError, RuntimeError, ValueError):
            continue
    return False


_reuse = {}


def runtime(name):
    folder = path(name)
    return _reuse.get(folder, folder)


def check_pair():
    if manifest and (any(manifest.get(name, {}).get("version") != CFT_PAIR
                         or manifest[name].get("arch") != "arm64" or not manifest[name].get("tree")
                         for name in groups["capture"]) or manifest["browser"]["tree"] != CFT_TREE):
        raise jobs.JobError("COMPONENT_VERSION", "浏览器组件版本不匹配，请更新应用。")


def require(group):
    if group != "asr":
        check_pair()
    if any(not ready(name) for name in groups[group]):
        raise jobs.JobError("COMPONENT_" + group.upper(), "等待下载浏览器组件" if group != "asr" else "等待安装转写组件", wait=True)


def status():
    result = {}
    for name, entry in manifest.items():
        installed = ready(name)
        result[name] = {"bytes": entry["bytes"], "installed": installed, "version": entry["version"],
                        "downloaded": entry["bytes"] if installed else partial_size(name)}
    return result


def partial_size(name):
    part = path(name).with_suffix(".part")
    try:
        size = part.stat().st_size
    except FileNotFoundError:
        return 0
    return size


def trusted_binary(name, folder, version, driver):
    try:
        browser_version = driver_revision(driver)[1] if name == "browser" else None
        return verify_runtime(name, folder, version, browser_version)
    except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as exc:
        raise jobs.JobError("COMPONENT_SIGNATURE", "浏览器组件未通过安全校验，已停止使用。请更新灵感库和浏览器组件。") from exc


def install_one(name, report):
    if ready(name):
        return
    entry = manifest[name]
    if not compatible(name):
        raise jobs.JobError("COMPONENT_SYSTEM", "此组件需要 macOS " + entry["minimum"])
    target = path(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    if part.is_symlink() or (part.exists() and (not part.is_file() or part.stat().st_nlink != 1)):
        raise jobs.JobError("COMPONENT_CHECKSUM", "组件临时文件异常，已停止安装。")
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
                    label = "转写组件" if name == "asr" else "浏览器组件"
                    report(f"正在下载{label} · {out.tell() * 100 // size}%")
                    if out.tell() > size:
                        break
    with part.open("rb") as stream:
        valid = part.stat().st_size == size and hashlib.file_digest(stream, "sha256").hexdigest() == entry["sha256"]
    if not valid:
        if part.stat().st_size < size:
            raise OSError("下载未完成")
        part.unlink()
        raise jobs.JobError("COMPONENT_CHECKSUM", "组件校验失败，请重新下载")
    if sys.platform == "darwin" and name in {"driver", "browser"}:
        attributes = subprocess.check_output(["/usr/bin/xattr", part], text=True).splitlines()
        if "com.apple.quarantine" in attributes:
            raise jobs.JobError("COMPONENT_SIGNATURE", "组件受到系统隔离，已停止安装。")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp) / "runtime"
        folder.mkdir()
        with tarfile.open(part) as archive:
            archive.extractall(folder, filter="data")
        digest = tree_hash(folder)
        if ((name != "asr" and not entry.get("tree")) or entry.get("tree", digest) != digest
                or (name == "browser" and digest != CFT_TREE)):
            raise jobs.JobError("COMPONENT_CHECKSUM", "组件内容校验失败，请重新下载")
        if name in ("driver", "browser"):
            driver = (folder if name == "driver" else runtime("driver")) / "driver"
            # Static checks only. A partial pair must never be launched.
            trusted_binary(name, folder, entry["version"], driver)
        else:
            command = [sys.executable, "-B", "-c", "import mlx_whisper,mlx.core as mx; mx.eval(mx.array([1]))"]
            subprocess.run(command, check=True, timeout=45, env={**os.environ,"PYTHONPATH":str(folder),"PYTHONDONTWRITEBYTECODE":"1"},
                           stdout=subprocess.DEVNULL)
        (folder / ".complete").touch()
        if tree_hash(folder) != digest:
            raise jobs.JobError("COMPONENT_CHECKSUM", "组件自检后内容不一致")
        if target.exists() or target.is_symlink():
            target.rename(Path(tmp) / "invalid")
        folder.rename(target)
        if name == "asr":
            _verified[target] = digest
    part.unlink()


async def install(job_id, payload):
    group = payload["group"]
    if group != "asr":
        check_pair()
    try:
        async with installation_lock:
            for name in groups[group]:
                await asyncio.to_thread(install_one, name, lambda step: jobs.progress(job_id, step))
    except (OSError, tarfile.TarError, subprocess.SubprocessError, StopIteration, ValueError, RuntimeError) as exc:
        raise jobs.JobError("COMPONENT_INSTALL", "组件安装未完成，请检查网络和磁盘空间后重试") from exc
    await asyncio.to_thread(resume_ready, group)


def resume_ready(group=None):
    if not manifest:
        return
    for key in ("capture", "asr"):
        if group and groups[group] != groups[key]:
            continue
        if key == "capture":
            try:
                check_pair()
            except jobs.JobError:
                continue
        if not all(ready(n) for n in groups[key]):
            continue
        codes = ("COMPONENT_CAPTURE","COMPONENT_DRIVER") if key == "capture" else ("COMPONENT_ASR","COMPONENT_ASR")
        with db.connect(write=True) as connection:
            if key == "capture":
                jobs.finish_inactive_details(connection)
            connection.execute("""UPDATE jobs SET state='queued',due=0,error_code=NULL,error=NULL
                WHERE state='waiting' AND error_code IN (?,?)
                AND (kind!='submit' OR EXISTS(SELECT 1 FROM submissions WHERE job_id=jobs.id))
                AND (kind!='monitor' OR EXISTS(SELECT 1 FROM creators WHERE id=json_extract(jobs.payload,'$.id') AND paused=0))
                AND (kind!='login' OR ?)
                AND (error_code='COMPONENT_ASR' OR kind IN
                    ('submit','monitor','monitor_detail','login','metrics','video','process','cover','brief','article_video'))
                """, (*codes, group is not None))
