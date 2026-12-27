import asyncio

from lgk import db, douyin_cli as cli


def test_import_and_routine(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    calls = []

    async def call(*args):
        if args[:2] == ("auth", "status"):
            return {"open_id": "test-user"}
        calls.append(args)
        return {"VideoList": [{"VideoId": "7834567890123456789", "Title": "同一条作品"}], "HasMore": False}

    monkeypatch.setattr(cli, "call", call)

    async def check():
        sources = cli.import_intent("把我今天在抖音点赞和收藏的视频收进灵感库")
        assert set(sources) == {"likes", "favorites"}
        assert not cli.import_intent("可以把我今天的点赞都放进灵感库吗？")
        assert "新增入库 1 条" in await cli.import_today(sources)
        assert int(calls[0][-1]) > int(calls[1][-1]) * 990
        assert "新增入库 0 条" in await cli.import_today(sources)
        plan = await cli.configure(cli.Plan(time="22:00", sources=sources))
        await cli.daily("test", {"generation": plan["generation"]})
        assert cli.routine()["last"]
        assert db.one("SELECT count(*) AS n FROM contents")["n"] == 1
        assert db.one("SELECT count(*) AS n FROM jobs WHERE kind='submit'")["n"] == 1
        await cli.configure(cli.Plan(time="22:00", sources=[]))
        await cli.daily("test", {"generation": plan["generation"]})
        assert cli.routine()["sources"] == []

    asyncio.run(check())


def test_pagination_error_preserves_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()

    async def call(*args):
        if args[:2] == ("auth", "status"):
            return {"open_id": "test-user"}
        return {"VideoList": [], "HasMore": True, "Cursor": args[-1]}

    monkeypatch.setattr(cli, "call", call)
    async def check():
        import pytest
        plan = await cli.configure(cli.Plan(time="22:00", sources=["likes"]))
        with pytest.raises(cli.jobs.JobError):
            await cli.daily("test", {"generation": plan["generation"]})
        assert cli.routine()["since"] == plan["since"]
        assert cli.routine()["error"]
    asyncio.run(check())


def test_iris_cli_confirmation_and_discovery(monkeypatch):
    import pytest
    from lgk import iris_douyin

    calls = []

    async def help_text(path):
        return "Usage:\n  douyin-open-cli " + " ".join(path) + " [flags]\n  --text string\n  --yes\n  --debug-unsafe"

    async def call(*args):
        calls.append(args)
        return {"result":"ok", "access_token":"private"}

    monkeypatch.setattr(iris_douyin, "help_text", help_text)
    monkeypatch.setattr(cli, "call", call)

    async def check():
        command = await iris_douyin.prepare(["comment","create"], {"text":"确认后的内容"})
        with pytest.raises(cli.jobs.JobError):
            await iris_douyin.execute(command)
        with pytest.raises(cli.jobs.JobError):
            await iris_douyin.prepare(["comment","create"], {"debug-unsafe":True})
        assert not calls
        assert "private" not in await iris_douyin.execute(command, confirmed=True)
        assert calls == [("comment","create","--text=确认后的内容","--yes")]
        read = await iris_douyin.prepare(["user","follower-count"], {})
        await iris_douyin.execute(read)
        assert calls[-1] == ("user","follower-count")

    asyncio.run(check())


def test_favorites_1012_identity_and_cursor(monkeypatch):
    import pytest

    def detail(key):
        return {"ItemInfo": {"BaseInfo": {"Id": key, "ItemTitle": str(key)}, "VideoInfo": {}},
                "RelatedUserInfo": {}}

    def parse(**kwargs):
        return [(post.external_id, post.title) for post in cli.page_posts(cli.normalize(kwargs))]

    assert parse(ItemIds=[11, 22], Items=[detail(22)]) == [("11", "抖音作品 11"), ("22", "22")]
    assert parse(ItemIds=[11, 22], Items=[detail(22), detail(11)]) == [("11", "11"), ("22", "22")]
    assert parse(Items=[detail(11)]) == [("11", "11")]
    assert parse(ItemIds=[11]) == parse(ItemIds=[11], Items=[]) == [("11", "抖音作品 11")]
    for bad in (dict(ItemIds=[11], Items=[detail(22)]), dict(ItemIds=[True]), dict(ItemIds=[0]),
                dict(ItemIds=[11], Items=[{}]), dict(Items=[dict(detail(11), ItemId=22)])):
        with pytest.raises(cli.jobs.JobError):
            parse(**bad)

    pages = []
    async def call(*args):
        pages.append(int(args[-1]))
        if len(pages) == 1:
            return {"err_no": 0, "data": {"ItemIds": [11], "Items": [], "HasMore": True, "Cursor": 1500000}}
        return {"data": {"ItemIds": [22, 11], "Items": [detail(22)], "HasMore": False}}

    monkeypatch.setattr(cli, "call", call)
    posts = asyncio.run(cli.collect("favorites", 1, 2))
    assert pages == [2000000, 1500001]
    assert list(posts) == ["11", "22"]
    for invalid in ({"err_no": 1}, {"HasMore": True, "Cursor": 1999999}, {"HasMore": "unknown"}):
        async def broken(*args):
            return {"ItemIds": [11], "HasMore": False, **invalid}
        monkeypatch.setattr(cli, "call", broken)
        with pytest.raises(cli.jobs.JobError):
            asyncio.run(cli.collect("favorites", 1, 2))
