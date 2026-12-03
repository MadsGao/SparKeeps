CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    dedupe TEXT,
    payload TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','waiting','done','failed')),
    step TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    due REAL NOT NULL,
    error_code TEXT,
    error TEXT,
    result TEXT,
    created REAL NOT NULL
);
CREATE UNIQUE INDEX active_job ON jobs(dedupe)
    WHERE dedupe IS NOT NULL AND state IN ('queued','running','waiting');
CREATE INDEX due_jobs ON jobs(state, due);

CREATE TABLE creators (
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    external_id TEXT NOT NULL,
    url TEXT NOT NULL,
    name TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    interval_hours INTEGER NOT NULL DEFAULT 24,
    next_check REAL NOT NULL,
    last_success REAL,
    UNIQUE(platform, external_id)
);
CREATE TABLE monitor_runs (
    id TEXT PRIMARY KEY,
    creator_id TEXT NOT NULL REFERENCES creators(id) ON DELETE CASCADE,
    checked REAL NOT NULL,
    new_count INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE contents (
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    external_id TEXT NOT NULL,
    creator_id TEXT REFERENCES creators(id) ON DELETE SET NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('video','image','text')),
    body TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    cover TEXT,
    images TEXT NOT NULL DEFAULT '[]',
    published TEXT,
    discovered REAL NOT NULL,
    historical INTEGER NOT NULL DEFAULT 0,
    favorite INTEGER NOT NULL DEFAULT 0,
    ignored INTEGER NOT NULL DEFAULT 0,
    media TEXT,
    media_expires REAL,
    UNIQUE(platform, external_id)
);
CREATE TABLE sources (
    id TEXT PRIMARY KEY,
    content_id TEXT NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('monitor','share')),
    agent_id TEXT,
    note TEXT,
    created REAL NOT NULL
);
CREATE INDEX sources_content ON sources(content_id);
CREATE TABLE briefs (
    content_id TEXT PRIMARY KEY REFERENCES contents(id) ON DELETE CASCADE,
    level TEXT NOT NULL,
    body TEXT NOT NULL,
    model TEXT,
    created REAL NOT NULL
);
CREATE TABLE transcripts (
    content_id TEXT NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('full','preview')),
    engine TEXT NOT NULL,
    model TEXT,
    segments TEXT NOT NULL,
    created REAL NOT NULL,
    PRIMARY KEY(content_id, kind)
);
CREATE TABLE polished (
    content_id TEXT PRIMARY KEY REFERENCES contents(id) ON DELETE CASCADE,
    segments TEXT NOT NULL,
    needs_review INTEGER NOT NULL,
    model TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE analyses (
    id TEXT PRIMARY KEY,
    content_id TEXT NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    author TEXT NOT NULL,
    agent_id TEXT,
    model TEXT,
    body TEXT NOT NULL,
    kind TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE UNIQUE INDEX system_analysis ON analyses(content_id, kind) WHERE kind = 'full' AND agent_id IS NULL;
CREATE TABLE ideas (
    id TEXT PRIMARY KEY,
    content_id TEXT REFERENCES contents(id) ON DELETE SET NULL,
    text TEXT NOT NULL,
    quote TEXT,
    anchor TEXT,
    analysis_id TEXT REFERENCES analyses(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'idea' CHECK(kind IN ('idea','highlight')),
    starred INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE INDEX ideas_content ON ideas(content_id);
CREATE TABLE obsidian_sync (
    content_id TEXT NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    directory TEXT NOT NULL,
    path TEXT NOT NULL,
    synced REAL NOT NULL,
    PRIMARY KEY(content_id, directory)
);
CREATE VIRTUAL TABLE search_index USING fts5(content_id UNINDEXED, layer UNINDEXED, body, tokenize='trigram');

CREATE TABLE accounts (
    platform TEXT NOT NULL,
    role TEXT NOT NULL,
    identity TEXT,
    name TEXT,
    state TEXT NOT NULL,
    last_success REAL,
    error TEXT,
    PRIMARY KEY(platform, role)
);
CREATE TABLE account_snapshots (
    platform TEXT NOT NULL,
    identity TEXT NOT NULL,
    captured REAL NOT NULL,
    posts INTEGER,
    metric TEXT,
    value INTEGER,
    period_start TEXT,
    period_end TEXT,
    coverage TEXT,
    PRIMARY KEY(platform, identity, captured)
);

CREATE TABLE agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    scopes TEXT NOT NULL,
    created REAL NOT NULL,
    revoked REAL
);
CREATE TABLE agent_calls (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    tool TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE approvals (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    content_id TEXT REFERENCES contents(id),
    analysis_id TEXT REFERENCES analyses(id),
    state TEXT NOT NULL CHECK(state IN ('pending','approved','rejected')),
    created REAL NOT NULL,
    decided REAL
);
