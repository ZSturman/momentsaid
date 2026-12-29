-- Cached local-model judgments of how two claims by one person relate (used by reconcile).
CREATE TABLE claim_pair_judgment (
    first_key TEXT NOT NULL,
    second_key TEXT NOT NULL,
    model TEXT NOT NULL,
    verdict TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(first_key, second_key, model)
);
