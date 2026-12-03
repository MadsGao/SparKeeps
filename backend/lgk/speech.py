import asyncio
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import sys
from pathlib import Path

from . import components, db, jobs

MODELS = {
    "large-v3-turbo": (
        "whisper-large-v3-turbo", "a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb",
        "weights.safetensors", 1613977612,
        "951ed3fc1203e6a62467abb2144a96ce7eafca8fa77e3704fdb8635ff3e7f8a6",
    ),
    "small": (
        "whisper-small-mlx", "45f3915923c7a79a5a5b5a7d909d39aeb0e5630e",
        "weights.npz", 481307592,
        "55b6674c9b339702d486e2b1573839a66f8ec8f821ed2886993ef717a86b09f5",
    ),
}
SAMPLE = Path(__file__).with_name("assets") / "asr-check.mp4"


def model_dir(name):
    return db.DATA / "models" / name


def installed(name):
    folder = model_dir(name)
    weight = folder / MODELS[name][2]
    config = folder / "config.json"
    return weight.is_file() and weight.stat().st_size == MODELS[name][3] and config.is_file()


def available():
    return (
        platform.system() == "Darwin" and platform.machine() == "arm64"
        and (components.ready("asr") if components.manifest else importlib.util.find_spec("mlx_whisper") is not None)
        and shutil.which("ffmpeg") is not None
    )


def verified_model():
    name = db.setting("asr_model")
    return name if available() and name in MODELS and installed(name) else None


def status():
    options = []
    for name in ("small", "large-v3-turbo"):
        _, _, weight, size, _ = MODELS[name]
        folder = model_dir(name)
        downloaded = size if installed(name) else sum(
            path.stat().st_size
            for path in (folder / ".cache" / "huggingface" / "download").glob(f"{weight}.*.incomplete")
            if path.is_file()
        )
        options.append({
            "name": name, "bytes": size, "downloaded": min(downloaded, size),
            "installed": installed(name),
        })
    return {
        "chip": platform.machine(), "free_bytes": shutil.disk_usage(db.DATA).free,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "engine": (components.ready("asr") if components.manifest else importlib.util.find_spec("mlx_whisper") is not None),
        "ready": verified_model(),
        "models": options,
    }


def download(name):
    from huggingface_hub import snapshot_download

    repo, revision, weight, size, expected = MODELS[name]
    folder = model_dir(name)
    params = {
        "repo_id": f"mlx-community/{repo}", "revision": revision,
        "allow_patterns": ["config.json", weight], "token": False,
    }
    if not installed(name):
        if shutil.disk_usage(db.DATA).free < size + 128 * 1024**2:
            raise jobs.JobError("DISK_SPACE", "磁盘空间不足，请清理空间或选择较小的模型。")
        folder.mkdir(parents=True, exist_ok=True)
        try:
            cached = Path(snapshot_download(**params, local_files_only=True))
        except Exception:
            snapshot_download(**params, local_dir=folder)
        else:
            for filename in ("config.json", weight):
                target = folder / filename
                if not target.exists():
                    shutil.copyfile(cached / filename, target)

    with (folder / weight).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            (folder / weight).unlink()
            raise jobs.JobError("MODEL_CHECKSUM", "模型校验失败，请重新下载。")


async def transcribe(source, name):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "lgk.speech", str(source), str(model_dir(name)),
        env={**os.environ, "PYTHONPATH": str(components.path("asr")) + os.pathsep + os.environ.get("PYTHONPATH", "")} if components.manifest else None,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=3600)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode:
        raise jobs.JobError("ASR_FAILED", "无法解码或转写音视频，请检查文件与本地模型。")
    segments = json.loads(output)
    if not segments:
        raise jobs.JobError("NO_SPEECH", "这段音视频未识别到可用语音。")
    return segments


async def install(job_id, payload):
    name = payload["model"]
    if components.manifest and not components.ready("asr"):
        await components.install(job_id, {"group": "asr"})
    if not available():
        raise jobs.JobError("ASR_REQUIREMENTS", "本地转写需要 Apple 芯片、MLX 引擎和 FFmpeg。")
    jobs.progress(job_id, "下载与校验")
    try:
        await asyncio.to_thread(download, name)
    except jobs.JobError:
        raise
    except Exception as exc:
        raise jobs.JobError("MODEL_DOWNLOAD", "模型下载失败。已下载的部分可在重试时继续。", retry=True) from exc
    jobs.progress(job_id, "中文样片自检")
    segments = await transcribe(SAMPLE, name)
    text = "".join(segment["text"] for segment in segments)
    if "中文" not in text or not ("语音" in text or "語音" in text):
        raise jobs.JobError("ASR_SELF_TEST", "样片未识别出预期关键词，请重试或更换模型。")
    with db.connect(write=True) as connection:
        db.set_value(connection, "asr_model", name)
        jobs.wake(connection, "ASR_NOT_CONFIGURED")
    return {"model": name, "segments": segments}


async def local(job_id, payload):
    from .platforms import read_vtt
    import tempfile

    source = db.DATA / "uploads" / payload["file"]
    with tempfile.TemporaryDirectory() as tmp:
        subtitle = Path(tmp) / "embedded.vtt"
        process = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map", "0:s:0",
            "-c:s", "webvtt", str(subtitle), stderr=asyncio.subprocess.DEVNULL)
        if await process.wait() == 0 and subtitle.exists():
            segments = read_vtt(subtitle)
            if segments:
                return {"segments": segments}
    name = verified_model()
    if name is None:
        raise jobs.JobError("ASR_NOT_CONFIGURED", "请在设置中启用本地转写。", wait=True)
    jobs.progress(job_id, "本地转写")
    segments = await transcribe(source, name)
    return {"model": name, "segments": segments}


if __name__ == "__main__":
    from contextlib import redirect_stdout

    with redirect_stdout(sys.stderr):
        import mlx_whisper

        result = mlx_whisper.transcribe(
            sys.argv[1], path_or_hf_repo=sys.argv[2], verbose=None,
        )
    print(json.dumps([
        {"start": segment["start"], "end": segment["end"], "text": segment["text"].strip()}
        for segment in result["segments"]
        if segment["text"].strip() and 0 <= segment["start"] < segment["end"]
    ], ensure_ascii=False))
