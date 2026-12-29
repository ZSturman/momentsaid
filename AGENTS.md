# Conversation Archive

This Python application reads private recordings and transcripts to build a local, evidence-linked knowledge database. Preserve the originals. Keep all generated personal data, model responses, and evaluation notes outside source control: they live in the data folder (`db.data_folder()`): `~/Library/Application Support/Conversation Archive/`, or `…/Marco Polo Life Archive/` for an archive made under the app's former name. Never move that folder, and never reword the model prompts because of the rename (`tests/test_rename.py`).

- Added 2026-12-28: `src/speech_style/` (standalone speech measurement and transcription; must not import `conversation_archive`), `speaking.py`, `participants.py` (names come from the private `participants.json`; never write real names, places or life facts into code, tests or docs).
- Application and migrations: `src/conversation_archive/`. The pipeline order is `ingest`, `semantic`, `topics`, `extract`, `temporal`, `threads`, `knowledge`; queries go through `planner`, `answers`, `longitudinal`, `query`.
- Added 2026-11-21: `lexicon` (animals and fine-grained subjects), `themes` (model items: story ideas, theories, deaths…, grouped across recordings), `pipeline` (scan, Whisper transcription, uploads under `Added/`, `conversation-archive process`), `explore` (faceted search, chronicle), `catalog`, `people`, `narrative` (cited dossiers). UI: `web/explore.js`. The themes pass is run only by the idle scheduler (`scheduler.py`, launch agents `local.conversation-archive.scheduler` and `local.conversation-archive.agent`, helper source `ops/agent/`). Never load Gemma by its model key for long runs: use the scheduler's private instance and the lease protocol (`leases.py`); never unload another app's instance (the one exception: an unleased model the person ejects from the Start Now panel or menu).
- The app may only add files to the archive folder (uploads, transcripts next to untranscribed videos); never modify, move or delete source files.
- Local UI: `src/conversation_archive/web/` (served by `server.py` on 127.0.0.1)
- Synthetic tests: `tests/` (Whisper is replaced by a stand-in; results with the real model are in docs/EVALUATION.md)
- Docs: `README.md`, `docs/` (status, architecture, schema, operations, idle scheduler, speaking style, evaluation, privacy, third-party licences, roadmap, distribution audit). Reports about the real archive go in `docs/private/` (ignored by Git and the packages).
- Install: `uv sync`
- Start: `uv run conversation-archive serve`
- Tests: `uv run python -m unittest discover -s tests -v`
- Integrity check against the archive: `uv run conversation-archive verify`
- Detached extraction: `ops/extraction-pipeline.zsh`, run by the launchd job `local.conversation-archive.extraction` (see docs/IDLE_SCHEDULER.md). Check `extraction-pipeline.json` in the data folder before starting extraction yourself, and stop the job with `launchctl bootout` before editing the script: the shell reads it while running.

Rules:

- Keep source adapters read-only.
- Store transcript text as evidence, never model paraphrase. Compute dates in `temporal.py`, never from model output.
- New prompts or models get a new model revision. New validation rules go behind a validator version (`LATEST_VALIDATOR`) and are applied with `conversation-archive revalidate`. Never rewrite claims in place. Corrections attach to `claim_key`.
- Every structured answer must state its count definition and coverage.
- Validate changes with the smallest applicable test before expanding to the full dataset.
- Document command and schema changes.
- Before a commit or build, run `uv run python ops/privacy_scan.py src tests docs README.md` and read the matches. The hooks in `ops/hooks` refuse private files and all pushes (`git config core.hooksPath ops/hooks`); never bypass them. Release steps: `docs/RELEASE.md`.
- Examples, screenshots and demonstrations use only the invented archive made by `conversation-archive make-demo`.
- Marco Polo is a supported import source, not a partner: never imply a connection.
