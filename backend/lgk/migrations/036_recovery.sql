CREATE TABLE IF NOT EXISTS local_recovery(
    token TEXT PRIMARY KEY, created REAL NOT NULL, content TEXT NOT NULL, sources TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history_checkpoint(id INTEGER PRIMARY KEY, stamp TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS preserve_removed_work BEFORE DELETE ON contents
BEGIN
    INSERT INTO local_recovery(token,created,content,sources)
    VALUES(lower(hex(randomblob(16))),unixepoch(),
      json_object('id',old.id,'url',old.url,'title',old.title,'platform',old.platform,
      'external_id',old.external_id,'kind',old.kind,'author',old.author,'body',old.body,
      'description',old.description,'article',old.article,'cover',old.cover,
      'images',old.images,'favorite',old.favorite,'discovered',old.discovered),
      (SELECT json_group_array(json_object('kind',kind,'created',created)) FROM sources WHERE content_id=old.id));
END;
