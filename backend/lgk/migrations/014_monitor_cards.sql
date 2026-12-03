ALTER TABLE contents ADD COLUMN card_only INTEGER NOT NULL DEFAULT 0;
UPDATE contents SET card_only=1 WHERE creator_id IS NOT NULL
 AND article IS NULL AND body='' AND description=''
 AND NOT EXISTS (SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share');
CREATE INDEX contents_creator ON contents(creator_id);
