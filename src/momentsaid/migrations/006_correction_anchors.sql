DROP VIEW active_claim;
CREATE VIEW active_claim AS
    SELECT c.id,c.recording_id,c.version,c.segment_id,c.segment_end_id,c.revision,c.kind,c.category,
        coalesce(json_extract(k.payload,'$.subject'),c.subject) AS subject,
        coalesce(json_extract(k.payload,'$.modality'),c.modality) AS modality,
        coalesce(json_extract(k.payload,'$.description'),c.description) AS description,
        c.start_ms,c.end_ms,c.event_time,c.observed_at,c.created_at,c.confidence,
        k.payload AS correction_payload
    FROM claim c JOIN recording r ON r.id=c.recording_id AND r.active_version=c.version AND r.present=1
    LEFT JOIN correction k ON k.id=(
        SELECT max(edit.id) FROM correction edit JOIN claim original ON original.id=edit.target
        WHERE original.recording_id=c.recording_id AND original.version=c.version
          AND original.segment_id=c.segment_id AND original.kind=c.kind AND original.category=c.category
    )
    WHERE coalesce(k.action,'') <> 'reject'
      AND c.revision=(SELECT value FROM settings WHERE key='extraction_revision');
