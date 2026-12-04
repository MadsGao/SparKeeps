CREATE TABLE iris_routines (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    prompt TEXT NOT NULL,
    clock TEXT NOT NULL,
    weekdays TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    updated REAL NOT NULL,
    last_day TEXT,
    last_job TEXT REFERENCES jobs(id),
    legacy_plan TEXT
);
INSERT INTO iris_routines
SELECT 'douyin-import', '收录抖音视频',
       '把我今天在抖音' || (SELECT group_concat(CASE value WHEN 'likes' THEN '点赞' ELSE '收藏' END,'和') FROM json_each(s.value,'$.sources')) || '的视频收进灵感库',
       json_extract(value,'$.time'), '[1,2,3,4,5,6,7]', 1, unixepoch(),
       json_extract(value,'$.last'), NULL, value
FROM settings s WHERE key='douyin-routine' AND json_array_length(value,'$.sources')>0;
DELETE FROM settings WHERE key='douyin-routine';
