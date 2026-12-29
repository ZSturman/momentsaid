CREATE INDEX recording_active_transcript ON recording(active_version) WHERE active_version IS NOT NULL;
CREATE INDEX reply_candidate_earlier ON reply_candidate(earlier_id);
CREATE INDEX reply_review_pair ON reply_review(later_id,earlier_id,id);
CREATE INDEX correction_target ON correction(target,id);
