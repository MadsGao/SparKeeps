ALTER TABLE contents ADD COLUMN capture_mode TEXT NOT NULL DEFAULT 'direct'
    CHECK (capture_mode='direct' OR (capture_mode='browser' AND platform='douyin'));
