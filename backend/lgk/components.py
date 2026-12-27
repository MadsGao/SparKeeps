"""Optional runtimes pinned by the installed desktop application."""
import asyncio
import fcntl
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
support = os.environ.get("LGK_DESKTOP_SUPPORT")
bundled_browser = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
installation_lock = asyncio.Lock()
groups = {"capture": ("driver", "browser"), "driver": ("driver", "browser"), "asr": ("asr",)}


def path(name):
    return root / name / manifest[name]["sha256"]


# Only legacy ASR archives may reuse a digest computed during this installation.
_verified = {}


def compatible(name):
    entry = manifest.get(name)
    if not entry or not platform.mac_ver()[0]:
        return False
    try:
        minimum = tuple(map(int, entry["minimum"].split(".")))
        system = tuple(map(int, platform.mac_ver()[0].split(".")))
    except (KeyError, ValueError):
        return False
    return system[:len(minimum)] >= minimum and entry.get("arch", platform.machine()) == platform.machine()


def candidates(name):
    managed_roots = [root, db.DATA / "components"]
    if support:
        managed_roots += [Path(support) / "components", Path(support) / "data" / "components"]
    digest = manifest[name]["sha256"]
    for base in dict.fromkeys(managed_roots):
        parent = base / name
        yield parent / digest, True
        for folder in sorted(parent.glob("*/")):
            if folder.name != digest and len(folder.name) == 64:
                yield folder, True
    if name == "browser":
        browser_roots = [db.DATA / "browser-engines"]
        if support:
            browser_roots.append(Path(support) / "data" / "browser-engines")
        if bundled_browser:
            browser_roots.append(Path(bundled_browser))
        for folder in dict.fromkeys(browser_roots):
            yield folder, False


def inspect(name):
    if not compatible(name):
        return None, "incompatible"
    entry = manifest[name]
    if name == "asr" and entry.get("bundled"):
        folder = Path(manifest_path).parent / "asr-engine"
        try:
            if not folder.exists() and not folder.is_symlink():
                return None, "missing"
            if entry.get("tree") and tree_hash(folder) == entry["tree"]:
                return folder, "ready"
        except (OSError, RuntimeError, ValueError):
            pass
        return None, "damaged"
    expected = entry.get("tree") or (_verified.get(path(name)) if name == "asr" else None)
    if name == "browser" and expected != CFT_TREE:
        return None, "incompatible"
    state = "missing"
    for candidate, managed in candidates(name):
        try:
            if not candidate.exists() and not candidate.is_symlink():
                continue
            if candidate == path(name):
                state = "damaged"
            elif state == "missing" and (managed or any(candidate.iterdir())):
                state = "outdated"
            if candidate.is_symlink() or (managed and not (candidate / ".complete").is_file()):
                continue
            if expected and tree_hash(candidate, installed_browser=name == "browser") == expected:
                return candidate, "ready"
        except (OSError, RuntimeError, ValueError):
            continue
    return None, state


def ready(name):
    return not manifest or inspect(name)[0] is not None


def runtime(name):
    folder, _ = inspect(name)
    if folder is None:
        require("asr" if name == "asr" else "capture")
        raise jobs.JobError("COMPONENT_VERSION", "组件版本不匹配，请更新应用。")
    return folder


def check_pair():
    if manifest and (any(manifest.get(name, {}).get("version") != CFT_PAIR
                         or manifest[name].get("arch") != "arm64" or not manifest[name].get("tree")
                         for name in groups["capture"]) or manifest["browser"]["tree"] != CFT_TREE):
        raise jobs.JobError("COMPONENT_VERSION", "浏览器组件版本不匹配，请更新应用。")


def require(group):
    if not manifest:
        return
    if group != "asr":
        check_pair()
    for name in groups[group]:
        if not compatible(name):
            raise jobs.JobError("COMPONENT_SYSTEM", "此组件不支持当前的 macOS 版本或芯片。")
        folder, state = inspect(name)
        if folder is None:
            if group != "asr" and state == "damaged":
                raise jobs.JobError("COMPONENT_CAPTURE_DAMAGED", "采集组件完整性校验失败，等待重新安装。", wait=True)
            raise jobs.JobError("COMPONENT_" + group.upper(), "等待下载浏览器组件" if group != "asr" else "等待安装转写组件", wait=True)


def status():
    result = {}
    try:
        check_pair()
        capture_compatible = True
    except jobs.JobError:
        capture_compatible = False
    for name, entry in manifest.items():
        if name not in {"driver", "browser", "asr"}:
            continue
        folder, state = inspect(name) if name == "asr" or capture_compatible else (None, "incompatible")
        result[name] = {
            "bytes": entry["bytes"], "installed": state == "ready", "version": entry["version"],
            "downloaded": entry["bytes"] if folder else (
                0 if entry.get("bundled") else min(entry["bytes"], partial_size(name))),
            "bundled": bool(entry.get("bundled")),
            "state": state, "reused": bool(folder and not entry.get("bundled") and folder != path(name)),
            "minimum": entry["minimum"], "arch": entry.get("arch"),
        }
    return result


def partial_size(name):
    part = path(name).with_suffix(".part")
    try:
        size = part.stat().st_size
    except OSError:
        return 0
    return size


def trusted_binary(name, folder, version, driver, *, installed_browser=False):
    try:
        browser_version = driver_revision(driver)[1] if name == "browser" else None
        if installed_browser:
            return verify_runtime(name, folder, version, browser_version, installed_browser=True)
        return verify_runtime(name, folder, version, browser_version)
    except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as exc:
        raise jobs.JobError("COMPONENT_SIGNATURE", "浏览器组件未通过安全校验，已停止使用。请更新灵感库和浏览器组件。") from exc


def install_one(name, report):
    if ready(name):
        return
    if not compatible(name):
        raise jobs.JobError("COMPONENT_SYSTEM", "此组件不支持当前的 macOS 版本或芯片。")
    if manifest[name].get("bundled"):
        raise jobs.JobError("ASR_BUNDLE", "随应用提供的语音识别引擎缺失或损坏，请重新安装灵感库。")
    target = path(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.parent / ".install.lock"
    with os.fdopen(os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if not ready(name):
            install_archive(name, target, report)


def install_archive(name, target, report):
    entry = manifest[name]
    part = target.with_suffix(".part")
    if part.is_symlink() or (part.exists() and (not part.is_file() or part.stat().st_nlink != 1)):
        raise jobs.JobError("COMPONENT_CHECKSUM", "组件临时文件异常，已停止安装。")
    offset = partial_size(name)
    size = entry["bytes"]
    label = {"asr": "语音识别引擎", "browser": "浏览器", "driver": "浏览器驱动"}[name]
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
                    report(f"正在下载{label} · {min(out.tell(), size) * 100 // size}%")
                    if out.tell() > size:
                        break
    report(f"正在校验{label}")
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
    if group == "driver":
        group = "capture"
    if not manifest:
        return
    if group != "asr":
        check_pair()
    if any(not compatible(name) for name in groups[group]):
        raise jobs.JobError("COMPONENT_SYSTEM", "此组件不支持当前的 macOS 版本或芯片。")
    try:
        async with installation_lock:
            for name in groups[group]:
                await asyncio.to_thread(install_one, name, lambda step: jobs.progress(job_id, step))
    except (OSError, tarfile.TarError, subprocess.SubprocessError, StopIteration, ValueError, RuntimeError) as exc:
        raise jobs.JobError("COMPONENT_INSTALL", "组件安装未完成，请检查网络和磁盘空间后重试") from exc
    await asyncio.to_thread(resume_ready, group)
    if group == "asr":
        from .speech import resume_ready as resume_transcription
        await asyncio.to_thread(resume_transcription)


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
        codes = ("COMPONENT_CAPTURE","COMPONENT_DRIVER","COMPONENT_CAPTURE_DAMAGED") if key == "capture" else ("COMPONENT_ASR",)
        with db.connect(write=True) as connection:
            if key == "capture":
                jobs.finish_inactive_details(connection)
            connection.execute(f"""UPDATE jobs SET state='queued',due=0,error_code=NULL,error=NULL
                WHERE state='waiting' AND error_code IN ({",".join("?" for _ in codes)})
                AND (kind!='submit' OR EXISTS(SELECT 1 FROM submissions WHERE job_id=jobs.id))
                AND (kind!='monitor' OR EXISTS(SELECT 1 FROM creators WHERE id=json_extract(jobs.payload,'$.id') AND paused=0))
                AND (kind!='login' OR ?)
                AND (error_code='COMPONENT_ASR' OR kind IN
                    ('submit','monitor','monitor_detail','login','metrics','video','process','cover','brief','article_video'))
                """, (*codes, group is not None))
