import asyncio
import json
import time
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from lgk import agents, covers, db, jobs, library, platforms, speech
from lgk.app import application


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    items = {}
    monkeypatch.setattr(agents.keyring, "set_password", lambda service, key, token: items.__setitem__((service, key), token))
    monkeypatch.setattr(agents.keyring, "get_password", lambda service, key: items.get((service, key)))
    monkeypatch.setattr(agents.keyring, "delete_password", lambda service, key: items.pop((service, key), None))
    db.initialize()
    return tmp_path


def post(key="BVexample"):
    return platforms.Content("bilibili", key, f"https://www.bilibili.com/video/{key}",
                             "测试素材", "作者", "text", body="这一句可以在文稿和灵感里找到。")


def test_queue_recovers_and_deduplicates(database):
    with ThreadPoolExecutor(max_workers=8) as executor:
        ids = list(executor.map(lambda _: jobs.submit("process", {"id": "a"}, "process:a"), range(16)))
    assert len(set(ids)) == 1
    assert jobs.claim(["process"])["id"] == ids[0]
    assert jobs.claim(["process"]) is None
    jobs.reset_interrupted()
    assert jobs.claim(["process"])["id"] == ids[0]


def test_legacy_sync_metadata_stays_intact_without_external_write(database):
    with db.connect(write=True) as conn:
        db.set_value(conn, "obsidian", {"vault": "/legacy/notes", "assets": "素材", "drafts": "草稿"})
        item, created = library.insert_content(conn, post())
        assert created
        assert library.insert_content(conn, post()) == (item, False)
        library.save_idea(conn, item, "这是一条测试灵感", "这一句", {"layer": "author", "start": 5})
        conn.execute("INSERT INTO obsidian_sync VALUES(?,?,?,?)", (item, "/legacy/notes/素材", "/legacy/notes/素材/item.md", time.time()))
    assert [row["id"] for row in library.list_contents("today")] == [item]
    assert library.list_contents("assets") == []
    assert library.search("测试灵感")[0]["layer"] == "user"
    with db.connect(write=True) as conn:
        library.mark(conn, item, favorite=True)
    assert library.list_contents("assets")[0]["id"] == item
    with db.connect(write=True) as conn:
        library.save_idea(conn, item, "另一条想法", "灵感里找到")
    assert db.setting("obsidian")["vault"] == "/legacy/notes"
    assert db.one("SELECT path FROM obsidian_sync WHERE content_id=?", (item,))["path"] == "/legacy/notes/素材/item.md"
    assert not db.one("SELECT id FROM jobs WHERE kind='sync'")
    assert "另一条想法" in [idea["text"] for idea in library.ideas(content_id=item)]


def test_beta_library_199_200_201_and_existing_content(database):
    ids = []
    with db.connect(write=True) as conn:
        for number in range(201):
            content_id, created = library.insert_content(conn, post(f"BVboundary{number:03}"))
            assert created
            ids.append(content_id)
            if number in (198, 199, 200):
                assert conn.execute("SELECT count(*) FROM contents").fetchone()[0] == number + 1
    assert len(library.list_contents(limit=-1)) == 201
    assert all(library.full(ids[number])["title"] == "测试素材" for number in (0, 198, 199, 200))
    with db.connect(write=True) as conn:
        library.save_idea(conn, ids[0], "旧素材仍可编辑")
    assert "旧素材仍可编辑" in [idea["text"] for idea in library.ideas(content_id=ids[0])]


def test_desktop_entries_continue_past_200_and_paginate(database, monkeypatch):
    with db.connect(write=True) as conn:
        for number in range(201):
            content_id, created = library.insert_content(conn, post(f"BVmany{number:03}"))
            assert created
            library.mark(conn, content_id, favorite=True)
            conn.execute("INSERT INTO creators(id,platform,external_id,url,name,next_check) VALUES(?,?,?,?,?,?)",
                         (db.uid(), "bilibili", f"creator{number:03}", f"https://space.bilibili.com/{number}",
                          f"作者 {number}", time.time() + 86400))

    async def fake_creator(url):
        return "bilibili", "creator201", "https://space.bilibili.com/201"

    async def fake_content(url):
        return post("BVmany201")

    async def no_avatar(*args):
        return None

    monkeypatch.setattr(platforms, "creator", fake_creator)
    monkeypatch.setattr(platforms, "get_content", fake_content)
    monkeypatch.setattr(covers, "cache_avatar", no_avatar)
    with closing(TestClient(application)) as client:
        assert client.post("/api/v1/session", json={"password": "unlimited-preview-password"}).is_success
        subscription = client.post("/api/v1/creators", json={"url": "https://space.bilibili.com/201"})
        assert subscription.status_code == 200
        addition = client.post("/api/v1/contents", json={"url": "https://www.bilibili.com/video/BVmany201"})
        assert addition.status_code == 202
        job_id = addition.json()["job_id"]
        result = asyncio.run(library.resolve_job(job_id, {"url": "https://www.bilibili.com/video/BVmany201", "agent_id": None, "note": None}))
        saved_id = result["content_id"]
        favorite = client.patch(f"/api/v1/contents/{saved_id}", json={"favorite": True})
        assert favorite.status_code == 200 and favorite.json()["favorite"] is True
        assert len(client.get("/api/v1/creators").json()) == 202
        pages = [client.get(f"/api/v1/contents?view=assets&offset={offset}").json() for offset in (0, 100, 200)]
        assert [len(page) for page in pages] == [100, 100, 2]
        assert len({row["id"] for page in pages for row in page}) == 202
        assert all("上限" not in response.text and "升级" not in response.text
                   for response in (subscription, addition, favorite))

    db.initialize()
    with closing(TestClient(application)) as client:
        assert client.post("/api/v1/session", json={"password": "unlimited-preview-password"}).is_success
        assert len(client.get("/api/v1/creators").json()) == 202
        assert client.get(f"/api/v1/contents/{saved_id}").json()["favorite"] == 1
        assert len(client.get("/api/v1/contents?view=assets&offset=200").json()) == 2


def test_monitor_history_and_new_work(database, monkeypatch):
    fake_posts = [post()]
    async def feed(*args):
        return "作者", fake_posts, None, None
    monkeypatch.setattr(platforms, "creator_posts", feed)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO creators(id,platform,external_id,url,name,next_check) VALUES(?,?,?,?,?,?)",
                     ("author", "bilibili", "123", "https://space.bilibili.com/123/video", "作者", time.time()))
    assert asyncio.run(library.monitor("first", {"id": "author"}))["new_count"] == 0
    assert library.list_contents("today") == []
    fake_posts.insert(0, post("BVfresh"))
    assert asyncio.run(library.monitor("second", {"id": "author"}))["new_count"] == 1
    assert asyncio.run(library.monitor("third", {"id": "author"}))["new_count"] == 0
    assert [r["url"] for r in library.list_contents("today")] == [fake_posts[0].url]


def test_reading_progress_history_and_cache(database):
    with db.connect(write=True) as conn:
        article, _ = library.insert_content(conn, post())
        conn.execute("UPDATE contents SET media='video.mp4',media_expires=? WHERE id=?", (time.time() - 1, article))
        old, _ = library.insert_content(conn, post("BVolder"))
        conn.execute("UPDATE contents SET ignored=1,discovered=? WHERE id=?", (time.time() - 10 * 86400, old))
    cached = database / "media" / article / "video.mp4"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"cached")
    library.schedule()
    assert not cached.exists()
    assert library.full(article)["body"] == post().body

    with closing(TestClient(application)) as client:
        assert client.post("/api/v1/session", json={"password": "reading-test-password"}).is_success
        path = f"/api/v1/contents/{article}"
        counts = "/api/v1/reading/counts"
        assert client.get("/api/v1/settings/reading").json() == {"percent": 50}
        assert client.patch(path, json={"favorite": True}).is_success
        assert client.get(counts).json()["pending"] == 1
        first = "0b2a5fde-ed3f-4434-a52a-6fa810f6bf33"
        second = "7855deae-b8a8-443c-baf6-d94d43b7787f"

        def send(session, ranges, elapsed, version=0):
            response = client.post(path + "/reading", json={
                "version": version, "session": session, "track": "article", "ranges": ranges, "elapsed": elapsed,
            })
            assert response.is_success
            return response.json()

        assert send(first, [[0, 3000]], 4000)["percent"] == 30
        assert send(first, [[0, 3000]], 4000)["read_at"] is None
        assert send(second, [[2000, 5000]], 3999)["read_at"] is None
        assert send(second, [], 4000)["read_at"]
        assert client.get(counts).json() == {"collected": 1, "pending": 0, "monitor": 0, "shared": 0, "manual_pending": 0}
        assert client.get("/api/v1/contents?view=collected").json()[0]["id"] == article
        assert client.get("/api/v1/contents?view=read").json()[0]["id"] == article
        assert client.patch(path, json={"ignored": True}).json()["reading"]["ignored"]
        assert client.get(counts).json()["pending"] == 0
        assert client.get("/api/v1/contents?view=ignored&q=测试").json()[0]["id"] == article
        assert client.patch(path, json={"ignored": False}).json()["reading"]["read_at"]
        restored = client.patch(path, json={"restore": True}).json()
        assert restored["favorite"] and restored["reading"]["version"] == 1
        assert send(second, [[0, 9000]], 10000)["percent"] == 0
        assert client.patch(f"/api/v1/contents/{old}", json={"restore": True}).is_success
        assert client.get(counts).json()["pending"] == 2
        assert client.put("/api/v1/settings/reading", json={"percent": 70}).is_success
        assert send(second, [[0, 5000]], 10000, version=1)["read_at"] is None
        assert send(second, [[5000, 7000]], 10000, version=1)["read_at"]


def test_monitor_transcription_preference_and_share_reuse(database, monkeypatch):
    from lgk import api

    def sample(key):
        return platforms.Content("bilibili", key, f"https://www.bilibili.com/video/{key}",
                                 "视频标题", "作者", "video", description="短简介")

    baseline, monitored, next_video = map(sample, ("BVbefore", "BVmonitor", "BVnext"))
    posts = [baseline]

    async def feed(*args):
        return "作者", posts, None, None

    async def detail(url):
        return next(item for item in (baseline, monitored, next_video) if item.url == url)

    async def no_subtitles(content):
        return []

    async def never_download(*args, **kwargs):
        pytest.fail("收录简介时不应下载音视频")

    monkeypatch.setattr(platforms, "creator_posts", feed)
    monkeypatch.setattr(platforms, "get_content", detail)
    monkeypatch.setattr(platforms, "subtitles", no_subtitles)
    monkeypatch.setattr(platforms, "prepare_video", never_download)
    monkeypatch.setattr(speech, "verified_model", lambda: None)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO creators(id,platform,external_id,url,name,next_check) VALUES(?,?,?,?,?,?)",
                     ("author", "bilibili", "123", "https://space.bilibili.com/123/video", "作者", time.time()))
    assert api.asr()["auto_transcribe_monitored"] is False
    api.asr_preferences(api.ASRPreferences(auto_transcribe_monitored=True))
    assert asyncio.run(library.monitor("baseline", {"id": "author"})) == {"new_count": 0}
    assert not db.rows("SELECT * FROM jobs")
    api.asr_preferences(api.ASRPreferences(auto_transcribe_monitored=False))
    posts.append(monitored)
    asyncio.run(library.monitor("monitor", {"id": "author"}))
    saved_id = library.list_contents("today")[0]["id"]
    assert jobs.claim(["brief", "process"]) is None
    assert library.full(saved_id)["brief"] is None
    with db.connect(write=True) as conn:
        library.mark(conn, saved_id, favorite=True)
    assert jobs.claim(["process"]) is None
    assert api.subscription_feed(creator="author", limit=1)["more"]
    first = api.subscription_feed(creator="author", limit=1)
    last = first["items"][-1]
    second = api.subscription_feed(creator="author", limit=1, snapshot=first["snapshot"],
                                   before=last["sort_time"], after_id=last["id"])
    assert len(second["items"]) == 1 and second["items"][0]["id"] != last["id"]
    assert not second["more"]

    result = asyncio.run(library.resolve_job("agent", {"url": monitored.url, "agent_id": "agent", "note": None}))
    again = asyncio.run(library.resolve_job("paste", {"url": monitored.url, "agent_id": None, "note": None}))
    assert result == again and result["content_id"] == saved_id
    with pytest.raises(jobs.JobError, match="启用本地转写"):
        asyncio.run(library.process(result["job_id"], {"id": saved_id}))

    mock_audio = database / "video.mp4"
    segments = [{"start": 0.0, "end": 1.0, "text": "完整文稿"}]

    async def get_audio(job_id, content, *, audio_only):
        assert audio_only
        return mock_audio

    async def transcribe(path, model, *, terms):
        assert path == mock_audio and model == "small"
        return segments

    monkeypatch.setattr(speech, "verified_model", lambda: "small")
    monkeypatch.setattr(platforms, "prepare_video", get_audio)
    monkeypatch.setattr(speech, "transcribe", transcribe)
    asyncio.run(library.process(result["job_id"], {"id": saved_id}))
    assert library.full(saved_id)["transcript"]["segments"] == segments
    again = asyncio.run(library.resolve_job("done-share", {"url": monitored.url, "agent_id": None, "note": None}))
    assert again == {"content_id": saved_id}

    api.asr_preferences(api.ASRPreferences(auto_transcribe_monitored=True))
    db.initialize()
    assert api.asr()["auto_transcribe_monitored"] is True
    posts.append(next_video)
    asyncio.run(library.monitor("next", {"id": "author"}))
    api.asr_preferences(api.ASRPreferences(auto_transcribe_monitored=False))
    next_id = library.list_contents("today")[0]["id"]
    assert library.full(next_id)["jobs"][0]["kind"] == "process"


def test_rest_and_mcp_same_submission(database, monkeypatch):
    async def fake_content(url):
        return post()
    monkeypatch.setattr(platforms, "get_content", fake_content)
    with TestClient(application) as client:
        assert client.get("/api/v1/ideas").status_code == 401
        assert client.post("/api/v1/session", json={"password": "example-test-password"},
                           headers={"Origin": "https://other.invalid"}).status_code == 403
        assert client.post("/api/v1/session", json={"password": "example-test-password"}).status_code == 200
        created = client.post("/api/v1/agents", json={"name": "test agent", "scopes": ["submit", "read", "analysis"]}).json()
        token_path = "/api/v1/agents/" + created["id"] + "/token"
        revealed = client.get(token_path)
        assert revealed.json() == {"token": created["token"]}
        assert revealed.headers["cache-control"] == "no-store"
        assert created["token"] not in client.get("/api/v1/agents").text
        headers = {
            "Authorization": "Bearer " + created["token"],
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-03-26",
        }

        def call(name, arguments=None):
            result = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            })
            assert result.status_code == 200, result.text
            payload = result.json()["result"]
            assert not payload.get("isError"), payload
            return payload.get("structuredContent") or json.loads(payload["content"][0]["text"])

        assert call("lgk_ping")["ok"]
        url = post().url
        status = client.post("/api/v1/contents", json={"url": url}).json()
        sent = call("submit_content", {"url": url, "note": "test DM"})
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            mcp_status = call("get_job_status", sent)
            rest_status = client.get("/api/v1/jobs/" + status["job_id"]).json()
            if mcp_status["state"] == rest_status["state"] == "done":
                break
            time.sleep(.05)
        assert mcp_status["state"] == rest_status["state"] == "done"
        content_id = mcp_status["result"]["content_id"]
        assert content_id == rest_status["result"]["content_id"]
        assert len(client.get("/api/v1/contents?view=today&source=share").json()) == 1
        proposal = call("add_agent_analysis", {"content_id": content_id, "body": "可采纳的建议", "suggest_as_idea": True})
        assert client.get("/api/v1/ideas").json() == []
        assert client.post("/api/v1/approvals/" + proposal["approval_id"], json={"approve": True}).status_code == 200
        assert client.get("/api/v1/ideas").json()[0]["analysis_id"] == proposal["analysis_id"]
        assert client.get("/api/v1/contents?view=assets").json() == []
        assert client.patch(f"/api/v1/contents/{content_id}", json={"favorite": True}).is_success
        assets = client.get("/api/v1/export?view=assets").content
        with ZipFile(BytesIO(assets)) as archive:
            assert json.loads(archive.read("lingganku.json"))["contents"][0]["id"] == content_id
        todays = client.get("/api/v1/export?view=today").content
        with ZipFile(BytesIO(todays)) as archive:
            assert json.loads(archive.read("lingganku.json"))["contents"][0]["id"] == content_id

        rotated = client.post(token_path).json()["token"]
        assert rotated != created["token"]
        assert client.post("/mcp", headers=headers, json={}).status_code == 401
        headers["Authorization"] = "Bearer " + rotated
        assert call("lgk_ping")["ok"]
        assert client.delete("/api/v1/agents/" + created["id"]).status_code == 200
        assert client.get(token_path).status_code == 404
        assert client.post("/mcp", headers=headers, json={}).status_code == 401
        for empty in ({}, {"scopes": []}):
            assert client.post("/api/v1/agents", json={"name":"empty", **empty}).status_code == 422
        reader = client.post("/api/v1/agents", json={"name":"reader","scopes":["read"]}).json()
        assert json.loads(agents.find(reader["token"])["scopes"]) == ["read"]
        headers["Authorization"] = "Bearer " + reader["token"]
        assert call("lgk_ping")["ok"]
        assert call("get_content", {"content_id":content_id})["id"] == content_id
        for name, args in (("submit_content", {"url":url}),
                           ("add_agent_analysis", {"content_id":content_id,"body":"forbidden"})):
            denied = client.post("/mcp", headers=headers, json={
                "jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{"name":name,"arguments":args}
            }).json()["result"]
            assert denied["isError"] and "权限" in denied["content"][0]["text"]
        def cli(command, **options):
            return client.post("/cli/v1/run", headers=headers, json={"command":command, **options})
        assert cli("tasks").status_code == 200
        for command in ("submit","favorite","idea","analysis","process","document"):
            assert cli(command,id=content_id).status_code == 403
        assert cli("stats followers",refresh=True).status_code == 403
        assert client.delete("/api/v1/agents/" + reader["id"]).status_code == 200
        assert cli("tasks").status_code == 401
        assert client.post("/mcp", headers=headers, json={}).status_code == 401
        client.cookies.clear()
        assert client.get(token_path).status_code == 401


def test_xhs_structured_note_preserves_body_and_image_order():
    key = "6a8d6df50000000021026ecc"
    note = {
        "noteId": key,
        "type": "normal",
        "title": "图文笔记",
        "desc": "Keep undefined as text.",
        "user": {"nickname": "作者"},
        "imageList": [{"urlDefault": "https://sns-webpic.xhscdn.com/first.jpg"},
                      {"urlDefault": "https://sns-webpic.xhscdn.com/second.jpg"}],
    }
    state = json.dumps({"note": {"noteDetailMap": {key: {"note": note}}}, "missing": None})
    html = "<script>window.__INITIAL_STATE__=" + state.replace('"missing": null', '"missing": undefined') + ";</script>"
    assert platforms.xhs_note(html, "another") is None
    parsed = platforms.xhs_note(html, key)
    item = platforms.xhs_content(parsed, f"https://www.xiaohongshu.com/explore/{key}", key)
    assert (item.title, item.author, item.kind, item.body) == ("图文笔记", "作者", "image", note["desc"])
    assert item.cover == item.images[0]
    assert item.images[1].endswith("/second.jpg")


def test_resharing_an_item_updates_expired_share_link(database, monkeypatch):
    original = post("BVsame")
    fresh_link = original.url + "?share_token=new"
    with db.connect(write=True) as conn:
        content_id, _ = library.insert_content(conn, original)

    async def read_content(url):
        item = post("BVsame")
        item.url = url
        return item

    monkeypatch.setattr(platforms, "get_content", read_content)
    resolved = asyncio.run(library.resolve_job("reshare", {"url": fresh_link, "agent_id": None, "note": None}))
    assert resolved["content_id"] == content_id
    assert library.get(content_id)["url"] == fresh_link
    assert db.one("SELECT count(*) AS items FROM contents")["items"] == 1


def test_bili_archives_counts_only_recent_works():
    from datetime import datetime, timedelta
    from lgk import metrics

    now = datetime.now()
    recent = {"Archive": {"bvid": "BVrecent", "title": "近期发布的作品", "ptime": now.timestamp()}, "stat": {"view": 23}}
    older = {"Archive": {"bvid": "BVold", "ptime": (now - timedelta(days=9)).timestamp()}, "stat": {"view": 100}}

    class Response:
        ok = True

        async def json(self):
            return {"code": 0, "data": {"arc_audits": [recent, older], "page": {"count": 2}}}

    class Page:
        request = None

        def __init__(self):
            self.request = self

        async def get(self, _, *, params, **options):
            assert params["status"] == "pubed"
            return Response()

    snapshot = asyncio.run(metrics.bili_archives(Page(), "account", "创作账号", 7))
    assert snapshot["posts"] == 2
    assert snapshot["value"] == 23
    assert snapshot["metric"] == "cumulative_views"
    assert snapshot["coverage"] == "1 条区间发布作品的累计播放量"
    assert {w["id"] for w in snapshot["inventory"]} == {"BVrecent", "BVold"}
    assert snapshot["works"] == [{"id": "BVrecent", "title": "近期发布的作品", "day": metrics.creator_day(now.timestamp()),
                                  "kind": "视频", "published": now.timestamp(), "views": 23}]


def test_work_history_is_scoped_and_handles_legacy_counts(database):
    from datetime import date
    from lgk import work_metrics

    today = date(2026, 12, 4)
    day = today.isoformat()
    work = work_metrics.publication("123", "同标题", 42, day, "视频", views=100)
    with db.connect(write=True) as conn:
        for captured, views in [(3601, 98), (3700, 100), (3699, 99), (7201, 101)]:
            work_metrics.record(conn, "douyin", {"identity": "me", "works": [{**work, "views": views}],
                                                 "captured_at": captured})
        for platform, identity in [("bilibili", "me"), ("douyin", "other")]:
            work_metrics.record(conn, platform, {"identity": identity, "works": [{**work, "views": 12}],
                                                 "captured_at": 4000})
        work_metrics.record(conn, "douyin", {"identity": "me", "captured_at": 7201, "works": [
            {**work, "id": "456", "views": None}, {**work, "id": "old", "day": "2026-11-01"}]})
    legacy = {"captured_at": 3600, "works": [{"title": "同标题", "day": day, "views": 30},
                                             {"title": "缓存作品", "day": day, "views": 0}]}
    rows = work_metrics.recent("douyin", "me", legacy, 7, today)
    assert len(rows) == 3
    assert next(r for r in rows if r.get("id") == "123")["history"] == [[3601, 98], [3699, 99], [3700, 100], [7201, 101]]
    assert next(r for r in rows if r.get("id") == "456")["history"] == []
    assert next(r for r in rows if r["title"] == "缓存作品")["history"] == [[3600, 0]]


def test_owner_post_metrics_preserve_missing_and_zero(monkeypatch):
    import httpx
    from lgk import metrics

    def respond(request):
        path = request.url.path
        if path.endswith("/tweets"):
            assert request.url.params["exclude"] == "retweets,replies"
            return httpx.Response(200, json={"data": [{"id": "1", "created_at": "2026-12-03T23:30:00Z",
                "text": "短文", "public_metrics": {"like_count": 0}, "note_tweet": {"text": "完整文字"}}]})
        if path.endswith("/playlistItems"):
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": "abc"}}]})
        assert path.endswith("/videos") and request.url.params["id"] == "abc"
        return httpx.Response(200, json={"items": [{"id": "abc",
            "snippet": {"title": "视频标题", "publishedAt": "2026-12-03T23:30:00Z"}, "statistics": {"viewCount": "0"}}]})

    def client(*_):
        return httpx.AsyncClient(base_url="https://api.x.com/2/", transport=httpx.MockTransport(respond))

    monkeypatch.setattr(platforms, "x_api_client", client)
    tweet, = asyncio.run(metrics.x_works("owner", "test"))
    assert (tweet["kind"], tweet["title"], tweet["likes"], tweet["day"]) == ("文字", "完整文字", 0, "2026-12-04")
    assert "views" not in tweet

    async def uploads():
        async with client() as session:
            return await metrics.youtube_works(session, "uploads")

    video, = asyncio.run(uploads())
    assert (video["id"], video["views"], video["day"]) == ("abc", 0, "2026-12-04")
    assert "comments" not in video


def test_iris_search_respects_scope_dates_and_deletion(database):
    from lgk import iris_search
    start, end = iris_search.month_range("上个月")
    with db.connect(write=True) as conn:
        current, _ = library.insert_content(conn, post())
        other, _ = library.insert_content(conn, post("BVother"))
        first = library.save_idea(conn, current, "满足感来自专注。")
        second = library.save_idea(conn, other, "满足感也来自散步。")
        removed = library.save_idea(conn, other, "关于满足感的旧稿")
        conn.execute("UPDATE ideas SET created=?", ((start + end) / 2,))
        conn.execute("UPDATE ideas SET deleted=? WHERE id=?", (time.time(), removed))
        library.mark(conn, other, favorite=True)
        conn.execute("UPDATE contents SET discovered=? WHERE id=?", (start, other))
    assert {x["id"] for x in iris_search.find_cards("找上个月关于满足感的灵感", current)} == {first, second}
    assert [x["id"] for x in iris_search.find_cards("找这篇作品里关于满足感的灵感", current)] == [first]
    assert iris_search.find_cards("帮我找上个月收藏的作品", current) == []
    assert [x["id"] for x in iris_search.find_cards("帮我找本月收藏的作品", current)] == [other]
    assert iris_search.find_cards("总结一下这篇文章", current) is None


def test_iris_cancellation_and_turn_provenance(database, monkeypatch):
    from lgk import api, iris_cli, work_ai
    with db.connect(write=True) as conn:
        current, _ = library.insert_content(conn, post())
        other, _ = library.insert_content(conn, post("BVother"))
    question = api.WorkQuestion(question="请概括这句话", engine="codex")
    job = api.ask_about_work(current, question)["job_id"]
    assert not asyncio.run(api.stop_work_chat(other, job))["stopped"]
    assert asyncio.run(api.stop_work_chat(current, job))["stopped"]
    assert jobs.claim(["work_chat"]) is None
    assert work_ai.conversation(current)["pending"]["error_code"] == "CANCELLED"
    next_job = api.ask_about_work(current, question)["job_id"]

    async def fake_cli(job_id, engine, model, prompt, update):
        assert engine == "codex" and job_id == next_job
        update('```json\n{"answer":"这是一句')
        assert jobs.previews[job_id]["answer"] == "这是一句"
        return "fixture", json.dumps({"answer": "这是一句话。", "citations": [{"index": 0, "quote": "不存在的引文"}]})

    monkeypatch.setattr(iris_cli, "complete", fake_cli)
    jobs.claim(["work_chat"])
    asyncio.run(work_ai.answer(next_job, {"id": current, **question.model_dump()}))
    assert not asyncio.run(api.stop_work_chat(current, next_job))["stopped"]
    assert work_ai.conversation(current)["turns"][0]["citations"] == []
    note = api.idea(api.Idea(content_id=current, text="采纳回复", work_turn_id=next_job))
    assert db.one("SELECT work_turn_id FROM ideas WHERE id=?", (note["id"],))["work_turn_id"] == next_job
    with pytest.raises(api.HTTPException):
        api.idea(api.Idea(content_id=other, text="另一篇", work_turn_id=next_job))


def test_mixed_media_subscription_checks_original_only_when_requested(database, monkeypatch):
    from lgk import api

    card = platforms.Content("xhs", "note1", "https://example.org/note1", "新笔记", "作者", "image")
    video = platforms.Content("xhs", "note1", card.url, "视频笔记", "作者", "video")
    async def original(url):
        assert url == card.url
        return video

    monkeypatch.setattr(platforms, "get_content", original)
    with db.connect(write=True) as conn:
        content_id, _ = library.insert_content(conn, card)
        conn.execute("UPDATE contents SET card_only=1 WHERE id=?", (content_id,))
    detail = asyncio.run(api.original(content_id))
    assert detail["kind"] == "video" and not detail["card_only"]
    assert not db.rows("SELECT id FROM jobs")
    api.process(content_id)
    asyncio.run(library.monitor_detail("automatic", {"id": content_id}))
    assert len(db.rows("SELECT id FROM jobs WHERE kind='process'")) == 1


def test_douyin_creator_share_text(monkeypatch):
    async def expand(url, **kwargs):
        assert url == "https://v.douyin.com/demo/"
        return "https://www.iesdouyin.com/share/user/MS4w.test-id/?from=share"

    monkeypatch.setattr(platforms, "expand", expand)
    share = "3- 长按复制此条消息，打开抖音搜索，查看示例博主主页 https://v.douyin.com/demo/）。 01/02"
    assert asyncio.run(platforms.creator(share)) == (
        "douyin", "MS4w.test-id", "https://www.douyin.com/user/MS4w.test-id",
    )

    async def video_redirect(url, **kwargs):
        return "https://www.douyin.com/video/123"

    monkeypatch.setattr(platforms, "expand", video_redirect)
    with pytest.raises(jobs.JobError, match="指向作品"):
        asyncio.run(platforms.creator(share))


def test_douyin_subscription_cards_require_matching_author():
    cover = "https://p3-pc.douyinpic.com/example.webp"
    author = {"sec_uid": "creator", "nickname": "作者"}
    payload = {"aweme_list": [
        {"aweme_id": "101", "author": author, "desc": "她的作品", "create_time": 1760000000,
         "video": {"cover": {"url_list": [cover]}}},
        {"aweme_id": "102", "author": {"sec_uid": "somebody-else"}, "desc": "热门推荐"},
        {"aweme_id": "103", "desc": "不明出处"},
        {"aweme_id": "104", "author": author, "images": [{"url_list": [cover]}]},
    ]}
    video, photo = platforms.douyin_profile_cards(payload, "creator")
    assert (video.external_id, video.cover, video.published) == ("101", cover, "1760000000")
    assert (photo.external_id, photo.kind, photo.cover) == ("104", "image", cover)


def test_old_work_growth_and_on_demand_report_cache(database, monkeypatch):
    from datetime import datetime
    from lgk import metrics, work_metrics, work_reports

    now = time.time()
    old = work_metrics.publication("old", "去年的视频", 1, "2025-01-01", "视频", views=1)
    platforms.record_account("douyin", "owner", "ok", "me", "我的账号")
    with db.connect(write=True) as conn:
        for t, v in [(now-86400, 11), (now, 18)]:
            work_metrics.record(conn, "douyin", {"identity":"me", "captured_at":t, "works":[{**old, "views":v}]})
        work_metrics.record(conn, "douyin", {"identity":"me", "captured_at":now, "works":[{**old,"id":"new"}]})
    today = datetime.now(metrics.CREATOR_TZ).date()
    g = work_metrics.growth("douyin", "me", 7, today)
    assert (g["tracked"],g["comparable"],[w["id"] for w in g["works"]]) == (2,1,["old"])
    assert g["works"][0]["history"] == [[now-86400,11],[now,18]]
    assert not work_metrics.recent("douyin","me",None,7,today)
    calls = []
    async def read(platform, role, url, action):
        calls.append(platform)
        await asyncio.sleep(.01)
        return work_reports.daily_points([("2026-12-01", "1044.000000"), ("2026-12-02", 0)])
    monkeypatch.setattr(platforms, "on_page", read)
    async def look():
        return await asyncio.gather(work_reports.refresh("douyin","old"),work_reports.refresh("douyin","old"))
    first, second = asyncio.run(look())
    assert first == second and first["series"] == [["2026-12-01",1044],["2026-12-02",0]]
    assert calls == ["douyin"]
    platforms.record_account("douyin","owner","ok","another","另一个账号")
    with pytest.raises(jobs.JobError):
        asyncio.run(work_reports.refresh("douyin","old"))


def test_article_cards_resolve_only_unique_local_targets(database):
    from lgk import api

    target = "https://x.com/i/article/100"
    intro = "这段是发帖人自己的话。"

    def add(key, complete):
        body = "文章正文" if complete else ""
        article = {"url": target, "intro": "" if complete else intro,
                   "blocks": [{"type": "unstyled", "text": body}] if complete else []}
        data = platforms.Content("x", key, "https://x.com/a/status/" + key,
                                 "标题" if complete else intro, "作者", "text",
                                 body=body, article=article)
        with db.connect(write=True) as conn:
            return library.insert_content(conn, data, "author")[0]

    def rows():
        for feed in (library.list_contents(), api.subscription_feed("author", limit=30)["items"]):
            yield {row["id"]: row for row in feed}

    with db.connect(write=True) as conn:
        conn.execute("""INSERT INTO creators(id,platform,external_id,url,name,next_check)
                        VALUES('author','x','a','https://x.com/a','作者',0)""")
    post_id = add("1", False)
    for feed in rows():
        assert feed[post_id]["article_intro"] == intro
        assert not feed[post_id].get("linked_article")
    article_id = add("2", True)
    for feed in rows():
        linked = feed[post_id]["linked_article"]
        assert linked["id"] == article_id != post_id
        assert linked["title"] == "标题" and linked["post_body"] == "文章正文"
        assert not feed[article_id].get("linked_article")
        assert "article" not in feed[article_id]
    add("3", True)
    for feed in rows():
        assert not feed[post_id].get("linked_article")
