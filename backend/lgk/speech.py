import asyncio
import importlib.util
import json
import os
import platform
import re
import shutil
import signal
import sys
import tempfile
import unicodedata
from pathlib import Path

from . import components, db, jobs
from .runtime_integrity import file_hash

EMPTY_RESULTS = {
    "NO_AUDIO_TRACK": "视频没有音轨。",
    "NO_SPEECH": "未检测到有效语音。",
    "UNCLEAR_SPEECH": "有音频，但未识别到清晰语音。",
}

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
CONFIG_HASHES = {
    "small": "e8f58e638208af66d5d5d67801259dc7a12d199e971967a9f9d33a8e3635668e",
    "large-v3-turbo": "b34fc29e4e11e0a25e812775dd67f4dd16fc2c8eb43d28ae25ff7d660ecb6379",
}


def model_dir(name):
    return db.DATA / "models" / name


def download_dir(name):
    return model_dir(name).parent / ".downloads" / name


def model_candidates(name):
    yield model_dir(name)
    if components.support:
        support = Path(components.support)
        yield support / "data" / "models" / name
        yield support / "models" / name
    repo, revision, *_ = MODELS[name]
    default_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "huggingface"
    caches = [
        *(Path(os.environ[key]).expanduser() for key in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE") if os.environ.get(key)),
        Path(os.environ.get("HF_HOME", default_home)).expanduser() / "hub",
        db.DATA / "hf" / "hub", default_home / "hub",
    ]
    if components.support:
        caches.append(Path(components.support) / "data" / "hf" / "hub")
    for cache in dict.fromkeys(caches):
        yield cache / f"models--mlx-community--{repo}" / "snapshots" / revision
    yield download_dir(name)


def valid_file(path, digest, size=None):
    try:
        return path.is_file() and (size is None or path.stat().st_size == size) and file_hash(path) == digest
    except OSError:
        return False


def inspect_model(name):
    _, _, weight, size, digest = MODELS[name]
    state = "missing"
    for folder in dict.fromkeys(model_candidates(name)):
        weights, config = folder / weight, folder / "config.json"
        if valid_file(config, CONFIG_HASHES[name]) and valid_file(weights, digest, size):
            return folder, "ready"
        if weights.exists() or config.exists():
            state = "damaged"
    return None, state


def cached_model_file(name, filename, digest, size=None):
    return next((folder / filename for folder in dict.fromkeys(model_candidates(name))
                 if valid_file(folder / filename, digest, size)), None)


def installed(name):
    return inspect_model(name)[0] is not None


def engine_ready():
    return components.ready("asr") if components.manifest else importlib.util.find_spec("mlx_whisper") is not None


def supported():
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def available():
    return (
        supported()
        and engine_ready()
        and shutil.which("ffmpeg") is not None
    )


def verified_model():
    if not available():
        return None
    preferred = db.setting("asr_model")
    unverified = db.setting("asr_unverified_models") or []
    return next((name for name in dict.fromkeys((preferred, "small", "large-v3-turbo"))
                 if name in MODELS and name not in unverified and installed(name)), None)


def resume_ready():
    if verified_model():
        with db.connect(write=True) as connection:
            jobs.wake(connection, "ASR_NOT_CONFIGURED")


def partial_bytes(folder, weight):
    sizes = [0]
    for part in (folder / ".cache" / "huggingface" / "download").glob(f"{weight}.*.incomplete"):
        try:
            sizes.append(part.stat().st_size)
        except OSError:
            continue
    return max(sizes)


def model_status(name):
    _, _, weight, size, digest = MODELS[name]
    folder, state = inspect_model(name)
    if folder or cached_model_file(name, weight, digest, size):
        downloaded = size
    else:
        downloaded = max(partial_bytes(download_dir(name), weight), partial_bytes(model_dir(name), weight))
    return {
        "name": name, "bytes": size, "downloaded": min(downloaded, size),
        "installed": bool(folder), "reused": bool(folder and folder != model_dir(name)),
        "state": state if supported() else "incompatible",
    }


def status():
    unverified = db.setting("asr_unverified_models") or []
    return {
        "chip": platform.machine(), "free_bytes": shutil.disk_usage(db.DATA).free,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "engine": engine_ready(), "supported": supported(),
        "ready": verified_model(),
        "models": [{**model_status(name), "needs_verification": name in unverified}
                   for name in ("small", "large-v3-turbo")],
    }


def download(name, report=lambda step: None):
    if installed(name):
        return
    from huggingface_hub import snapshot_download
    repo, revision, weight, size, expected = MODELS[name]
    # Keep partial data in the established local directory so legacy downloads can resume.
    # Stage a repair separately when a previous installation already has a complete file.
    target = model_dir(name)
    bad_weights = (target / weight).exists() and not valid_file(target / weight, expected, size)
    folder = download_dir(name) if bad_weights else target
    progress = size if valid_file(folder / weight, expected, size) else partial_bytes(folder, weight)
    remaining = max(0, size - progress)
    if shutil.disk_usage(db.DATA).free < remaining + 128 * 1024**2:
        raise jobs.JobError("DISK_SPACE", "磁盘空间不足，请清理空间或选择较小的模型。")
    folder.mkdir(parents=True, exist_ok=True)
    files = ((folder / "config.json", CONFIG_HASHES[name], None), (folder / weight, expected, size))
    required = []
    for file, digest, length in files:
        if not valid_file(file, digest, length):
            file.unlink(missing_ok=True)
            cached = cached_model_file(name, file.name, digest, length)
            if cached:
                shutil.copyfile(cached, file)
            else:
                required.append(file.name)
    if required:
        report(f"正在下载 Whisper {name}")
        snapshot_download(repo_id=f"mlx-community/{repo}", revision=revision,
                          allow_patterns=required, token=False, local_dir=folder)
    report(f"正在校验 Whisper {name}")
    if not all(valid_file(*file) for file in files):
        raise jobs.JobError("MODEL_CHECKSUM", "模型校验失败，请重新下载。")
    if folder != target:
        with tempfile.TemporaryDirectory(dir=target.parent) as backup:
            previous = Path(backup) / "invalid"
            target.rename(previous)
            try:
                folder.rename(target)
            except OSError:
                previous.rename(target)
                raise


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
    folder, _ = await asyncio.to_thread(inspect_model, name)
    if folder is None:
        raise jobs.JobError("ASR_NOT_CONFIGURED", "未找到可用的 Whisper 模型。请前往设置检查组件。", wait=True)
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    if components.manifest:
        runtime = await asyncio.to_thread(components.runtime, "asr")
        env["PYTHONPATH"] = str(runtime) + os.pathsep + os.environ.get("PYTHONPATH", "")
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "lgk.speech", str(source), str(folder),
        stdin=asyncio.subprocess.PIPE,
        env=env,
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
        raise jobs.JobError("NO_SPEECH", EMPTY_RESULTS["NO_SPEECH"])
    if process.returncode == 23:
        raise jobs.JobError("UNCLEAR_SPEECH", EMPTY_RESULTS["UNCLEAR_SPEECH"])
    if process.returncode == 22:
        raise jobs.JobError("ASR_TIMING", "转写时间超出音轨长度，未保存为完整文稿。")
    if process.returncode == 21:
        raise jobs.JobError("AUDIO_DECODE", "无法解码音轨，请检查媒体文件。")
    if process.returncode:
        raise jobs.JobError("ASR_FAILED", "无法解码或转写音视频，请检查文件与本地模型。")
    segments = json.loads(output)
    if not segments:
        raise jobs.JobError("UNCLEAR_SPEECH", EMPTY_RESULTS["UNCLEAR_SPEECH"])
    return restore_names(join_english_fragments(segments), terms)


async def install(job_id, payload):
    name = payload["model"]
    activate = payload.get("activate", True)
    allow_download = activate and payload.get("allow_download", True)
    if not supported() or not shutil.which("ffmpeg"):
        raise jobs.JobError("ASR_REQUIREMENTS", "本地转写需要 Apple 芯片和 FFmpeg。")
    if components.manifest and not await asyncio.to_thread(components.ready, "asr"):
        if components.manifest.get("asr", {}).get("bundled"):
            raise jobs.JobError("ASR_BUNDLE", "随应用提供的语音识别引擎缺失或损坏，请重新安装灵感库。")
        if not allow_download:
            raise jobs.JobError("ASR_RECHECK", "语音识别引擎尚未就绪，请重新检测后确认。")
        await components.install(job_id, {"group": "asr"})
    if not await asyncio.to_thread(available):
        raise jobs.JobError("ASR_REQUIREMENTS", "本地转写需要 Apple 芯片、语音识别引擎和 FFmpeg。")
    jobs.progress(job_id, "检查本地模型")
    if not await asyncio.to_thread(installed, name):
        if not allow_download:
            raise jobs.JobError("ASR_RECHECK", "模型文件已变化，请重新检测后确认下载。")
        # Do not let auto-detection adopt newly downloaded weights before the sample passes.
        unverified = db.setting("asr_unverified_models") or []
        with db.device(write=True) as connection:
            db.set_value(connection, "asr_unverified_models", list(dict.fromkeys([*unverified, name])))
        try:
            await asyncio.to_thread(download, name, lambda step: jobs.progress(job_id, step))
        except jobs.JobError:
            raise
        except Exception as exc:
            raise jobs.JobError("MODEL_DOWNLOAD", "模型下载失败。已下载的部分可在重试时继续。", retry=True) from exc
    jobs.progress(job_id, "中文样片自检")
    try:
        segments = await transcribe(SAMPLE, name)
    except jobs.JobError as exc:
        if exc.wait:
            raise jobs.JobError("ASR_RECHECK", "识别所需文件已变化，请重新检测后重试。") from exc
        raise
    text = "".join(segment["text"] for segment in segments)
    if "中文" not in text or not ("语音" in text or "語音" in text):
        raise jobs.JobError("ASR_SELF_TEST", "样片未识别出预期关键词，请重试或更换模型。")
    if activate:
        unverified = db.setting("asr_unverified_models") or []
        with db.device(write=True) as connection:
            db.set_value(connection, "asr_model", name)
            db.set_value(connection, "asr_unverified_models", [model for model in unverified if model != name])
        resume_ready()
    return {"model": name, "segments": segments}


async def local(job_id, payload):
    from .platforms import read_vtt

    source = db.profile_data() / "uploads" / payload["file"]
    with tempfile.TemporaryDirectory() as tmp:
        subtitle = Path(tmp) / "embedded.vtt"
        process = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map", "0:s:0",
            "-c:s", "webvtt", str(subtitle), stderr=asyncio.subprocess.DEVNULL)
        if await process.wait() == 0 and subtitle.exists():
            segments = read_vtt(subtitle)
            if segments:
                return {"segments": segments}
    name = await asyncio.to_thread(verified_model)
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


def likely_no_voice(windows):
    # Ambiguous and uncovered audio continues to Whisper. Music alone has no veto.
    return (len(windows) >= 4
            and sum(row["music"] >= .55 for row in windows) >= .85 * len(windows)
            and all(row["speech"] < .22 and row["singing"] < .35 and row["rapping"] < .42 for row in windows))


def clearly_instrumental(windows):
    # Skip decoding only for sustained instrumental evidence with uniformly tiny
    # voice scores. Even one plausible voice window leaves the decision to ASR.
    return (len(windows) >= 12
            and sum(row["music"] >= .55 for row in windows) >= .75 * len(windows)
            and all(max(row["speech"], row["singing"], row["rapping"]) < .06 for row in windows))


def weak_whisper(segment, voice_absent=False):
    words = segment.get("words") or []
    scores = [word.get("probability") for word in words if word.get("probability") is not None]
    silence = segment.get("no_speech_prob", 0)
    logprob = segment.get("avg_logprob", 0)
    peak = max(scores, default=0)
    compressed_loop = segment.get("compression_ratio", 0) >= 4.5 and logprob < -.65
    return ((silence >= .65 and logprob < -.85 and peak < .45)
            or (voice_absent and logprob < -.5 and (peak < .60 if scores else silence >= .65))
            or (compressed_loop and (peak < .60 or voice_absent and peak < .88)))


def plausible_cue(text, start, end, duration):
    if not 0 <= start < end <= duration + 1 or not text.strip():
        return False
    if re.fullmatch(r"\s*(?:\[(?:music|applause|silence|音乐|掌声)\]|[♪♫\s]+)\s*", text, re.I):
        return False
    normalized = "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())
    if not normalized or len(normalized) >= 3 and end - start < .12:
        return False
    # Preserve short interjections and repeated words in otherwise realistic speech.
    if len(normalized) >= 24 and len(normalized) / max(.35, end - start) > 36:
        return False
    if len(normalized) >= 24 and re.search(r"^(.{1,12})(?:\1){5,}$", normalized):
        return False
    return True


def aligned_segments(segments, duration, voice_absent=False):
    """Split on real word boundaries only. Never estimate offsets from character count."""
    cues = []
    for segment in segments:
        if (not reliable_segment(segment) or weak_whisper(segment, voice_absent)
                or not plausible_cue(segment["text"], segment["start"], segment["end"], duration)):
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
                if plausible_cue(text, start, stop, duration):
                    cues.append({"start": start, "end": stop, "text": text.strip()})
                start, text = following["start"], ""
        tail = (text if words else segment["text"]).strip()
        if plausible_cue(tail, start, end, duration):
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
        import wave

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
        quiet_voice_track = False
        analyzer = os.environ.get("LGK_SPEECH_ANALYZER")
        if analyzer and 2 <= duration <= 120:
            # The development preview can use Apple's local classifier as extra evidence.
            # The temporary PCM never leaves the machine and is removed even on failure.
            try:
                with tempfile.TemporaryDirectory(prefix="lgk-voice-check-") as tmp:
                    source = Path(tmp) / "audio.wav"
                    with wave.open(str(source), "wb") as stream:
                        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                        stream.writeframes(audio.stdout)
                    result = subprocess.run([analyzer, str(source)], capture_output=True, timeout=25, check=True)
                    windows = json.loads(result.stdout)
                    if len(windows) >= (duration - 1.5) * 2:
                        if clearly_instrumental(windows):
                            sys.exit(20)
                        quiet_voice_track = likely_no_voice(windows)
            except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
                pass

        def decode(start, end):
            clip = samples[round(start * 16000):round(end * 16000)]
            result = mlx_whisper.transcribe(
                clip.astype(np.float32) / 32768.0, path_or_hf_repo=sys.argv[2], verbose=None,
                word_timestamps=True, initial_prompt=prompt,
            )
            return result["segments"]

        segments = decode(0, duration)
        cues = recover_sparse_windows(aligned_segments(segments, duration, quiet_voice_track), decode)
        if not cues:
            sys.exit(20 if quiet_voice_track and all(weak_whisper(s, True) for s in segments) else 23)
    print(json.dumps(cues, ensure_ascii=False))
