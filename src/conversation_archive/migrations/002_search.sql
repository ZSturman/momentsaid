CREATE TABLE embedding (
    passage_id INTEGER NOT NULL REFERENCES passage(id),
    revision TEXT NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY(passage_id, revision)
);
