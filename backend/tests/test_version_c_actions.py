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
