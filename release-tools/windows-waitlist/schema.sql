CREATE TABLE IF NOT EXISTS windows_waitlist (
    email TEXT PRIMARY KEY,
    willing_to_test INTEGER NOT NULL CHECK (willing_to_test IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
