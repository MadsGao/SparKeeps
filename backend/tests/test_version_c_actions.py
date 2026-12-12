import time

import pytest
from fastapi import HTTPException

from lgk import api, db, library, platforms


@pytest.fixture
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()


def subscription_sample():
    with db.connect(write=True) as connection:
        connection.execute("INSERT INTO creators(id,platform,external_id,url,name,next_check) VALUES (?,?,?,?,?,?)",
                           ("creator", "x", "author", "https://x.com/author", "作者", time.time()))
        ids = []
        for index in range(3):
            post = platforms.Content("x", f"post-{index}", f"https://x.com/author/status/{index}",
                                     f"帖子 {index}", "作者", "text", body=f"内容 {index}")
            content_id, _ = library.insert_content(connection, post, creator_id="creator")
            connection.execute("UPDATE contents SET subscription_verified=1,published=?,favorite=? WHERE id=?",
                               (str(1700000000 + index), int(index == 1), content_id))
            ids.append(content_id)
    return ids


def test_subscription_delete_removes_material_and_blocks_monitor_reimport(isolated_database):
    ids = subscription_sample()
    with db.connect(write=True) as connection:
        library.save_idea(connection, ids[1], "被删帖子上的独立笔记")
        library.save_idea(connection, ids[0], "邻项笔记")
    assert [row["id"] for row in api.subscription_feed(limit=30)["items"]] == ids[::-1]
    assert api.delete_subscription_post(ids[1]) == {"ok": True}
    assert db.one("SELECT 1 FROM contents WHERE id=?", (ids[1],)) is None
    assert db.one("SELECT 1 FROM deleted_subscription_posts WHERE platform='x' AND external_id='post-1'")
    assert db.one("SELECT content_id FROM ideas WHERE text='被删帖子上的独立笔记'")["content_id"] is None
    assert db.one("SELECT content_id FROM ideas WHERE text='邻项笔记'")["content_id"] == ids[0]
    assert [row["id"] for row in api.subscription_feed(limit=30)["items"]] == [ids[2], ids[0]]
    with db.connect(write=True) as connection:
        post = platforms.Content("x", "post-1", "https://x.com/author/status/1", "帖子 1", "作者", "text")
        assert library.insert_content(connection, post, creator_id="creator") == (None, False)
    assert db.one("SELECT 1 FROM contents WHERE platform='x' AND external_id='post-1'") is None
    assert db.one("SELECT 1 FROM contents WHERE id=?", (ids[0],))
    with pytest.raises(HTTPException) as error:
        api.delete_subscription_post(ids[1])
    assert error.value.status_code == 404


def test_subscription_delete_failure_rolls_back_and_can_retry(isolated_database):
    ids = subscription_sample()
    with db.connect(write=True) as connection:
        connection.execute("CREATE TRIGGER fail_delete BEFORE DELETE ON contents BEGIN SELECT RAISE(ABORT,'sample failure'); END")
    with pytest.raises(Exception, match="sample failure"):
        api.delete_subscription_post(ids[1])
    assert db.one("SELECT 1 FROM contents WHERE id=?", (ids[1],))
    assert db.one("SELECT 1 FROM deleted_subscription_posts WHERE platform='x' AND external_id='post-1'") is None
    with db.connect(write=True) as connection:
        connection.execute("DROP TRIGGER fail_delete")
    assert api.delete_subscription_post(ids[1]) == {"ok": True}


def test_old_hidden_post_stays_hidden_without_restore_route(isolated_database):
    ids = subscription_sample()
    with db.connect(write=True) as connection:
        connection.execute("INSERT INTO hidden_subscription_posts(content_id,hidden_at) VALUES (?,?)", (ids[1], time.time()))
    assert [row["id"] for row in api.subscription_feed(limit=30)["items"]] == [ids[2], ids[0]]
    assert db.one("SELECT 1 FROM contents WHERE id=?", (ids[1],))
    assert not any(route.path == "/subscriptions/hidden/{content_id}" for route in api.router.routes)


def test_article_and_video_delete_are_real(isolated_database):
    entries = [platforms.Content("x", "article-1", "https://x.com/i/article/1", "示例文章", "作者", "text",
                                 article={"blocks": [{"type": "unstyled", "text": "正文"}]}),
               platforms.Content("bilibili", "video-1", "https://bilibili.com/video/video-1", "视频", "作者", "video")]
    with db.connect(write=True) as connection:
        ids = [library.insert_content(connection, entry)[0] for entry in entries]
    for content_id in ids:
        assert api.delete_article(content_id) == {"ok": True}
        assert db.one("SELECT id FROM contents WHERE id=?", (content_id,)) is None
        with pytest.raises(HTTPException) as error:
            api.delete_article(content_id)
        assert error.value.status_code == 404


def test_update_anchored_note_keeps_identity_and_updates_tags_atomically(isolated_database):
    content_id = subscription_sample()[0]
    anchor = {"layer": "author", "fragments": [{"source": "article:0", "offset": 0, "text": "原文"}]}
    with db.connect(write=True) as connection:
        idea_id = library.save_idea(connection, content_id, "旧笔记", "原文", anchor, tags=["原标签"])
        library.save_idea(connection, content_id, "另一条笔记", tags=["其他标签"])
    before = {entry["id"]: entry for entry in api.ideas(content_id)}

    with pytest.raises(HTTPException) as error:
        api.update_idea(idea_id, api.IdeaUpdate(text="不能单独提交这些文字", tags=[" "]))
    assert error.value.status_code == 422
    assert {entry["id"]: entry for entry in api.ideas(content_id)} == before

    api.update_idea(idea_id, api.IdeaUpdate(text="新笔记", tags=[" 新标签 ", "新标签"]))
    assert {entry["id"]: entry for entry in api.ideas(content_id)} == {
        **before, idea_id: {**before[idea_id], "text": "新笔记", "tags": ["新标签"]},
    }
    assert set(api.idea_tags()) == {"原标签", "其他标签", "新标签"}

    api.update_idea(idea_id, api.IdeaUpdate(text="仅改文字"))
    assert next(entry for entry in api.ideas(content_id) if entry["id"] == idea_id)["tags"] == ["新标签"]
    api.update_idea(idea_id, api.IdeaUpdate(tags=[]))
    assert next(entry for entry in api.ideas(content_id) if entry["id"] == idea_id)["tags"] == []


def test_arrivals_are_stable_scoped_and_separate_from_history(isolated_database):
    ids = subscription_sample()
    def attach(post_id):
        with db.connect(write=True) as conn:
            conn.execute("INSERT INTO sources VALUES(?,?,'monitor',NULL,NULL,?)", (db.uid(), post_id, time.time()))

    attach(ids[0])
    base = api.subscription_feed(limit=1)["snapshot"]
    api.delete_subscription_post(ids[0])
    with db.connect(write=True) as conn:
        conn.execute("UPDATE contents SET historical=1 WHERE id=?", (ids[1],))
    attach(ids[1])
    attach(ids[2])
    attach(ids[2])
    assert api.subscription_feed(limit=1, snapshot=base)["items"] == []
    assert api.subscription_feed(limit=1, since=base, creator="other")["items"] == []
    page = api.subscription_feed(limit=1, since=base)
    assert [p["id"] for p in page["items"]] == [ids[2]] and not page["more"]
    assert not api.subscription_feed(limit=1, since=page["snapshot"])["items"]
    api.delete_subscription_post(ids[2])
    assert not api.subscription_feed(limit=1, since=base)["items"]


def test_retry_is_silent_and_success_clears_monitor_error(isolated_database, monkeypatch):
    import asyncio
    from lgk import jobs

    subscription_sample()
    platforms.record_account("x", "scout", "ok", identity="sample")
    async def fail(*args):
        raise jobs.JobError("MONITOR_EMPTY", "未返回作品", retry=True)

    monkeypatch.setattr(platforms, "creator_posts", fail)
    task = jobs.submit("monitor", {"id": "creator"})
    with pytest.raises(jobs.JobError):
        asyncio.run(library.monitor(task, {"id": "creator"}))
    assert not api.creators()[0]["error"]
    assert db.one("SELECT state FROM accounts")["state"] == "ok"
    with db.connect(write=True) as conn:
        conn.execute("UPDATE jobs SET state='failed', attempts=3 WHERE id=?", (task,))
    creator = api.creators()[0]
    assert (creator["error_code"], creator["account_key"]) == ("MONITOR_EMPTY", "scout:sample")

    async def empty(*args):
        return "作者", [], None, None

    monkeypatch.setattr(platforms, "creator_posts", empty)
    asyncio.run(library.monitor("recovered", {"id": "creator"}))
    assert not api.creators()[0]["error"]
    assert len(api.subscription_feed(limit=30)["items"]) == 3


def test_multi_page_arrivals_and_shared_reuse(isolated_database, monkeypatch):
    import asyncio

    subscription_sample()
    posts = []
    async def feed(*args):
        return "作者", posts, None, None

    monkeypatch.setattr(platforms, "creator_posts", feed)
    def batch(start, size):
        for i in range(start, start + size):
            posts.append(platforms.Content("x", str(i), f"https://example.invalid/{i}", "样例", "作者",
                                           "text", published="1700000000"))

    batch(0, 5)
    asyncio.run(library.monitor("first", {"id": "creator"}))
    assert not api.subscription_feed(limit=100, since=0)["items"]
    base = api.subscription_feed(limit=1)["snapshot"]
    batch(5, 104)
    with db.connect(write=True) as conn:
        shared, _ = library.insert_content(conn, posts[-1])
        conn.execute("INSERT INTO sources VALUES(?,?,'share',NULL,NULL,?)", (db.uid(), shared, time.time()))
    asyncio.run(library.monitor("second", {"id": "creator"}))
    page = api.subscription_feed(limit=100, since=base)
    assert page["more"]
    batch(109, 2)
    asyncio.run(library.monitor("third", {"id": "creator"}))
    last = page["items"][-1]
    tail = api.subscription_feed(limit=100, since=base, snapshot=page["snapshot"],
                                 before=last["sort_time"], after_id=last["id"])
    ids = {item["id"] for item in page["items"] + tail["items"]}
    assert not tail["more"] and len(ids) == 103 and shared not in ids
    assert len(api.subscription_feed(limit=100, since=page["snapshot"])["items"]) == 2


@pytest.mark.parametrize("status,code,retry", [
    (401, "X_API_INVALID", False),
    (403, "X_API_ERROR", False),
    (429, "X_API_ERROR", True),
    (503, "X_API_ERROR", True),
])
def test_subscription_token_failure_requires_explicit_rejection(status, code, retry):
    import asyncio
    import httpx
    from lgk import jobs

    class Client:
        async def get(self, *args, **kwargs):
            return httpx.Response(status)

    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(platforms.x_api_read(Client(), "/local", {}))
    assert (exc.value.code, exc.value.retry) == (code, retry)


@pytest.mark.parametrize("cookies,code,retry", [
    ([], "CREDENTIAL_MISSING", False),
    ([{"name": "sessionid"}], "MONITOR_EMPTY", True),
])
def test_douyin_no_response_is_not_proof_of_expiration(monkeypatch, cookies, code, retry):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    from lgk import jobs

    async def local_page(platform, role, url, read):
        page = Mock()
        page.expect_response.side_effect = platforms.BrowserTimeout("fixture")
        page.context.cookies = AsyncMock(return_value=cookies)
        return await read(page)

    monkeypatch.setattr(platforms, "on_page", local_page)
    with pytest.raises(jobs.JobError) as exc:
        asyncio.run(platforms.douyin_creator_posts("creator", "https://example.invalid/"))
    assert (exc.value.code, exc.value.retry) == (code, retry)
