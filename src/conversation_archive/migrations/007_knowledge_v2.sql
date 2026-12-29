-- Structured knowledge v2: extraction runs, chunk cache, richer claims, topics, entities,
-- revision-independent corrections, and person/topic exclusions. Earlier pilot claims are kept
-- under an inactive run so nothing generated before this migration is deleted.
CREATE TABLE extraction_run (
    revision TEXT PRIMARY KEY,
    method TEXT NOT NULL CHECK(method IN ('rules','llm')),
    model TEXT,
    prompt_sha256 TEXT,
    config TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO extraction_run(revision,method,config,active)
    VALUES('pilot-rules-v1','rules','{"note":"Initial 80-recording regex pilot"}',0);

ALTER TABLE claim ADD COLUMN claim_key TEXT;
ALTER TABLE claim ADD COLUMN chunk_id TEXT;
ALTER TABLE claim ADD COLUMN predicate TEXT;
ALTER TABLE claim ADD COLUMN object TEXT;
ALTER TABLE claim ADD COLUMN object_type TEXT;
ALTER TABLE claim ADD COLUMN activity TEXT;
ALTER TABLE claim ADD COLUMN stance TEXT;
ALTER TABLE claim ADD COLUMN importance TEXT;
ALTER TABLE claim ADD COLUMN explicit INTEGER;
ALTER TABLE claim ADD COLUMN location TEXT;
ALTER TABLE claim ADD COLUMN speaker TEXT;
ALTER TABLE claim ADD COLUMN quote TEXT;
ALTER TABLE claim ADD COLUMN quote_match TEXT;
ALTER TABLE claim ADD COLUMN method TEXT;
ALTER TABLE claim ADD COLUMN model TEXT;
ALTER TABLE claim ADD COLUMN date_confidence REAL;
ALTER TABLE claim ADD COLUMN location_confidence REAL;
ALTER TABLE claim ADD COLUMN confidence_basis TEXT;
ALTER TABLE claim ADD COLUMN topics TEXT;
UPDATE claim SET method='rules',
    claim_key=recording_id || ':' || version || ':' || segment_id || ':' || kind || ':' || category,
    speaker=(SELECT sender FROM recording WHERE id=claim.recording_id),
    quote=(SELECT text FROM segment WHERE id=claim.segment_id);
CREATE INDEX claim_anchor ON claim(claim_key);
CREATE INDEX claim_kind_subject ON claim(kind,subject);
CREATE INDEX claim_revision_recording ON claim(revision,recording_id);
ALTER TABLE temporal_extent ADD COLUMN basis TEXT;

CREATE TABLE extraction_chunk (
    id TEXT PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    version TEXT NOT NULL REFERENCES transcript(id),
    revision TEXT NOT NULL REFERENCES extraction_run(revision),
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
CREATE INDEX extraction_chunk_recording ON extraction_chunk(revision,recording_id,status);

CREATE TABLE claim_correction (
    id INTEGER PRIMARY KEY,
    claim_key TEXT NOT NULL,
    claim_id TEXT NOT NULL REFERENCES claim(id),
    action TEXT NOT NULL CHECK(action IN ('reject','restore','revise','duplicate')),
    payload TEXT,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO claim_correction(id,claim_key,claim_id,action,payload,reason,created_at)
    SELECT k.id,c.claim_key,k.target,k.action,k.payload,k.reason,k.created_at
    FROM correction k JOIN claim c ON c.id=k.target;
CREATE INDEX claim_correction_anchor ON claim_correction(claim_key,id);

CREATE TABLE topic (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    family TEXT NOT NULL
);
CREATE TABLE topic_mention (
    id INTEGER PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    version TEXT NOT NULL REFERENCES transcript(id),
    topic TEXT NOT NULL,
    first_segment INTEGER NOT NULL REFERENCES segment(id),
    last_segment INTEGER NOT NULL REFERENCES segment(id),
    start_ms INTEGER,
    end_ms INTEGER,
    method TEXT NOT NULL,
    revision TEXT NOT NULL,
    evidence TEXT,
    confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
    UNIQUE(revision,version,first_segment,topic)
);
CREATE INDEX topic_mention_topic ON topic_mention(topic,recording_id);
CREATE INDEX topic_mention_recording ON topic_mention(recording_id,version);
CREATE TABLE topic_correction (
    id INTEGER PRIMARY KEY,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    topic TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('add','remove')),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX topic_correction_recording ON topic_correction(recording_id,topic,id);

CREATE TABLE transcript_correction (
    id INTEGER PRIMARY KEY,
    segment_id INTEGER NOT NULL REFERENCES segment(id),
    text TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX transcript_correction_segment ON transcript_correction(segment_id,id);
CREATE VIRTUAL TABLE transcript_correction_fts USING fts5(text, content='transcript_correction',
    content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER transcript_correction_ai AFTER INSERT ON transcript_correction BEGIN
    INSERT INTO transcript_correction_fts(rowid,text) VALUES (new.id,new.text);
END;

CREATE TABLE entity (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL,
    name TEXT NOT NULL,
    UNIQUE(type,name)
);
CREATE TABLE entity_alias (
    alias TEXT NOT NULL,
    entity_id INTEGER NOT NULL REFERENCES entity(id),
    source TEXT NOT NULL DEFAULT 'resolver',
    PRIMARY KEY(alias,entity_id)
);
CREATE TABLE claim_entity (
    claim_id TEXT NOT NULL REFERENCES claim(id),
    entity_id INTEGER NOT NULL REFERENCES entity(id),
    role TEXT NOT NULL,
    PRIMARY KEY(claim_id,entity_id,role)
);
CREATE INDEX claim_entity_entity ON claim_entity(entity_id,role);

ALTER TABLE claim_relation ADD COLUMN classification TEXT;
ALTER TABLE claim_relation ADD COLUMN detail TEXT;
ALTER TABLE claim_relation ADD COLUMN revision TEXT;

CREATE VIRTUAL TABLE claim_fts USING fts5(description, subject, object, quote, content='claim',
    content_rowid='rowid', tokenize='porter unicode61');
CREATE TRIGGER claim_ai AFTER INSERT ON claim BEGIN
    INSERT INTO claim_fts(rowid,description,subject,object,quote)
    VALUES (new.rowid,new.description,new.subject,new.object,new.quote);
END;
CREATE TRIGGER claim_ad AFTER DELETE ON claim BEGIN
    INSERT INTO claim_fts(claim_fts,rowid,description,subject,object,quote)
    VALUES ('delete',old.rowid,old.description,old.subject,old.object,old.quote);
END;
INSERT INTO claim_fts(claim_fts) VALUES('rebuild');

DROP VIEW active_claim;
DROP VIEW eligible_recording;
ALTER TABLE exclusion RENAME TO exclusion_v1;
CREATE TABLE exclusion (
    kind TEXT NOT NULL CHECK(kind IN ('recording','speaker','person','topic')),
    value TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(kind,value)
);
INSERT INTO exclusion SELECT * FROM exclusion_v1;
DROP TABLE exclusion_v1;

CREATE VIEW eligible_recording AS
    SELECT * FROM recording AS r WHERE r.present=1 AND NOT EXISTS (
        SELECT 1 FROM exclusion x WHERE (x.kind='recording' AND x.value=r.id)
        OR (x.kind='speaker' AND x.value=r.sender)
        OR (x.kind='person' AND x.value=substr(r.sender,1,instr(r.sender || ' ',' ')-1))
    );

CREATE VIEW active_claim AS
    SELECT c.id,c.claim_key,c.recording_id,c.version,c.segment_id,c.segment_end_id,c.revision,c.chunk_id,
        coalesce(json_extract(k.payload,'$.kind'),c.kind) AS kind,
        c.category,
        coalesce(json_extract(k.payload,'$.subject'),c.subject) AS subject,
        coalesce(json_extract(k.payload,'$.predicate'),c.predicate) AS predicate,
        coalesce(json_extract(k.payload,'$.object'),c.object) AS object,
        c.object_type,
        coalesce(json_extract(k.payload,'$.activity'),c.activity) AS activity,
        coalesce(json_extract(k.payload,'$.modality'),c.modality) AS modality,
        coalesce(json_extract(k.payload,'$.stance'),c.stance) AS stance,
        coalesce(json_extract(k.payload,'$.description'),c.description) AS description,
        coalesce(json_extract(k.payload,'$.location'),c.location) AS location,
        coalesce(json_extract(k.payload,'$.speaker'),c.speaker) AS speaker,
        c.importance,c.explicit,c.quote,c.quote_match,c.method,c.model,
        c.start_ms,c.end_ms,c.event_time,c.observed_at,c.created_at,
        c.confidence,c.date_confidence,c.location_confidence,c.confidence_basis,c.topics,
        k.payload AS correction_payload,k.id AS correction_id,k.action AS correction_action
    FROM claim c
    JOIN eligible_recording r ON r.id=c.recording_id AND r.active_version=c.version
    JOIN extraction_run x ON x.revision=c.revision AND x.active=1
    LEFT JOIN claim_correction k ON k.id=(SELECT max(id) FROM claim_correction WHERE claim_key=c.claim_key)
    WHERE coalesce(k.action,'') NOT IN ('reject','duplicate')
      AND NOT EXISTS (SELECT 1 FROM exclusion e WHERE
          (e.kind='person' AND e.value IN (coalesce(json_extract(k.payload,'$.subject'),c.subject),
                                            coalesce(json_extract(k.payload,'$.object'),c.object)))
          OR (e.kind='topic' AND (e.value=c.category
              OR EXISTS (SELECT 1 FROM json_each(coalesce(c.topics,'[]')) j WHERE j.value=e.value))));

CREATE VIEW active_topic_mention AS
    SELECT m.* FROM topic_mention m
    JOIN eligible_recording r ON r.id=m.recording_id AND r.active_version=m.version
    JOIN extraction_run x ON x.revision=m.revision AND x.active=1
    WHERE NOT EXISTS (SELECT 1 FROM exclusion e WHERE e.kind='topic' AND e.value=m.topic)
      AND coalesce((SELECT action FROM topic_correction t WHERE t.recording_id=m.recording_id
                    AND t.topic=m.topic ORDER BY id DESC LIMIT 1),'add')='add';
