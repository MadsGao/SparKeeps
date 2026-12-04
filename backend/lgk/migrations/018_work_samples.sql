CREATE TABLE work_samples (
    platform TEXT NOT NULL,
    identity TEXT NOT NULL,
    work_id TEXT NOT NULL,
    hour INTEGER NOT NULL,
    captured REAL NOT NULL,
    day TEXT NOT NULL,
    published REAL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    stats TEXT NOT NULL,
    PRIMARY KEY (platform, identity, work_id, hour)
);
CREATE INDEX work_samples_published ON work_samples(platform, identity, day);
