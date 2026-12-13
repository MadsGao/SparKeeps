CREATE INDEX jobs_by_dedupe_time ON jobs(dedupe, created DESC);
CREATE INDEX jobs_by_content_time ON jobs(json_extract(payload, '$.id'), created DESC);
