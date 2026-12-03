ALTER TABLE ideas ADD COLUMN work_turn_id TEXT REFERENCES work_ai_turns(id) ON DELETE SET NULL;
ALTER TABLE ideas ADD COLUMN starred_at REAL;
