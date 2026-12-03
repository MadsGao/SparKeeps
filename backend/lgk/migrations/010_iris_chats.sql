CREATE TABLE iris_chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    updated REAL NOT NULL
);
INSERT INTO iris_chats
SELECT 'work-' || c.id, c.title, max(j.created)
FROM jobs j JOIN contents c ON c.id=json_extract(j.payload,'$.id')
WHERE j.kind='work_chat' GROUP BY c.id;
UPDATE jobs SET payload=json_set(payload,'$.chat_id','work-' || json_extract(payload,'$.id'))
WHERE kind='work_chat' AND 'work-' || json_extract(payload,'$.id') IN (SELECT id FROM iris_chats);

CREATE TABLE iris_turns_migrating (
    id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    content_id TEXT REFERENCES contents(id) ON DELETE SET NULL,
    body TEXT NOT NULL,
    created REAL NOT NULL,
    chat_id TEXT NOT NULL REFERENCES iris_chats(id) ON DELETE CASCADE
);
INSERT INTO iris_turns_migrating SELECT t.id,t.content_id,json_set(t.body,'$.title',c.title),t.created,'work-' || t.content_id
FROM work_ai_turns t JOIN contents c ON c.id=t.content_id;
-- Dropping the old parent sets its referencing idea links to NULL inside this transaction.
CREATE TEMP TABLE saved_idea_links AS SELECT id,work_turn_id FROM ideas WHERE work_turn_id IS NOT NULL;
DROP TABLE work_ai_turns;
ALTER TABLE iris_turns_migrating RENAME TO work_ai_turns;
UPDATE ideas SET work_turn_id=(SELECT work_turn_id FROM saved_idea_links s WHERE s.id=ideas.id)
WHERE id IN (SELECT id FROM saved_idea_links);
DROP TABLE saved_idea_links;
CREATE INDEX work_ai_turns_content ON work_ai_turns(content_id,created);
CREATE INDEX work_ai_turns_chat ON work_ai_turns(chat_id,created);
CREATE INDEX iris_chat_jobs ON jobs(json_extract(payload,'$.chat_id'),created) WHERE kind='work_chat';
