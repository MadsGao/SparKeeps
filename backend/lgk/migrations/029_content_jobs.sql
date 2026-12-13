-- Only these jobs use payload.id as a content ID. A monitor uses a creator
-- ID, and a legacy submit may have only a URL until recover_links runs.
CREATE VIEW content_jobs AS
SELECT id, json_extract(payload,'$.id') AS content_id FROM jobs
WHERE kind IN ('submit','monitor_detail','process','cover','video','brief','gallery',
               'article_video','image_text','analyze','selection','work_document','work_chat')
  AND json_extract(payload,'$.id') IS NOT NULL;

UPDATE jobs SET state='failed',error_code='REMOVED',error='作品已删除',step=NULL,wait_account=NULL
WHERE state IN ('queued','running','waiting')
  AND EXISTS (SELECT 1 FROM content_jobs a WHERE a.id=jobs.id
              AND NOT EXISTS (SELECT 1 FROM contents WHERE id=a.content_id));

CREATE TRIGGER stop_content_jobs BEFORE DELETE ON contents BEGIN
  UPDATE jobs SET state='failed',error_code='REMOVED',error='作品已删除',step=NULL,wait_account=NULL
  WHERE state IN ('queued','running','waiting')
    AND id IN (SELECT id FROM content_jobs WHERE content_id=OLD.id);
END;

CREATE VIEW active_monitor_cards AS
SELECT c.id FROM contents c JOIN creators cr ON cr.id=c.creator_id
WHERE cr.paused=0 AND c.subscription_verified=1;
