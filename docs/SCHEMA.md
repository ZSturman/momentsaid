# Data model

SQLite with WAL, schema version 11 (`PRAGMA user_version`). Migrations in `src/conversation_archive/migrations/` run in order in one transaction each. Version 7 extended the original tables without dropping data.

## Sources and transcripts

| Table | Purpose |
|---|---|
| `settings` | `source_root`, active revisions (`semantic_revision`, `rules_revision`, `extraction_revision`), model path |
| `recording` | One row per canonical recording. `id` = first 24 hex characters of SHA-256 of the archive-relative basename. Holds the thread, sender label, filename clock `stamp_local`, declared `zone`, derived `stamp_utc`, `stamp_basis` ("filename: creation or send time unverified"), `duration_ms` from ffprobe, `active_version`, and transcript `flags` |
| `asset` | MP4/JSON/SRT/TXT for a recording: path, bytes, mtime, SHA-256. Alternate formats are assets, not recordings |
| `recording_alias` | Byte-identical MP4 duplicates pointing to the canonical recording (none in this archive) |
| `transcript` | A version scoped to a recording and its input checksums: format, Whisper model, language, full text |
| `segment` | Ordered transcript segments with source IDs, millisecond offsets, text, and word timings |
| `passage` / `passage_fts` | About 1,100-character retrieval windows with a two-segment overlap. Untimed windows cover top-level text that the segments omit |
| `embedding` | Normalized float32 vectors per passage and model revision |
| `stage` | Processing status per recording, stage (`fts`, `media`, `semantic`, `rules`, `extraction`, `relations`), revision, and input version |

## Knowledge

| Table | Purpose |
|---|---|
| `extraction_run` | A named revision with method (`rules` or `llm`), model, prompt SHA-256, config, and `active` flag. Only active runs are read |
| `extraction_chunk` | One model call: recording, version, line range, input hash, status, **raw response**, rejected-fact counts, tokens, latency. This is the resume and cache unit |
| `claim` | One extracted fact. See the field list below |
| `temporal_extent` | Event time: `relation` (now, recent, past, ongoing, future, unspecified), `earliest`, `latest` (exclusive), `precision`, verbatim `expression`, `basis` |
| `claim_fts` | Full-text index over claim description, subject, object, and quote |
| `topic` / `topic_mention` | Taxonomy (56 topics; 46 have keyword patterns) and mentions per segment span, by method (`lexicon`, `llm`, `user`) |
| `entity`, `entity_alias`, `claim_entity` | People, places, and organizations named in active claims (proper names only), linked to claims by role (subject, object, location). Rebuilt by `conversation-archive reconcile`. Spelling variants are not merged automatically |
| `claim_relation` | Derived relations between claims (`stance_change`, `status_conflict`, `date_conflict`) with a `classification` and detail. Rebuilt by `conversation-archive reconcile` |
| `claim_pair_judgment` | Cached local-model verdicts on pairs of beliefs by one person on the same proposition (same position, different questions, qualification, change of opinion, contradiction), keyed by the two claim keys and the model |
| `reply_candidate` / `reply_review` | Inferred reply links with a cue segment, score, and `support` grade with shared rare words; user reviews kept as dated rows |

`claim` fields:

| Field | Meaning |
|---|---|
| `kind`, `category` | Kind (activity, event, location, employment, education, relationship, belief, interest, project, goal, decision, emotion, health, identity, disagreement); category is a topic or activity class |
| `subject`, `predicate`, `object`, `object_type` | The fact as a triple |
| `activity` | Activity class, for activities |
| `modality` | actual, negated, habitual, habitual_past, planned, possible, hypothetical, desired, question, reported, quoted |
| `stance` | For beliefs: endorses, rejects, uncertain, qualifies |
| `importance`, `explicit` | Significance label and whether the fact was stated directly |
| `description` | The interpretation, as a sentence |
| `location` | Place, if stated |
| `speaker` | Sender label |
| `quote`, `quote_match` | Transcript text of the cited segments, and how it was matched (exact, normalized, fuzzy) |
| `segment_id`, `segment_end_id`, `start_ms`, `end_ms` | Cited segments and playback offsets (null when the timing is invalid) |
| `event_time`, `observed_at` | Event interval (in `temporal_extent`) and the recording clock (knowledge time) |
| `confidence`, `date_confidence`, `location_confidence`, `confidence_basis` | Scores and their factors (JSON) |
| `method`, `model`, `revision`, `chunk_id` | Provenance |
| `claim_key` | Revision-independent anchor for corrections: a hash of the transcript version, cited segment, kind, and normalized subject, predicate, and object |

## Corrections and privacy

| Table | Purpose |
|---|---|
| `claim_correction` | Append-only: `reject`, `restore`, `revise` (cumulative JSON payload), `duplicate` (`duplicate_of`), keyed by `claim_key`, with a reason and timestamp |
| `topic_correction` | Per-recording topic add or remove. Adds also create a `user` topic mention |
| `transcript_correction` / `transcript_correction_fts` | Corrected text for a segment. It is searchable and shown beside the original, which is kept |
| `exclusion` | `recording`, `speaker` (full sender label), `person` (first name), `topic` (topic id) |
| `correction` | Legacy pilot table (empty). Its rows were copied into `claim_correction` |

## Themes, subjects and jobs (migration 010)

- `subject_mention`: lexicon matches per segment. `facet` is `animal` (value = species, family = group such as "birds") or `subject` (value such as `math.probability`, family = area). Revision `lexicon-v1` (`settings.lexicon_revision`).
- `theme_run`, `theme_chunk`: the themes model revision and its cached raw response per chunk (resumable, like `extraction_chunk`).
- `theme_item`: one model-extracted item: `type` (story_idea, invention, theory, explanation, animal, death, emotional, dream, memory, recommendation, advice, funny), interpretation fields (`title`, `summary`, `details`, `area`, `concept`, `animal`, `emotions`, `intensity`, `fiction`, `owner`, `people`), the transcript `quote` and its segments and offsets, and `event_time` computed by `temporal.resolve`. `item_key` is revision-independent (transcript version, first segment, type). Full-text index `theme_item_fts`.
- `theme_correction`: reject, restore, retitle, retype, move (into another item's group) and rename_group, keyed to `item_key`.
- `theme_group`, `theme_group_member`: groups recomputed by `conversation-archive group-themes` (revision `group-v1`). A group's key is the `item_key` of its earliest member.
- `theme_dossier`: cached local-model dossiers and portraits, keyed by group or person and the hash of their evidence.
- `job`: processing runs started from the explorer, with step status and the log tail.

## Speaking style (migration 011)

- `speaking_style`: one row per recording and revision. Measured: `duration_ms`, `rms_dbfs`, `active_rms_dbfs`, `noise_floor_dbfs`, `quiet_ms`, `inner_quiet_ms`, `pause_count`, `longest_pause_ms`, `pauses` (JSON intervals). Estimated from the transcript: `words`, `fillers` (JSON), `wpm_overall`, `wpm_speaking`. `flags` lists reasons for caution. The `speaking` stage records the transcript version it used, so a changed transcript is measured again.

## Views

- `active_speaking_style`: rows of the active speaking revision that match the active transcript of an eligible recording.

- `eligible_recording`: present recordings not excluded by recording, speaker, or person.
- `active_claim`: claims of active runs on the active transcript version of eligible recordings, with the latest correction applied. It hides rejected and duplicate claims, and claims about excluded people or topics.
- `active_topic_mention`: mentions from active runs on eligible recordings, without excluded topics, and without topics the user removed for that recording.
- `active_theme_item`: items of the active themes revision on eligible recordings, with retitle/retype corrections applied, without rejected items or items owned by an excluded person. When a passage was read more than once under one revision (for example after a prompt change), only the latest reading of each `item_key` is used; all readings stay in `theme_item`.
- `active_subject_mention`: lexicon mentions of the active lexicon revision on eligible recordings.

## Revisions in this database

- `pilot-rules-v1`: Codex's 80-recording regex pilot (318 claims). Kept, inactive.
- `rules-v4`: keyword topics and activity rules over every recording. Active. Earlier rule revisions v2 and v3 were this session's own intermediate output and were replaced.
- `llm-facts-v1-google-gemma-4-12b-qat`: the model revision. Its cached raw responses are the source for re-derivation, and its claims (validator v1) stay stored but inactive once a newer claim revision exists.
- `llm-facts-v1-google-gemma-4-12b-qat-valv1.1`: active claims, re-derived from the cache with validator v1.1 (`conversation-archive revalidate`).
- `reconcile-v1`, `reconcile-v2`, `reconcile-v3`: conflict relations. Only the latest is used in answers; earlier ones are kept for comparison.

- `lexicon-v1`: animals and fine-grained subjects over every recording. Active.
- `themes-v1-google-gemma-4-12b-qat`: the themes model revision. Active; coverage grows as the themes pass runs.
- `speaking-v1-40dB-0.5s`: speaking style with a −40 dBFS threshold and pauses of at least 0.5 s. Active.
- `group-v1`: theme grouping (word overlap, matching concepts, and potion-base-8M similarity of titles within one type).

A new prompt or model creates a new model revision; a new validator creates a new claim revision from the cache. Corrections carry over by `claim_key`.
