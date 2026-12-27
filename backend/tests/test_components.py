import asyncio
import hashlib
import io
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from lgk import api, components, db, jobs, metrics, platforms, speech


@pytest.fixture
def release(tmp_path, monkeypatch):
    archive = tmp_path / "driver.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, content in [("driver/node", b"#!/bin/sh\nexit 0\n"), ("driver/package/cli.js", b"")]:
            item = tarfile.TarInfo(name)
            item.mode = 0o755
            item.size = len(content)
            tar.addfile(item, io.BytesIO(content))
    data = archive.read_bytes()
    fixture = tmp_path / "fixture"
    with tarfile.open(archive) as tar:
        tar.extractall(fixture, filter="data")
    entry = dict(tree=components.tree_hash(fixture), sha256=hashlib.sha256(data).hexdigest(), bytes=len(data),
                 minimum="13.5", url=archive.as_uri(), version="7")
    monkeypatch.setattr(components, "manifest", {"driver":entry})
    monkeypatch.setattr(components, "root", tmp_path / "components")
    monkeypatch.setattr(components.platform, "mac_ver", lambda: ("13.5", (), "arm64"))
    return data


def test_bundled_asr_never_downloads_or_falls_back_to_old_engine(tmp_path, monkeypatch):
    resources = tmp_path / "Resources"
    engine = resources / "asr-engine"
    engine.mkdir(parents=True)
    module = engine / "engine.py"
    module.write_text("trusted")
    entry = dict(bundled=True, tree=components.tree_hash(engine), bytes=7,
                 minimum="13.5", version="0.4.3", arch="arm64")
    monkeypatch.setattr(components, "manifest", {"asr": entry})
    monkeypatch.setattr(components, "manifest_path", str(resources / "components.json"))
    monkeypatch.setattr(components.platform, "mac_ver", lambda: ("13.5", (), "arm64"))
    monkeypatch.setattr(components.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(components, "candidates", lambda name: pytest.fail("searched legacy runtime"))
    monkeypatch.setattr(components, "install_archive", lambda *args: pytest.fail("downloaded runtime"))

    assert components.runtime("asr") == engine
    assert components.status()["asr"]["bundled"]
    components.install_one("asr", lambda _: None)
    module.write_text("changed")
    assert components.status()["asr"]["state"] == "damaged"
    with pytest.raises(jobs.JobError) as err:
        components.install_one("asr", lambda _: None)
    assert err.value.code == "ASR_BUNDLE"
    engine.rename(resources / "absent")
    assert components.inspect("asr") == (None, "missing")


def test_resume_verified_and_reuse(release, monkeypatch):
    partial = components.path("driver").with_suffix(".part")
    partial.parent.mkdir(parents=True)
    partial.write_bytes(release[:10])
    def fetch(request, timeout):
        assert request.get_header("Range") == "bytes=10-"
        stream = io.BytesIO(release[10:])
        stream.status = 206
        stream.headers = {"Content-Range":f"bytes 10-{len(release)-1}/{len(release)}"}
        return stream
    monkeypatch.setattr(components.urllib.request, "urlopen", fetch)
    monkeypatch.setattr(components, "trusted_binary", lambda *args: None)  # archive-only fixture
    components.install_one("driver", lambda _: None)
    assert components.ready("driver")
    components.install_one("driver", lambda _: pytest.fail("unexpected download"))


def test_reject_damaged_download(release):
    partial = components.path("driver").with_suffix(".part")
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"x" * len(release))
    with pytest.raises(jobs.JobError) as err:
        components.install_one("driver", lambda _: None)
    assert err.value.code == "COMPONENT_CHECKSUM"
    assert not components.ready("driver")
    assert not partial.exists()


def test_missing_component_preserves_creator_account(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    platforms.record_account("douyin","owner","ok","123","测试")
    async def waiting(platform, days):
        raise jobs.JobError("COMPONENT_CAPTURE","等待安装",wait=True)
    monkeypatch.setattr(metrics, "browser_metrics", waiting)
    with pytest.raises(jobs.JobError):
        asyncio.run(metrics.refresh("test", {"platform":"douyin"}))
    assert db.one("SELECT state FROM accounts")["state"] == "ok"


def test_untrusted_driver_is_never_executed(release, monkeypatch):
    monkeypatch.setattr(components, "verify_runtime", lambda *args: (_ for _ in ()).throw(ValueError("untrusted")))
    monkeypatch.setattr(components.subprocess, "check_output", lambda *args, **kw: "")
    monkeypatch.setattr(components.subprocess, "run", lambda *args, **kw: pytest.fail("executed"))
    with pytest.raises(jobs.JobError) as caught:
        components.install_one("driver", lambda _: None)
    assert caught.value.code == "COMPONENT_SIGNATURE"
    assert not components.ready("driver")


def test_douyin_context_sandbox_and_private_profile(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    monkeypatch.setattr(db, "DATA", tmp_path)
    launch = AsyncMock()
    playwright = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))
    asyncio.run(platforms.open_context(playwright, "douyin", "scout", True))
    args, options = launch.call_args
    assert args == (tmp_path / "browser/douyin/scout",)
    assert options["chromium_sandbox"] and options["channel"] == "chromium"
    assert "executable_path" not in options


def test_cft_marker_is_only_allowed_as_installed_empty_file(tmp_path):
    from lgk.runtime_integrity import CFT_REVISION, tree_hash

    folder = tmp_path / ("chromium-" + CFT_REVISION)
    folder.mkdir()
    baseline = tree_hash(tmp_path)
    marker = folder / "DEPENDENCIES_VALIDATED"
    marker.touch()
    assert tree_hash(tmp_path) != baseline
    assert tree_hash(tmp_path, installed_browser=True) == baseline
    marker.write_bytes(b"unexpected")
    with pytest.raises(ValueError):
        tree_hash(tmp_path, installed_browser=True)
    marker.unlink()
    marker.symlink_to("../.complete")
    with pytest.raises(ValueError):
        tree_hash(tmp_path, installed_browser=True)


def test_cft_signature_check_never_falls_back_after_failure(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from lgk import runtime_integrity as ri

    calls = []
    def inspect(args, **kwargs):
        calls.append(args)
        if "-dv" in args:
            return SimpleNamespace(stderr="Authority=Developer ID Application\nTeamIdentifier=EQHXZ8M8AV")
        raise ri.subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(ri.subprocess, "run", inspect)
    with pytest.raises(ri.subprocess.CalledProcessError):
        ri.check_cft_signature(tmp_path)
    assert len(calls) == 2
    assert "--strict" in calls[1] and "--deep" in calls[1]
    assert "EQHXZ8M8AV" in str(calls[1])


def test_unpinned_cft_tree_rejected_before_signature(monkeypatch, tmp_path):
    from lgk import runtime_integrity as ri

    monkeypatch.setattr(ri.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(ri.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(ri, "check_cft_signature", lambda *a: pytest.fail("untrusted tree"))
    with pytest.raises(ValueError, match="unexpected browser version or tree"):
        ri.verify_runtime("browser", tmp_path, ri.CFT_PAIR, ri.CFT_VERSION)
    with pytest.raises(ValueError, match="unsupported browser pair"):
        ri.verify_runtime("browser", tmp_path, "pw-1.65.1-chromium-1256", ri.CFT_VERSION)


def test_capture_archive_integrity_is_independent_of_local_staging(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "desktop"))
    import capture_components as builder

    bad = tmp_path / "cache.zip"
    bad.write_bytes(b"untrusted")
    monkeypatch.setattr(builder, "CFT_SIZE", bad.stat().st_size)
    monkeypatch.setattr(builder.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected extraction"))
    with pytest.raises(ValueError, match="unexpected CfT archive"):
        builder.extract_cft(bad, tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_browser_pair_rejects_manifest_derived_from_modified_tree(tmp_path, monkeypatch):
    fake = components.tree_hash(tmp_path)
    manifest = {name: dict(version=components.CFT_PAIR, arch="arm64", tree=fake) for name in ("driver","browser")}
    monkeypatch.setattr(components, "manifest", manifest)
    with pytest.raises(jobs.JobError) as exc:
        components.check_pair()
    assert exc.value.code == "COMPONENT_VERSION"


def test_runtime_reuses_older_digest_and_loses_readiness_if_changed(release, tmp_path, monkeypatch):
    target = components.path("driver")
    old = tmp_path / "legacy" / "data" / "components" / "driver" / ("d" * 64)
    old.mkdir(parents=True)
    (old / ".complete").touch()
    with tarfile.open(fileobj=io.BytesIO(release)) as archive:
        archive.extractall(old, filter="data")
    monkeypatch.setattr(components, "support", str(tmp_path / "legacy"))
    monkeypatch.setattr(components.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("unexpected download"))
    assert components.inspect("driver") == (old, "ready")
    components.install_one("driver", lambda _: None)
    assert not target.exists()
    (old / "driver/node").write_bytes(b"changed")
    assert components.inspect("driver") == (None, "outdated")
    monkeypatch.setattr(components.platform, "mac_ver", lambda: ("12.6", (), "arm64"))
    assert components.inspect("driver") == (None, "incompatible")
    with pytest.raises(jobs.JobError) as caught:
        components.install_one("driver", lambda _: None)
    assert caught.value.code == "COMPONENT_SYSTEM"


def test_runtime_repairs_damaged_current_tree(release, monkeypatch):
    target = components.path("driver")
    target.mkdir(parents=True)
    (target / ".complete").touch()
    (target / "invalid").touch()
    assert components.inspect("driver") == (None, "damaged")
    target.with_suffix(".part").write_bytes(release)
    monkeypatch.setattr(components.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("unexpected download"))
    monkeypatch.setattr(components, "trusted_binary", lambda *a: None)
    components.install_one("driver", lambda _: None)
    assert components.inspect("driver") == (target, "ready")
    assert not (target / "invalid").exists()
    assert not target.with_suffix(".part").exists()


def test_concurrent_runtime_install_downloads_once(release, monkeypatch):
    calls = []

    def fetch(request, timeout):
        calls.append(request.full_url)
        stream = io.BytesIO(release)
        stream.status = 200
        return stream

    monkeypatch.setattr(components.urllib.request, "urlopen", fetch)
    monkeypatch.setattr(components, "trusted_binary", lambda *a: None)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: components.install_one("driver", lambda step: None), range(4)))
    assert components.ready("driver")
    assert len(calls) == 1


@pytest.fixture
def pinned_model(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(db, "DATA", data)
    monkeypatch.setattr(components, "support", None)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.delenv("HUGGINGFACE_HUB_CACHE", raising=False)
    monkeypatch.setitem(speech.CONFIG_HASHES, "small", hashlib.sha256(b"{}").hexdigest())
    monkeypatch.setitem(speech.MODELS, "small", ("sample", "revision", "weights.npz", 4, hashlib.sha256(b"good").hexdigest()))
    return tmp_path / "hf/hub/models--mlx-community--sample"


def test_cached_model_is_validated_and_used_in_place(pinned_model, monkeypatch):
    import huggingface_hub

    snapshot = pinned_model / "snapshots/revision"
    blobs = pinned_model / "blobs"
    snapshot.mkdir(parents=True)
    blobs.mkdir()
    (blobs / "weight").write_bytes(b"good")
    (snapshot / "config.json").write_text("{}")
    (snapshot / "weights.npz").symlink_to("../../blobs/weight")
    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda *a, **kw: pytest.fail("unexpected download"))
    assert speech.inspect_model("small") == (snapshot, "ready")
    speech.download("small")
    assert not speech.model_dir("small").exists()
    (blobs / "weight").write_bytes(b"bad!")
    assert speech.inspect_model("small") == (None, "damaged")
    (blobs / "weight").write_bytes(b"good")
    (snapshot / "config.json").write_text("[]")
    assert speech.inspect_model("small") == (None, "damaged")


def test_damaged_model_repair_retries_and_replaces_only_after_verification(pinned_model, monkeypatch):
    import huggingface_hub

    target = speech.model_dir("small")
    target.mkdir(parents=True)
    (target / "config.json").write_text("{}")
    (target / "weights.npz").write_bytes(b"bad!")
    answers = iter((b"bad!", b"good"))

    def fetch(**params):
        folder = params["local_dir"]
        assert folder != target
        (folder / "config.json").write_text("{}")
        (folder / "weights.npz").write_bytes(next(answers))

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fetch)
    with pytest.raises(jobs.JobError) as caught:
        speech.download("small")
    assert caught.value.code == "MODEL_CHECKSUM"
    assert (target / "weights.npz").read_bytes() == b"bad!"
    speech.download("small")
    assert speech.inspect_model("small") == (target, "ready")
    assert (target / "weights.npz").read_bytes() == b"good"


def test_model_repair_fetches_only_missing_config(pinned_model, monkeypatch):
    import huggingface_hub

    target = speech.model_dir("small")
    target.mkdir(parents=True)
    weights = target / "weights.npz"
    weights.write_bytes(b"good")
    original = weights.stat().st_ino

    def fetch(**params):
        assert params["allow_patterns"] == ["config.json"]
        assert params["local_dir"] == target
        (target / "config.json").write_text("{}")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fetch)
    assert speech.model_status("small")["downloaded"] == 4
    speech.download("small")
    assert speech.inspect_model("small") == (target, "ready")
    assert weights.stat().st_ino == original


def test_concurrent_entries_share_only_matching_component_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    previous = jobs.submit("install", {"model": "small"}, "install")
    operations = [lambda: api.install(api.ASRInstall(model="small")),
                  lambda: api.install(api.ASRInstall(model="large-v3-turbo")),
                  lambda: api.install_component("capture"),
                  lambda: api.install_component("driver")]
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda operation: operation()["job_id"], operations * 4))
    assert ids[::4] == [previous] * 4
    assert len(set(ids[1::4])) == 1 and ids[1] != previous
    assert len(set(ids[2::4] + ids[3::4])) == 1
    assert set(api.component_settings()["tasks"]) == {"small", "large-v3-turbo", "capture"}
    with db.connect(write=True) as connection:
        connection.execute("UPDATE jobs SET state='failed' WHERE id=?", (previous,))
    with ThreadPoolExecutor(max_workers=4) as pool:
        retried = list(pool.map(lambda _: api.job_retry(previous)["job_id"], range(4)))
    assert len(set(retried)) == 1 and retried[0] != previous


def test_model_activation_waits_for_sample_and_holds_automatic_model(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    installed = {"large-v3-turbo"}
    monkeypatch.setattr(components, "manifest", {})
    monkeypatch.setattr(speech, "installed", installed.__contains__)
    monkeypatch.setattr(speech, "supported", lambda: True)
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech.shutil, "which", lambda _: "/ffmpeg")
    monkeypatch.setattr(speech, "download", lambda name, report: installed.add(name))
    passes = False

    async def sample(_, name):
        assert speech.verified_model() == "large-v3-turbo"
        return [{"text": "中文语音" if passes else "没有匹配的内容"}]

    monkeypatch.setattr(speech, "transcribe", sample)
    with pytest.raises(jobs.JobError, match="样片未识别"):
        asyncio.run(speech.install("unused", {"model": "small"}))
    assert db.setting("asr_model") is None
    assert speech.verified_model() == "large-v3-turbo"
    passes = True
    asyncio.run(speech.install("unused", {"model": "small", "allow_download": False}))
    assert db.setting("asr_model") == speech.verified_model() == "small"
    assert db.setting("asr_unverified_models") == []


def test_installed_model_validation_does_not_select_or_download(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    monkeypatch.setattr(components, "manifest", {})
    monkeypatch.setattr(speech, "supported", lambda: True)
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech.shutil, "which", lambda _: "/ffmpeg")
    monkeypatch.setattr(speech, "installed", lambda name: name == "small")
    monkeypatch.setattr(speech, "download", lambda *_: pytest.fail("download without approval"))

    async def sample(_, name):
        assert name == "small"
        return [{"text": "中文语音"}]

    monkeypatch.setattr(speech, "transcribe", sample)
    with db.connect(write=True) as connection:
        db.set_value(connection, "asr_model", "large-v3-turbo")
    verify = api.install(api.ASRInstall(model="small", activate=False))["job_id"]
    switch = api.install(api.ASRInstall(model="small", allow_download=False))["job_id"]
    assert verify != switch
    assert api.component_settings()["tasks"]["verify:small"]["id"] == verify
    asyncio.run(speech.install("unused", {"model": "small", "activate": False}))
    assert db.setting("asr_model") == "large-v3-turbo"
    with pytest.raises(jobs.JobError) as caught:
        asyncio.run(speech.install("unused", {"model": "large-v3-turbo", "allow_download": False}))
    assert caught.value.code == "ASR_RECHECK"
