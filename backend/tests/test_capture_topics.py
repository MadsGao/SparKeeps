import asyncio
import pytest
from lgk import api, db, library, platforms, public_meta, web_delivery
from lgk.capture_topics import strip_topics
from test_mvp import database
from test_sync_schedule import lab


@pytest.mark.parametrize("raw,clean", [
    ("正文#旅行#城市 ＃夏天\n#vlog", "正文"), ("#美食[话题]# ＃美好生活[话题]＃", ""),
    ("开头 #重要 中间#末尾", "开头 #重要 中间"), ("#标题\n段落 #发现", "#标题\n段落"),
    ("#话题#另一个", ""), ("C# #编程", "C#"), ("## Heading", "## Heading"),
    ("https://a.co/a#anchor #分享", "https://a.co/a#anchor"),
    ("https://a.co/a#anchor", "https://a.co/a#anchor"), ("issue #123", "issue #123"),
    ("正文 #中间[话题]# 仍是正文", "正文 #中间[话题]# 仍是正文"),
    ("# Markdown 标题", "# Markdown 标题"), ("##无空格", "##无空格"),
    ("C#开发", "C#开发"), ("\\#literal", "\\#literal"),
])
def test_suffix(raw, clean):
    assert strip_topics(raw) == strip_topics(clean) == clean


@pytest.mark.parametrize("platform", ["xhs", "x", "douyin", "youtube", "bilibili"])
@pytest.mark.parametrize("kind", ["video", "text", "image"])
def test_capture(platform, kind):
    raw = "文字#话题 ＃第二个"
    item = platforms.Content(platform, "k", "", raw[:5], "", kind, raw, raw)
    assert (item.title, item.description, item.body) == ("文字",)*3
    article = platforms.Content(platform, "k", "", "原题", "", kind, body=raw, article={"blocks":[raw]})
    assert article.body == raw


def test_local_refresh_and_legacy(database, monkeypatch):
    raw = "收录#摄影"
    async def fetch(url):
        return platforms.Content("douyin", "1234567890123456789", url, raw, "作者", "video", raw)
    monkeypatch.setattr(platforms, "get_content", fetch)
    url = "https://www.douyin.com/video/1234567890123456789"
    with db.connect(write=True) as c:
        receipt = library.save_link(c, dict(url=url, agent_id=None, note="记录#保留", auto_transcribe=False))
    result = asyncio.run(library.resolve_job(receipt, {}))
    cid = result["content_id"]
    assert db.one("SELECT description FROM contents")["description"] == "收录"
    with db.connect(write=True) as c:
        c.execute("INSERT INTO creators(id,platform,external_id,url,name,next_check) VALUES('c','douyin','c','u','a',1)")
        c.execute("UPDATE contents SET title=?,description=?,creator_id='c',card_only=1,subscription_verified=1",(raw,raw))
    assert library.full(cid)["description"] == library.list_contents()[0]["post_description"] == "收录"
    assert api.subscription_feed(limit=10)["items"][0]["title"] == "收录"
    assert library.overview_saved()[0]["title"] == "收录"
    assert db.one("SELECT description FROM contents")["description"] == raw
    asyncio.run(library.hydrate_card(cid))
    assert db.one("SELECT description FROM contents")["description"] == "收录"
    assert db.one("SELECT note FROM sources")["note"] == "记录#保留"


def test_account_projection(lab):
    url = "https://www.douyin.com/video/1234567890123456789"
    meta = public_meta.classify(url)
    public_meta._fill(meta, title="原简介#音乐", description="原简介#音乐")
    assert meta["description"] == meta["title"] == "原简介"
    with db.connect(write=True) as c:
        c.execute("""INSERT INTO contents(id,platform,external_id,url,title,author,kind,discovered,cloud_member,body)
            VALUES('a','cloud','123',?,'','','video',1,1,'文稿#保留')""",(url,))
        web_delivery.project_public(c,"a",dict(meta, description="原简介#音乐"))
    assert library.full("a")["description"] == library.list_contents("saved")[0]["post_description"] == "原简介"
    assert db.one("SELECT body FROM contents")["body"] == "文稿#保留"


def test_subscription_and_batch(database):
    from lgk import douyin_cli
    cards = platforms.douyin_profile_cards({"aweme_list": [
        dict(author=dict(sec_uid="owner"), aweme_id=str(n), desc=raw)
        for n, raw in enumerate(["城市#街拍", "#今日 #随手拍"], 1)
    ]}, "owner")
    assert [post.title for post in cards] == ["城市", ""]
    with db.connect(write=True) as conn:
        assert douyin_cli.store_posts(conn, {p.external_id:p for p in cards}, "favorites") == 2
    assert sorted(r["description"] for r in db.rows("SELECT description FROM contents")) == ["", "城市"]


def test_synced_body_is_not_rewritten():
    from lgk.capture_topics import fields
    raw = "标题 原简介#标签"
    for name in ("body", "post_body"):
        row = dict(kind="video", platform="douyin", cloud_member=1, title="标题", **{name:raw})
        result = fields(row)
        assert "caption_body" not in result
        assert result["title"] == row["title"]
        assert result[name] == row[name] == raw


def test_legacy_video_title_is_cleaned_independently_of_transcript():
    from lgk.capture_topics import fields
    row = dict(platform="douyin", kind="video", cloud_member=1,
               title="原标题#尾话题", body="原标题#尾话题 同前缀转写#保留")
    result = fields(row)
    assert result["title"] == "原标题"
    assert row["title"] == "原标题#尾话题"
    assert result["body"] == row["body"] and "caption_body" not in result
