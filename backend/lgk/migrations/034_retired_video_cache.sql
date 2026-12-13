-- Keep only the service's publication receipt. No path, title, URL or user data.
-- Rollback restores the card and discards this receipt atomically.
CREATE TABLE retired_video_cache (
    content_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    identity TEXT NOT NULL,
    size INTEGER NOT NULL,
    changed_ns INTEGER,
    manual INTEGER NOT NULL,
    last_use REAL NOT NULL
);
CREATE TRIGGER retire_video_cache AFTER DELETE ON contents
WHEN OLD.media='video.mp4'
BEGIN
    INSERT OR REPLACE INTO retired_video_cache
    SELECT OLD.id,id,json_extract(payload,'$.identity'),json_extract(payload,'$.bytes'),
           json_extract(payload,'$.changed_ns'),coalesce(json_extract(payload,'$.manual'),1),
           max(json_extract(payload,'$.downloaded'),coalesce(json_extract(payload,'$.watched'),0))
    FROM jobs
    WHERE kind='video' AND dedupe='video:'||OLD.id AND state='done'
      AND json_extract(payload,'$.id')=OLD.id
      AND json_extract(result,'$.content_id')=OLD.id
      AND json_array_length(payload,'$.identity')=3
      AND json_extract(payload,'$.bytes')>0 AND json_extract(payload,'$.downloaded')>0
    ORDER BY created DESC,rowid DESC LIMIT 1;
END;
