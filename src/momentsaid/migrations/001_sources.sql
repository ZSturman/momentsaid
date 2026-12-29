CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE recording (
    id TEXT PRIMARY KEY,
    thread TEXT NOT NULL,
    sender TEXT NOT NULL,
    stamp_local TEXT,
    zone TEXT,
    stamp_utc TEXT,
    stamp_basis TEXT NOT NULL DEFAULT 'filename: creation or send time unverified',
    duration_ms INTEGER,
    present INTEGER NOT NULL DEFAULT 1,
    active_version TEXT REFERENCES transcript(id),
    flags TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX recording_scope ON recording(thread, sender, stamp_local);
CREATE TABLE asset (
    recording_id TEXT NOT NULL REFERENCES recording(id),
    kind TEXT NOT NULL,
    path TEXT UNIQUE NOT NULL,
    bytes INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    sha256 TEXT,
    PRIMARY KEY(recording_id, kind)
);
CREATE TABLE transcript (
    id TEXT PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    format TEXT NOT NULL,
    model TEXT,
    language TEXT,
    digest TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE segment (
    id INTEGER PRIMARY KEY,
    version TEXT NOT NULL REFERENCES transcript(id),
    ordinal INTEGER NOT NULL,
    source_id TEXT,
    start_ms INTEGER,
    end_ms INTEGER,
    text TEXT NOT NULL,
    words TEXT,
    UNIQUE(version, ordinal)
);
CREATE TABLE passage (
    id INTEGER PRIMARY KEY,
    version TEXT NOT NULL REFERENCES transcript(id),
    first_ordinal INTEGER,
    last_ordinal INTEGER,
    start_ms INTEGER,
    end_ms INTEGER,
    text TEXT NOT NULL
);
CREATE INDEX passage_version ON passage(version);
CREATE VIRTUAL TABLE passage_fts USING fts5(text, content='passage', content_rowid='id',
    tokenize='porter unicode61');
CREATE TRIGGER passage_ai AFTER INSERT ON passage BEGIN
    INSERT INTO passage_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER passage_ad AFTER DELETE ON passage BEGIN
    INSERT INTO passage_fts(passage_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TABLE stage (
    recording_id TEXT NOT NULL REFERENCES recording(id),
    name TEXT NOT NULL,
    revision TEXT NOT NULL,
    input_key TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(recording_id, name, revision)
);
CREATE TABLE recording_alias (
    path TEXT PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id)
);
