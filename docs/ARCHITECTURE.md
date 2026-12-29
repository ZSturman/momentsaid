# Architecture

```
Archive folder (read-only)          Generated data (~/Library/Application Support/Conversation Archive)
  <conversation>_N_of_M/<stamp>_<sender>.{mp4,json,srt,txt}
        │
        ▼ ingest.py ── recordings, assets (paths, sizes, SHA-256), transcript versions, segments, passages
        ▼ verify_media ── ffprobe duration, MP4 SHA-256
        ▼ semantic.py ── passage embeddings (potion-base-8M, pinned revision)
        ▼ topics.py ── keyword topic mentions + present-tense activity rules (every recording)
        ▼ lexicon.py ── every animal named and ~75 fine-grained subjects (every recording)
        ▼ extract.py ── local model (LM Studio) → validated claims + model topic spans (resumable)
        ▼ temporal.py ── event intervals from spoken time words, relative to the recording date
        ▼ threads.py ── reply candidates + rare-word support grade
        ▼ extract.revalidate ── latest validator over cached responses → active claim revision
        ▼ knowledge.reconcile ── same-proposition candidates, local-model verdicts, conflicts, entities
        ▼ themes.py ── local model → story ideas, theories, explanations, deaths, emotional moments… (resumable)
        ▼ themes.group_items ── the same idea or event grouped across recordings
        ▼ speaking.py ── optional: pauses, loudness and pace per recording (uses the speech_style package)
  participants.py ── who is in the archive and who "I" is: private participants.json, or derived from the export
  pipeline.py ── scan, MLX Whisper transcription of new videos, uploads under Added/, `process` job
        │
  planner.py ── question → validated Plan (intent, people, topics, activity, time axes)
  answers.py / longitudinal.py ── parameterized SQL per intent → answer, counts, evidence, exclusions
  query.py ── hybrid transcript retrieval (FTS5 + embeddings, reciprocal-rank fusion) + explanation
  explore.py ── faceted exploration over every unit, and the chronicle (timeline) data
  catalog.py / people.py / narrative.py ── collections, animal and subject indexes, person profiles, cited dossiers
  server.py + web/ ── loopback HTTP server, browser explorer (app.js: search, analytics; explore.js: collections,
                     explore, timeline, people, add & process), range-request MP4 streaming, corrections, uploads
  cli.py ── the same functions from the terminal
```

## Principles

- **Sources are read-only.** Every source path is resolved inside the registered root before it is read or streamed.
- **Evidence first.** A claim stores the transcript text of its cited segments, never the model's paraphrase as a quote. A model fact whose quote cannot be found in the chunk is discarded and counted as rejected.
- **Interpretation is labeled.** Model descriptions, rule matches, keyword topics, and transcript text are shown and stored as different things.
- **No model-written dates or SQL.** The model reports a time relation and copies time words. `temporal.resolve` computes the interval. The planner maps questions to fixed intents with bound parameters.
- **Recording time ≠ event time ≠ knowledge time.** Each claim stores `observed_at` (the recording clock, i.e. knowledge time) and an event interval with its precision and basis. Past events with no time words get only an upper bound ("before the recording").
- **Revisions, not overwrites.** Model output (a model revision with cached raw responses) and validation (a claim revision per validator version) are versioned separately. New rules are applied to the cache with `conversation-archive revalidate`; corrections attach to a revision-independent `claim_key`.
- **Coverage is always reported.** Each answer states how many recordings in scope were covered by full text, semantic indexing, keyword topics, and model extraction.

## Extraction pipeline (`extract.py`)

1. Segments are grouped into chunks of about 3,200 characters. Consecutive identical lines (decoder loops) are shown once.
2. The prompt gives the speaker, the addressee, the recording date and weekday, and numbered lines. The JSON-schema response format constrains the model to 12 facts and 6 topic spans per chunk.
3. `convert` validates each fact:
   - It locates the quote: exact, then normalized, then a fuzzy word-window match (≥ 0.85). The stored quote is transcript text.
   - It resolves people. "I" is the speaker and "you" is the addressee. A spelling variant maps to a participant only when that participant is the speaker or addressee, so a boss called "Rylee" is not the friend Riley.
   - It rejects facts with no person subject.
   - It keeps time words only if they appear in the chunk and are time words.
   - It computes the event interval, the category, and the confidence factors.
4. The chunk row (with the raw response), claims, temporal extents, and topic spans are written in one transaction. A recording's `extraction` stage is marked complete only when every chunk has succeeded.

Default model: `google/gemma-4-12b-qat` via LM Studio at `127.0.0.1:1234`, temperature 0, reasoning off. The benchmark that chose it is in [EVALUATION.md](EVALUATION.md).

## Confidence

Scores are evidence-based and provisional. They are not calibrated probabilities ([EVALUATION.md](EVALUATION.md) shows they do not separate correct from incorrect claims well).

- **Statement**: 0.85 if explicit (0.6 if inferred). Deductions apply for:
  - a normalized or fuzzy quote match
  - repeated text inside the quote
  - an unresolved pronoun subject
  - a non-English transcript
  - a belief with no first-person marker ("I think", "I don't believe")
- **Date**: by basis. Explicit date 0.9, relative expression 0.8, recording day for a present-tense statement 0.75, approximate 0.55, bounded only 0.3, none 0.
- **Place**: 0.85 if the place is in the quote, 0.6 if it is elsewhere in the chunk, 0.25 otherwise.
- **Answer**: the best cited claim × an independence factor (1 recording 0.8, 2 recordings 0.9, 3+ recordings 1.0), × 0.75 when the answer is contradicted.

## Counting

Counts are distinct recordings unless stated otherwise. Activity answers also report estimated distinct trips: confirmed recordings by one sender within 3 hours are treated as one trip. Sessions are exchanges in one conversation with gaps under 12 hours. Topic frequencies divide by all recordings in scope for the same period, so years with more recordings are not over-weighted. Mentions (tagged segments) are reported separately from recordings.

## Longitudinal analysis (`longitudinal.py`)

Interest periods use the **rate method**: months where the topic's share of the speaker's recordings is at least twice their overall share, with at least 2 topic recordings. These months merge across single quiet months, and a period needs at least 3 sessions. The gap method (mentions no more than 28 days apart) is reported for comparison. A lapse-and-return needs a first period of 2+ months or 5+ sessions, then 4+ months in which the speaker recorded at least 10 times with almost no mentions, then another period. Life phases group dated employment and residence statements by month and start a new phase when the place or employer changes.

## Server

`conversation-archive serve` binds 127.0.0.1 only and checks the `Host` header. Corrections are POSTs to `/api/correct`, which require JSON, a custom `X-Archive-Request` header (forcing a CORS preflight the server never grants), and a same-origin `Origin` when present. Responses are `no-store`, and request logging is disabled because queries can be private. An unexpected error is answered with status 500; only its type and code location are printed. Media uses HTTP range requests on the original MP4.

## Questions and answers

`planner.py` maps a question to one of 22 structured intents (21 by pattern, plus statements-about-a-period when both a recording year and an event year are given), or falls back to discovery. They include:

- who said something, versus what someone said about a person (speaker and subject kept apart)
- yes/no verification (supported, contradicted, plans only, missing evidence)
- jobs, locations, and activity counts
- topic frequency and statements
- stance evolution, disagreements, and conflicts
- events (in a period, undated, retrospective)
- statements made in one period about another, and knowledge-time cut-offs
- interests, lapses and returns, timelines, and person profiles

Dates are read as recording time, event time, or "known by". "Before/after/since YEAR" sets open-ended windows.

## Conflicts

`reconcile` finds beliefs by the same person and topic that share at least two content words covering 60% of the shorter statement. For each candidate pair, the local model reads both quotes and returns one verdict: same position, different questions, qualification, change of opinion, or contradiction. Verdicts are cached in `claim_pair_judgment`, and only qualifications, changes, and contradictions become relations. Same-recording reversals are labeled *correction or ambiguity*, and pairs from different speakers *different perspectives*. Repeated mentions of one fact within a recording become `same_fact` links. Explicit-date conflicts and statement-versus-negation conflicts are rule-based.

## Themes (`themes.py`)

The themes pass reuses the facts pass's chunks, request format and quote locator. The model returns at most six items per chunk in a strict JSON schema. Validation keeps an item only if its quote is found in the chunk, its type is known and its title and summary are not empty; time words must appear in the transcript and refer to time. The stored quote is transcript text. Owners and people resolve "I" and "you" to the speaker and the addressee. Free-text animal names are mapped to the lexicon's species when shown ("musk ox" → muskox) without changing the stored model output.

Grouping runs per type, except for emotional moments, dreams, funny moments and advice, which stay separate. Two items join a group when their title-and-concept content words overlap by 60%, when explanation, recommendation, story or invention items name the same concept, or when their potion-base-8M title embeddings are similar (0.86, 0.9 for deaths and memories) and they share at least a quarter of their content words. Corrections can move one item into another group or rename a group.

Dossiers and portraits (`narrative.py`) give the local model up to 40 numbered pieces of evidence and keep only sentences that cite valid numbers. They are cached by an input hash and never feed answers or counts.

## Adding material (`pipeline.py`)

`scan` compares the archive folder with the database without writing: new and changed source sets, videos without a transcript, byte-identical copies (same size, then SHA-256), and recordings no longer present. `scan` and `ingest` share `canonical_groups`: among copies, a recording that is already indexed always stays the original. `process` runs the stages in order and records each step in the `job` table. The server starts it as a separate process so the explorer stays responsive, and refuses a second concurrent run.

Unreadable formats in the archive folder (`.mov`, `.m4a`, `.jpg`…) are counted by `ingest.unsupported` and shown by `scan` and the explorer.

## Participants (`participants.py`)

No names are built into the program. `connect()` and `ingest()` refresh the active participants: from `participants.json` next to the database when it exists, otherwise from the sender and conversation labels. The derived owner is the sender whose name is not a conversation, then the one with the most conversations, then recordings. People who share a first name keep their full labels. The set is one per process, because a process works with one archive.

The owner's name and optional `prompt_examples` are inserted into the extraction and themes prompts, so they are part of the prompt hash that identifies cached chunks. Keep them unchanged once an archive has been read.

## Speaking style (`speech_style`, `speaking.py`)

`speech_style` is a standalone package that imports nothing from `conversation_archive`; a test enforces this. It has text counts (`text.py`), audio measurement (`audio.py`), their combination with flags and stated limits (`style.py`), local transcription (`transcribe.py`) and the `speech-style` command (`cli.py`). FFmpeg output is streamed in 10 ms windows, so no temporary audio is written. NumPy speeds it up and is not required; both paths give the same result.

`speaking.py` is the archive's side. It passes stored transcript lines to the package, stores one row per recording and revision, and summarizes medians. `pipeline.py` uses the same `transcribe.py`, so there is one transcription implementation. It decodes audio in memory, fills holes in a sound track with silence so times match the video, leaves out text placed where nothing can have been said, and writes the JSON file first because it holds everything. Values and limits are in [SPEAKING_STYLE.md](SPEAKING_STYLE.md).

## Idle scheduler (`scheduler.py`, `leases.py`)

Optional and off by default: [IDLE_SCHEDULER.md](IDLE_SCHEDULER.md).

The scheduler is a state machine (watching → checking → countdown → starting → running → pausing, plus postponed, suppressed, cooldown, blocked, stopped, disabled, complete) driven by a one-second (running, countdown) or five-second loop. All machine inputs go through `Mac` (idle time, memory, power, display assertions, processes, LM Studio, AgentMonitor heartbeat) and all side effects through `Controller` (model load and unload, worker), so `tests/test_scheduler.py` drives every scenario with fakes and a fake clock. Sleep is detected as wall-clock time advancing faster than monotonic time. The worker is the ordinary `conversation-archive themes-llm` with `--served-as` and `--guard`; there is no second extraction pipeline.
