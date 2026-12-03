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
    entry = dict(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data),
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
