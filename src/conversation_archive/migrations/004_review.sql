CREATE TABLE review_set (
    name TEXT NOT NULL,
    recording_id TEXT NOT NULL REFERENCES recording(id),
    cohort TEXT NOT NULL,
    PRIMARY KEY(name,recording_id)
);
CREATE INDEX stage_coverage ON stage(name,revision,status,input_key);
CREATE VIEW eligible_recording AS
    SELECT * FROM recording AS r WHERE r.present=1 AND NOT EXISTS (
        SELECT 1 FROM exclusion x WHERE (x.kind='recording' AND x.value=r.id)
        OR (x.kind='speaker' AND x.value=r.sender)
    );
