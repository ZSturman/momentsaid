-- Themes: fine-grained subjects and animals tagged by lexicon in every recording, plus model-extracted items
-- (story ideas, inventions, theories, explanations, deaths, emotional moments, dreams, memories, ...)
-- grouped across recordings. Items keep transcript quotes as evidence; titles and summaries are interpretation.
CREATE TABLE subject_mention (
    id INTEGER PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    version TEXT NOT NULL REFERENCES transcript(id),
    segment_id INTEGER NOT NULL REFERENCES segment(id),
    facet TEXT NOT NULL CHECK(facet IN ('animal','subject')),
    value TEXT NOT NULL,
    family TEXT NOT NULL,
    surface TEXT NOT NULL,
    start_ms INTEGER,
    end_ms INTEGER,
    revision TEXT NOT NULL,
    UNIQUE(revision,segment_id,facet,value)
);
CREATE INDEX subject_mention_value ON subject_mention(facet,value,recording_id);
CREATE INDEX subject_mention_recording ON subject_mention(recording_id,version);

CREATE TABLE theme_run (
    revision TEXT PRIMARY KEY,
    model TEXT,
    prompt_sha256 TEXT,
    config TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE theme_chunk (
    id TEXT PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    version TEXT NOT NULL REFERENCES transcript(id),
    revision TEXT NOT NULL REFERENCES theme_run(revision),
    first_ordinal INTEGER NOT NULL,
    last_ordinal INTEGER NOT NULL,
    input_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('complete','failed')),
    response TEXT,
    error TEXT,
    proposed INTEGER,
    kept INTEGER,
    rejected TEXT,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    elapsed_ms INTEGER,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX theme_chunk_recording ON theme_chunk(revision,recording_id,status);

CREATE TABLE theme_item (
    id TEXT PRIMARY KEY,
    item_key TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    version TEXT NOT NULL REFERENCES transcript(id),
    revision TEXT NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '[]',
    area TEXT,
    concept TEXT,
    owner TEXT,
    people TEXT NOT NULL DEFAULT '[]',
    animal TEXT,
    emotions TEXT NOT NULL DEFAULT '[]',
    intensity INTEGER,
    fiction INTEGER NOT NULL DEFAULT 0,
    speaker TEXT NOT NULL,
    quote TEXT NOT NULL,
    quote_match TEXT NOT NULL,
    segment_id INTEGER NOT NULL REFERENCES segment(id),
    segment_end_id INTEGER REFERENCES segment(id),
    start_ms INTEGER,
    end_ms INTEGER,
    event_time INTEGER REFERENCES temporal_extent(id),
    observed_at TEXT,
    confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1)
);
CREATE INDEX theme_item_type ON theme_item(revision,type,observed_at);
CREATE INDEX theme_item_recording ON theme_item(recording_id,version);
CREATE INDEX theme_item_key ON theme_item(item_key);
CREATE VIRTUAL TABLE theme_item_fts USING fts5(title, summary, details, concept, quote, content='theme_item',
    content_rowid='rowid', tokenize='porter unicode61');
CREATE TRIGGER theme_item_ai AFTER INSERT ON theme_item BEGIN
    INSERT INTO theme_item_fts(rowid,title,summary,details,concept,quote)
    VALUES (new.rowid,new.title,new.summary,new.details,new.concept,new.quote);
END;
CREATE TRIGGER theme_item_ad AFTER DELETE ON theme_item BEGIN
    INSERT INTO theme_item_fts(theme_item_fts,rowid,title,summary,details,concept,quote)
    VALUES ('delete',old.rowid,old.title,old.summary,old.details,old.concept,old.quote);
END;

-- Corrections are keyed to item_key, so they survive re-extraction and regrouping.
CREATE TABLE theme_correction (
    id INTEGER PRIMARY KEY,
    item_key TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('reject','restore','retitle','move','rename_group','retype')),
    payload TEXT,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX theme_correction_key ON theme_correction(item_key,id);

-- Groups are recomputed by `conversation-archive group-themes`. A group's key is the item_key of its earliest member.
CREATE TABLE theme_group (
    key TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    items INTEGER NOT NULL,
    recordings INTEGER NOT NULL,
    first_at TEXT,
    last_at TEXT,
    speakers TEXT NOT NULL,
    owners TEXT NOT NULL,
    areas TEXT NOT NULL,
    max_intensity INTEGER,
    revision TEXT NOT NULL
);
CREATE INDEX theme_group_type ON theme_group(type,items);
CREATE TABLE theme_group_member (
    group_key TEXT NOT NULL REFERENCES theme_group(key) ON DELETE CASCADE,
    item_key TEXT NOT NULL,
    PRIMARY KEY(group_key,item_key)
);
CREATE INDEX theme_group_member_item ON theme_group_member(item_key);
CREATE TABLE theme_dossier (
    group_key TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    model TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(group_key,input_sha256)
);

CREATE VIEW active_theme_item AS
    SELECT i.id,i.item_key,i.chunk_id,i.recording_id,i.version,i.revision,
        coalesce(json_extract(k.payload,'$.type'),i.type) AS type,
        coalesce(json_extract(k.payload,'$.title'),i.title) AS title,
        i.summary,i.details,i.area,i.concept,i.owner,i.people,i.animal,i.emotions,i.intensity,i.fiction,
        i.speaker,i.quote,i.quote_match,i.segment_id,i.segment_end_id,i.start_ms,i.end_ms,i.event_time,
        i.observed_at,i.confidence,r.thread,r.stamp_local,r.zone
    FROM theme_item i
    JOIN eligible_recording r ON r.id=i.recording_id AND r.active_version=i.version
    LEFT JOIN theme_correction k ON k.id=(SELECT max(id) FROM theme_correction
                                         WHERE item_key=i.item_key AND action IN ('reject','restore','retitle','retype'))
    WHERE coalesce(k.action,'') <> 'reject'
      AND i.revision=(SELECT value FROM settings WHERE key='themes_revision')
      AND NOT EXISTS (SELECT 1 FROM exclusion e WHERE e.kind='person' AND e.value=i.owner);

CREATE VIEW active_subject_mention AS
    SELECT m.* FROM subject_mention m
    JOIN eligible_recording r ON r.id=m.recording_id AND r.active_version=m.version
    WHERE m.revision=(SELECT value FROM settings WHERE key='lexicon_revision');

-- Background processing jobs started from the explorer (`conversation-archive process`).
CREATE TABLE job (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('running','complete','failed','cancelled')),
    pid INTEGER,
    options TEXT,
    steps TEXT NOT NULL DEFAULT '[]',
    log TEXT,
    started TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished TEXT
);
