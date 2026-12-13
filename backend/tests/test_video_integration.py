import asyncio
import pytest
from lgk import agents, api, db, jobs, library, platforms, video_downloads, video_settings


@pytest.mark.parametrize("mcp", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("transcribe", [False, True])
def test_new_submission_download(tmp_path, monkeypatch, mcp, enabled, transcribe):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created) VALUES('a','a','hash',?,1)", (db.pack(["submit"]),))
    monkeypatch.setattr(agents, "access", lambda *_: {"id": "a", "scopes": '["submit"]'})

    async def resolve(url):
        return platforms.Content(*library.link_identity(url), url, "样片", "测试", "video")

    monkeypatch.setattr(platforms, "get_content", resolve)
    url = "https://www.bilibili.com/video/BV1B7411m7LV"
    video_settings.preferences(video_settings.VideoSettings(auto_download=enabled, auto_transcribe=transcribe))
    if mcp:
        agents.submit_content(url, None)
    else:
        api.submit(api.Submit(url=url))
    video_settings.preferences(video_settings.VideoSettings(auto_download=not enabled))
    library.submit_url(url)
    job = jobs.claim(["submit"])
    cid = asyncio.run(library.resolve_job(job["id"], {}))["content_id"]
    assert len(db.rows("SELECT id FROM jobs WHERE kind='process'")) == int(transcribe)
    assert not library.get(cid)["favorite"]
    assert len(db.rows("SELECT id FROM jobs WHERE kind='video'")) == int(enabled)
    if enabled:
        assert video_downloads.status(cid)["manual"] is False
