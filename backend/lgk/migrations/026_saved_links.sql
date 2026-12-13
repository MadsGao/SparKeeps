ALTER TABLE jobs ADD COLUMN first_error TEXT;
ALTER TABLE jobs ADD COLUMN wait_account TEXT;
ALTER TABLE contents ADD COLUMN link_pending INTEGER NOT NULL DEFAULT 0;
CREATE TABLE submissions (
  receipt TEXT PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
  job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  original_url TEXT NOT NULL
);
CREATE INDEX submissions_job ON submissions(job_id);
CREATE TABLE removed_links(platform TEXT, external_id TEXT, removed REAL, PRIMARY KEY(platform, external_id));
CREATE TRIGGER stop_removed_links BEFORE DELETE ON contents BEGIN
  INSERT OR REPLACE INTO removed_links VALUES(old.platform,old.external_id,(julianday('now') - 2440587.5) * 86400.0);
  UPDATE jobs SET state='failed',error_code='REMOVED',error='作品已删除',step=NULL
    WHERE kind='submit' AND json_extract(payload,'$.id')=old.id AND state IN ('queued','running','waiting');
END;
