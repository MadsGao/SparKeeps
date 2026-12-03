CREATE TABLE iris_passages (
    id INTEGER PRIMARY KEY,
    ref TEXT NOT NULL UNIQUE,
    owner TEXT NOT NULL,
    content_id TEXT,
    idea_id TEXT,
    source TEXT NOT NULL,
    record TEXT NOT NULL,
    position INTEGER NOT NULL,
    start REAL,
    text TEXT NOT NULL
);
CREATE INDEX iris_passage_owner ON iris_passages(owner);
CREATE INDEX iris_passage_location ON iris_passages(content_id,source,record,position);
CREATE VIRTUAL TABLE iris_fts USING fts5(text, content='iris_passages', content_rowid='id', tokenize='trigram');
CREATE TRIGGER iris_ft_insert AFTER INSERT ON iris_passages BEGIN
    INSERT INTO iris_fts(rowid,text) VALUES (NEW.id,NEW.text);
END;
CREATE TRIGGER iris_ft_delete AFTER DELETE ON iris_passages BEGIN
    INSERT INTO iris_fts(iris_fts,rowid,text) VALUES ('delete',OLD.id,OLD.text);
END;
CREATE TABLE iris_dirty(owner TEXT PRIMARY KEY);
INSERT INTO iris_dirty SELECT 'w:'||id FROM contents;
INSERT INTO iris_dirty SELECT 'n:'||id FROM ideas;
CREATE TRIGGER iris_contents_insert AFTER INSERT ON contents BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_contents_update AFTER UPDATE OF title,body,description,author,kind ON contents BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_contents_delete AFTER DELETE ON contents BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||OLD.id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_transcripts_insert AFTER INSERT ON transcripts BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_transcripts_update AFTER UPDATE ON transcripts BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_transcripts_delete AFTER DELETE ON transcripts BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||OLD.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_briefs_insert AFTER INSERT ON briefs BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_briefs_update AFTER UPDATE ON briefs BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_briefs_delete AFTER DELETE ON briefs BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||OLD.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_polished_insert AFTER INSERT ON polished BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_polished_update AFTER UPDATE ON polished BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_polished_delete AFTER DELETE ON polished BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||OLD.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_analyses_insert AFTER INSERT ON analyses BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_analyses_update AFTER UPDATE ON analyses BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_analyses_delete AFTER DELETE ON analyses BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||OLD.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_work_ai_documents_insert AFTER INSERT ON work_ai_documents BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_work_ai_documents_update AFTER UPDATE ON work_ai_documents BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||NEW.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_work_ai_documents_delete AFTER DELETE ON work_ai_documents BEGIN
    INSERT INTO iris_dirty VALUES ('w:'||OLD.content_id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_ideas_insert AFTER INSERT ON ideas BEGIN
    INSERT INTO iris_dirty VALUES ('n:'||NEW.id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_ideas_update AFTER UPDATE OF text,quote,kind,analysis_id,work_turn_id,content_id,deleted ON ideas BEGIN
    INSERT INTO iris_dirty VALUES ('n:'||NEW.id) ON CONFLICT DO NOTHING;
END;
CREATE TRIGGER iris_ideas_delete AFTER DELETE ON ideas BEGIN
    INSERT INTO iris_dirty VALUES ('n:'||OLD.id) ON CONFLICT DO NOTHING;
END;
