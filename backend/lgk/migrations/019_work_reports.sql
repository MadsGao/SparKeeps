CREATE TABLE work_observations (
    platform TEXT NOT NULL, identity TEXT NOT NULL, work_id TEXT NOT NULL,
    captured REAL NOT NULL, day TEXT NOT NULL, published REAL, title TEXT NOT NULL,
    kind TEXT NOT NULL, stats TEXT NOT NULL,
    PRIMARY KEY (platform, identity, work_id, captured)
);
INSERT INTO work_observations SELECT platform,identity,work_id,captured,day,published,title,kind,stats FROM work_samples;
DROP TABLE work_samples;
ALTER TABLE work_observations RENAME TO work_samples;
CREATE INDEX work_samples_published ON work_samples(platform,identity,day);
CREATE INDEX work_samples_captured ON work_samples(platform,identity,captured);
CREATE TABLE work_reports (
    platform TEXT NOT NULL, identity TEXT NOT NULL, work_id TEXT NOT NULL,
    captured REAL NOT NULL, series TEXT NOT NULL,
    PRIMARY KEY(platform,identity,work_id)
);
