import asyncio
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import signal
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


def title_terms(title):
    # Bias spelling only with bounded Latin names from the current title.
    tokens = re.findall(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]{2,29}(?![A-Za-z0-9])", title or "")
    names = [t for t in tokens if any(c.isupper() for c in t)]
    return ", ".join(dict.fromkeys(names[:8]))


def restore_names(segments, terms):
    # Only join at a capital in the supplied name. Never substitute homophones.
    for name in terms.split(", "):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2,29}", name) or not any(c.isupper() for c in name[1:]):
            continue
        pattern = r"\s*".join(re.split(r"(?<!^)(?=[A-Z])", name))
        matcher = re.compile(r"(?<![A-Za-z0-9])" + pattern + r"(?![A-Za-z0-9])", re.ASCII | re.I)
        for cue in segments:
            cue["text"] = matcher.sub(name, cue["text"])
    return segments


def join_english_fragments(cues):
    """Join adjacent fragments without moving the outer word timestamps."""
    result = []
    for cue in cues:
        prev = result[-1] if result else None
        if (prev and 0 <= cue["start"] - prev["end"] <= .2 and cue["end"] - prev["start"] <= 6
                and min(prev["end"] - prev["start"], cue["end"] - cue["start"]) < 1.5
                and re.search(r"[A-Za-z]$", prev["text"]) and re.match(r"[A-Za-z]", cue["text"])
                and prev["text"].isascii() and cue["text"].isascii()):
            result[-1] = {"start": prev["start"], "end": cue["end"], "text": prev["text"] + " " + cue["text"]}
        else:
            result.append(cue)
    return result


async def transcribe(source, name, *, terms=""):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "lgk.speech", str(source), str(model_dir(name)),
        stdin=asyncio.subprocess.PIPE,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE":"1", "PYTHONPATH": str(components.runtime("asr")) + os.pathsep + os.environ.get("PYTHONPATH", "")} if components.manifest else None,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(terms.encode()), timeout=3600)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
        raise
    if process.returncode == 20:
        raise jobs.JobError("NO_SPEECH", "音轨为空或静音，未生成文稿。")
    if process.returncode == 22:
        raise jobs.JobError("ASR_TIMING", "转写时间超出音轨长度，未保存为完整文稿。")
    if process.returncode == 21:
        raise jobs.JobError("AUDIO_DECODE", "无法解码音轨，请检查媒体文件。")
    if process.returncode:
        raise jobs.JobError("ASR_FAILED", "无法解码或转写音视频，请检查文件与本地模型。")
    segments = json.loads(output)
    if not segments:
        raise jobs.JobError("NO_SPEECH", "这段音视频未识别到可用语音。")
    return restore_names(join_english_fragments(segments), terms)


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


def reliable_segment(segment):
    # Window-level no_speech_prob is shared by adjacent real speech.
    # Reject only when every word is weak AND alignment has collapsed.
    words = segment.get("words") or []
    return not (words and all(word.get("probability", 1) < 0.15 for word in words)
                and any(word["end"] <= word["start"] for word in words))


def aligned_segments(segments, duration):
    """Split on real word boundaries only. Never estimate offsets from character count."""
    cues = []
    for segment in segments:
        if not reliable_segment(segment) or not segment["text"].strip():
            continue
        start = max(segment["start"], cues[-1]["end"] if cues else 0)
        end = min(duration, segment["end"])
        if start >= end:
            continue
        words = segment.get("words") or []
        if "".join(w["word"] for w in words).strip() != segment["text"].strip():
            words = []
        text = ""
        for i, word in enumerate(words):
            text += word["word"]
            if i + 1 == len(words):
                break
            following = words[i + 1]
            stop = word["end"]
            if not start < stop <= following["start"] < end:
                continue
            if (following["start"] - stop >= .8 or text.rstrip().endswith(("。", "？", "！", "?", "!"))
                    or (stop - start >= 8 and (following["word"].startswith(" ") or text.endswith(("，", ","))))):
                if text.strip():
                    cues.append({"start": start, "end": stop, "text": text.strip()})
                    start, text = following["start"], ""
        tail = (text if words else segment["text"]).strip()
        if tail:
            cues.append({"start": start, "end": end, "text": tail})
    return cues


def recover_sparse_windows(cues, decode):
    """Retry a collapsed Whisper window without the previous window's context."""
    output = []
    budget = 3
    for cue in cues:
        start, end = cue["start"], cue["end"]
        if budget and 25 <= end - start <= 30.1 and len(cue["text"]) < 32:
            budget -= 1
            retry = aligned_segments(decode(start, end), end - start)
            # Accept only if the original words remain anchored at the same onset.
            if (len(retry) > 1 and retry[0]["start"] < 1 and len(cue["text"]) >= 4
                    and "".join(c["text"] for c in retry).startswith(cue["text"])
                    and all(c["end"] - c["start"] < 15 for c in retry)):
                output.extend({**c, "start": start + c["start"], "end": min(end, start + c["end"])}
                              for c in retry)
                continue
        output.append(cue)
    return output


if __name__ == "__main__":
    from contextlib import redirect_stdout

    with redirect_stdout(sys.stderr):
        import mlx_whisper
        import numpy as np
        import subprocess

        audio = subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe",
            "-i", sys.argv[1], "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"
        ], stdout=subprocess.PIPE)
        if audio.returncode:
            sys.exit(21)
        samples = np.frombuffer(audio.stdout, dtype=np.int16)
        if not samples.size or (samples.min() >= -1 and samples.max() <= 1):
            sys.exit(20)

        prompt = sys.stdin.buffer.read().decode() or None
        duration = samples.size / 16000

        def decode(start, end):
            clip = samples[round(start * 16000):round(end * 16000)]
            result = mlx_whisper.transcribe(
                clip.astype(np.float32) / 32768.0, path_or_hf_repo=sys.argv[2], verbose=None,
                word_timestamps=True, initial_prompt=prompt,
            )
            return result["segments"]

        segments = decode(0, duration)
        if any(s["text"].strip() and s["end"] > duration + 1 for s in segments):
            sys.exit(22)
        cues = recover_sparse_windows(aligned_segments(segments, duration), decode)
    print(json.dumps(cues, ensure_ascii=False))
