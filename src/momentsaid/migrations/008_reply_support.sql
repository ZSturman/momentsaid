-- Reply candidates get a lexical support grade: rare words shared by the reply cue and the earlier recording.
ALTER TABLE reply_candidate ADD COLUMN support TEXT;
ALTER TABLE reply_candidate ADD COLUMN rare_terms TEXT;
