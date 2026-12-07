CREATE TABLE idea_comments (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE INDEX idea_comments_by_idea ON idea_comments(idea_id, created DESC);
