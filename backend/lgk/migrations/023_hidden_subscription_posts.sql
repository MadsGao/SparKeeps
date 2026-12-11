CREATE TABLE hidden_subscription_posts (
    content_id TEXT PRIMARY KEY REFERENCES contents(id) ON DELETE CASCADE,
    hidden_at REAL NOT NULL
);
