-- sources.rowid can be reused after deleting the newest post. Keep a separate
-- monotonic cursor, including first imports for stable historical pagination.
CREATE TABLE subscription_arrivals (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id TEXT NOT NULL UNIQUE REFERENCES contents(id) ON DELETE CASCADE,
    notify INTEGER NOT NULL DEFAULT 0
);
INSERT INTO subscription_arrivals(content_id)
    SELECT content_id FROM sources WHERE kind='monitor' GROUP BY content_id ORDER BY min(rowid);
CREATE TRIGGER subscription_arrival AFTER INSERT ON sources WHEN NEW.kind='monitor'
BEGIN
    INSERT OR IGNORE INTO subscription_arrivals(content_id,notify)
    SELECT id, historical=0 AND NOT EXISTS (
        SELECT 1 FROM sources WHERE content_id=NEW.content_id AND kind='share'
    ) FROM contents WHERE id=NEW.content_id;
END;

ALTER TABLE monitor_runs ADD COLUMN error_code TEXT;
ALTER TABLE monitor_runs ADD COLUMN account_key TEXT;
CREATE INDEX monitor_latest ON monitor_runs(creator_id,checked DESC);
