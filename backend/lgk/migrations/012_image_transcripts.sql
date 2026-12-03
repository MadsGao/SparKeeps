CREATE TABLE image_transcripts (
    content_id TEXT PRIMARY KEY REFERENCES contents(id) ON DELETE CASCADE,
    pages TEXT NOT NULL
);
