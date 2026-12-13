import pytest
from fastapi.testclient import TestClient

from lgk import db
from lgk.app import app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    browser = TestClient(app)
    assert browser.get("/api/v1/settings/video").status_code == 401
    browser.post("/api/v1/session", json={"password": "test-only-password"}).raise_for_status()
    return browser


URL = "/api/v1/settings/video"


def test_preferences(client):
    defaults = dict(playback_mode="online", auto_transcribe=True, auto_download=False,
                    video_cache_days=3, clear_read_videos=True)
    assert client.get(URL).json() == defaults
    for days in (1, 3, 7, 15, 30, 0):
        result = client.put(URL, json={"video_cache_days": days, "playback_mode": "local",
                                      "auto_transcribe": False, "auto_download": True}).json()
        assert result == dict(defaults, video_cache_days=days, playback_mode="local",
                              auto_transcribe=False, auto_download=True, clear_read_videos=days != 0)
        assert result == client.get(URL).json()
        assert all(db.setting(key) == value for key, value in result.items())
    assert client.put(URL, json={"clear_read_videos": True}).json()["clear_read_videos"] is False
    assert client.put(URL, json={"video_cache_days": 7}).json()["auto_download"] is True
    assert client.put(URL, json={"clear_read_videos": True}).json()["clear_read_videos"] is True


def test_legacy(client):
    with db.connect(write=True) as conn:
        db.set_value(conn, "cache_days", 0)
    assert client.get(URL).json()["clear_read_videos"] is False
    assert client.put(URL, json={"auto_download": True}).json()["video_cache_days"] == 0
    client.put("/api/v1/settings/cache", json={"days": 30}).raise_for_status()
    assert client.get(URL).json()["video_cache_days"] == 30
    assert client.get(URL).json()["auto_download"] is True


@pytest.mark.parametrize("bad", [
    {"video_cache_days": value} for value in (False, True, 1.0, -1, 2, "3", None)
] + [{"playback_mode": "stream"}, {"auto_download": 1}, {"auto_transcribe": "false"},
     {"clear_read_videos": None}, {"auth": {}}])
def test_strict(client, bad):
    before = client.get(URL).json()
    assert client.put(URL, json=bad).status_code == 422
    assert client.get(URL).json() == before
