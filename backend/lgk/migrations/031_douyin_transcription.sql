-- A grant follows only the exact work confirmed by the user, never a profile or redirect.
CREATE TABLE douyin_transcription_grants (
    content_id TEXT PRIMARY KEY REFERENCES contents(id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    agent_id TEXT,
    granted_at REAL NOT NULL
);
