-- One row per theme moment. A chunk read again under a changed prompt gets a new chunk id, so the same moment
-- (item_key) can be stored twice. Both rows are kept; readers and grouping see only the most recent reading.
DROP VIEW active_theme_item;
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
      AND i.rowid=(SELECT max(j.rowid) FROM theme_item j WHERE j.item_key=i.item_key AND j.revision=i.revision)
      AND NOT EXISTS (SELECT 1 FROM exclusion e WHERE e.kind='person' AND e.value=i.owner);

-- Optional speaking-style measurements (`conversation-archive speaking-style`). Columns up to `pauses` are measured from the audio
-- signal; columns from `words` on are estimates that depend on the Whisper transcript.
CREATE TABLE speaking_style (
    recording_id TEXT NOT NULL REFERENCES recording(id),
    version TEXT NOT NULL REFERENCES transcript(id),
    revision TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    rms_dbfs REAL,
    active_rms_dbfs REAL,
    noise_floor_dbfs REAL,
    quiet_ms INTEGER NOT NULL,
    inner_quiet_ms INTEGER NOT NULL,
    pause_count INTEGER NOT NULL,
    longest_pause_ms INTEGER NOT NULL,
    pauses TEXT NOT NULL,
    words INTEGER,
    fillers TEXT,
    wpm_overall REAL,
    wpm_speaking REAL,
    flags TEXT NOT NULL DEFAULT '[]',
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(recording_id,revision)
);
CREATE VIEW active_speaking_style AS
    SELECT s.*,r.sender,r.thread,r.stamp_local FROM speaking_style s
    JOIN eligible_recording r ON r.id=s.recording_id AND r.active_version=s.version
    WHERE s.revision=(SELECT value FROM settings WHERE key='speaking_revision');
