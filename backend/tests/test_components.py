import asyncio
import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from lgk import components, db, jobs, metrics, platforms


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
