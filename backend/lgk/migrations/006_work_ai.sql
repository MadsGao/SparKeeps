CREATE TABLE work_ai_documents (
    content_id TEXT NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    version TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('edited','translation','edited_zh')),
    body TEXT NOT NULL,
    model TEXT NOT NULL,
    PRIMARY KEY(content_id, version, kind)
);
CREATE TABLE work_ai_turns (
    id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    content_id TEXT NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE INDEX work_ai_turns_content ON work_ai_turns(content_id, created);
