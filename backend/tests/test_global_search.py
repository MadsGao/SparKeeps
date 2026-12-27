from lgk import db, library, platforms


def test_search_literal_visibility_and_layers(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    db.initialize()
    with db.connect(write=True) as conn:
        cid, _ = library.insert_content(conn, platforms.Content(
            "x", "key", "https://example.org/key", "AI 的笔记", "作者", "text",
            body='How to fix 10% "quoted"'))
        conn.execute("UPDATE contents SET favorite=0, subscription_verified=0, cloud_member=0")
        conn.execute("DELETE FROM sources")
        conn.execute("INSERT INTO briefs(content_id,level,body,created) VALUES (?, 'short','AI 分析',0)", (cid,))
        library.reindex(conn, cid)
    for word in ("的", "AI", "How to fix", "分析"):
        assert not library.search(word)
    with db.connect(write=True) as conn:
        library.mark(conn, cid, favorite=True)
        library.save_idea(conn, cid, "AI 观点")
        library.save_idea(conn, None, "AI 独立")
    for word in ("的", "ai", "How to fix", "%", '"quoted"'):
        assert [r["id"] for r in library.search(word, "author")] == [cid]
    assert not library.search('" OR *')
    assert not library.search("不存在的词")
    assert {r["layer"] for r in library.search("AI", "user")} == {"user", "idea"}
    assert {r["layer"] for r in library.search("AI", "ai")} == {"ai"}
    assert {r["layer"] for r in library.search("AI")} == {"author", "ai", "user", "idea"}
