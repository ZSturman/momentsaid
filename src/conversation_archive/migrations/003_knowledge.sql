CREATE TABLE temporal_extent (
    id INTEGER PRIMARY KEY,
    relation TEXT NOT NULL,
    earliest TEXT,
    latest TEXT,
    precision TEXT NOT NULL,
    expression TEXT
);
CREATE TABLE claim (
    id TEXT PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    version TEXT NOT NULL REFERENCES transcript(id),
    segment_id INTEGER NOT NULL REFERENCES segment(id),
    segment_end_id INTEGER REFERENCES segment(id),
    revision TEXT NOT NULL,
    kind TEXT NOT NULL,
    category TEXT NOT NULL,
    subject TEXT NOT NULL,
    modality TEXT NOT NULL,
    description TEXT NOT NULL,
    start_ms INTEGER,
    end_ms INTEGER,
    event_time INTEGER REFERENCES temporal_extent(id),
    observed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1)
);
CREATE INDEX claim_version ON claim(version,kind,category);
CREATE INDEX claim_recording ON claim(recording_id,category,start_ms,end_ms);
CREATE TABLE correction (
    id INTEGER PRIMARY KEY,
    target TEXT NOT NULL REFERENCES claim(id),
    action TEXT NOT NULL CHECK(action IN ('reject','restore','revise')),
    payload TEXT,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE claim_relation (
    source_id TEXT NOT NULL REFERENCES claim(id),
    target_id TEXT NOT NULL REFERENCES claim(id),
    relation TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY(source_id,target_id,relation)
);
CREATE TABLE reply_candidate (
    later_id TEXT NOT NULL REFERENCES recording(id),
    earlier_id TEXT NOT NULL REFERENCES recording(id),
    later_version TEXT NOT NULL REFERENCES transcript(id),
    earlier_version TEXT NOT NULL REFERENCES transcript(id),
    anchor INTEGER NOT NULL REFERENCES segment(id),
    method TEXT NOT NULL,
    score REAL NOT NULL CHECK(score BETWEEN 0 AND 1),
    PRIMARY KEY(later_id,earlier_id,method)
);
CREATE TABLE reply_review (
    id INTEGER PRIMARY KEY,
    later_id TEXT NOT NULL REFERENCES recording(id),
    earlier_id TEXT NOT NULL REFERENCES recording(id),
    status TEXT NOT NULL CHECK(status IN ('confirmed','rejected','inferred')),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE exclusion (
    kind TEXT NOT NULL CHECK(kind IN ('recording','speaker')),
    value TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(kind,value)
);
CREATE VIEW active_claim AS
    SELECT c.id,c.recording_id,c.version,c.segment_id,c.segment_end_id,c.revision,c.kind,c.category,
        coalesce(json_extract(k.payload,'$.subject'),c.subject) AS subject,
        coalesce(json_extract(k.payload,'$.modality'),c.modality) AS modality,
        coalesce(json_extract(k.payload,'$.description'),c.description) AS description,
        c.start_ms,c.end_ms,c.event_time,c.observed_at,c.created_at,c.confidence
    FROM claim c JOIN recording r ON r.id=c.recording_id AND r.active_version=c.version AND r.present=1
    LEFT JOIN correction k ON k.id=(SELECT max(id) FROM correction WHERE target=c.id)
    WHERE coalesce(k.action,'') <> 'reject'
      AND c.revision=(SELECT value FROM settings WHERE key='extraction_revision');
