CREATE TABLE deleted_subscription_posts (
    platform TEXT NOT NULL,
    external_id TEXT NOT NULL,
    deleted_at REAL NOT NULL,
    PRIMARY KEY (platform, external_id)
);
