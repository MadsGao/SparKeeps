CREATE TABLE idea_tag_catalog (name TEXT PRIMARY KEY NOT NULL);
INSERT OR IGNORE INTO idea_tag_catalog(name)
SELECT tag.value FROM ideas, json_each(ideas.tags) AS tag WHERE tag.type = 'text';
