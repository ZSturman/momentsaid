# Operations

In a copy of the source code, put `uv run` before each command.

## Local models

| Use | Model | Where |
|---|---|---|
| Structured extraction | `google/gemma-4-12b-qat` (Q4_0 GGUF, about 7 GB) | LM Studio, `http://127.0.0.1:1234/v1` |
| Conflict judging (reconcile) | Same model, 4 parallel requests, 120 output tokens | Same endpoint; verdicts cached in `claim_pair_judgment` |
| Optional answer summary | First **loaded** chat model (never triggers a load) | Same endpoint |
| Semantic search | `minishlab/potion-base-8M@9597c00…` (static embeddings, about 30 MB) | `models/potion-base-8m` in the data folder |
| Transcription | `mlx-community/whisper-large-v3-turbo`, pinned (about 1.6 GB) | Hugging Face cache |

Load the extraction model with one context slot per worker. The context is shared across parallel slots, and each request needs about 2,300 prompt tokens plus up to 2,600 output tokens:

```sh
~/.lmstudio/bin/lms load google/gemma-4-12b-qat --parallel 8 -c 40960 --ttl 7200 -y
```

With the default 8,192-token context, parallel requests fail with "Context size has been exceeded". To use another model, pass `--model <lm-studio-id>`. That creates a new model revision and leaves existing claims untouched. Transcripts are sent only to the loopback endpoint. Requests use no proxy and refuse redirects.

## Throughput (Apple M5 Pro, 24 GB, measured)

| Work | Measured |
|---|---|
| Fact extraction, 8 parallel requests | 6 to 8 passages of about 3,200 characters a minute |
| Applying a new validator to cached responses (`revalidate`) | about 200 passages a second, no model calls |
| Keyword topics and rules, several thousand recordings | under 1 minute |
| Typical structured answer | 30–500 ms; recurring-interest scan about 2 s |

Reload the model every few hours in a long run. LM Studio's prompt cache grows until the Mac runs out of memory, and extraction then slows to a crawl.

## Long unattended runs

`ops/` and `scheduler.py` hold optional helpers that run the model passes in the background or while the Mac is idle. They were built for the developer's Mac, are off by default and are not needed for anything else: [IDLE_SCHEDULER.md](IDLE_SCHEDULER.md).

## Speaking style

`conversation-archive speaking-style` measures every recording that has a video and no current values. It is optional in **Process** (`conversation-archive process --speaking`) and off by default. It uses FFmpeg on the processor only: about 60 hours of video a minute with 6 workers on an M5 Pro. `--limit N` measures some, and an interrupted run continues where it stopped. A recording that cannot be decoded is marked failed and tried again next time.

## Routine maintenance

| When | Do |
|---|---|
| Before a bulk change | `conversation-archive export <path>` |
| New recordings | `conversation-archive scan`, then `conversation-archive process` (add `--speaking` if you use it) |
| After theme extraction or item corrections | `conversation-archive group-themes` |
| Now and then | `conversation-archive verify`: IDs, checksums, dates, playback positions, integrity |
| After changing code | `uv run python -m unittest discover -s tests` |
| Before sharing code or a package | Follow [RELEASE.md](RELEASE.md) |

`ops/privacy_scan.py` looks for the people, places and organizations named in your archive, and for any six words in a row from your transcripts. Common names and phrases also match, so read its output rather than counting it.

## Processing from the explorer

**Add & process → Process** starts `conversation-archive process --job ID` as a detached child of the server; its output goes to `process-latest.log` in the data folder, and its steps to the `job` table. A job whose process has died is marked failed the next time the page loads. Transcription needs MLX Whisper (installed with the app on Apple Silicon) and FFmpeg; the Whisper weights are read from the Hugging Face cache.

If transcription or the search index fails, for example because a model cannot be downloaded, that step is marked failed and the later stages still run. The log opens by itself and names the reason.

## Transcription

`conversation-archive transcribe` (or **Process**) writes `.json`, `.srt` and `.txt` next to each video that has no transcript. It never replaces one.

| Situation | What happens |
|---|---|
| First use | Downloads the model, pinned to an exact version. Later runs make no network request |
| Offline before the first download | Stops after about 25 seconds with an explanation; nothing is written |
| Stopped with Ctrl-C, killed, or the Mac restarts | Finished recordings are kept. The one in progress leaves nothing behind and is done again next time |
| Broken file or no sound track | Reported and skipped; tried again on the next run |
| Silent recording (loudest moment below −60 dBFS) | Gets an empty transcript without asking Whisper, which would invent words such as "Thank you." |
| Text in the last instant, after the end or over silence | Left out: nothing can have been said there. Whisper invents such text when a recording is a moment longer than its 30-second window |
| Noise without speech | Whisper may still invent words. Check transcripts of very noisy recordings |
| The same video again, from a new export or an upload | Recognized by its content and skipped. The recording indexed first always stays the original, with its results and corrections |

`--model large-v3` uses the larger model (about 3 GB, slower). `--language en` skips language detection.

## Revisions: model output and validation are separate

- **Model revision** `llm-facts-v1-google-gemma-4-12b-qat` holds the cached raw responses (`extraction_chunk.response`). Extraction writes here using validator v1, so cached output stays comparable.
- **Claim revision** `llm-facts-v1-google-gemma-4-12b-qat-valv1.1` is what answers read. `conversation-archive revalidate` re-derives it from the cache with the latest validator (`LATEST_VALIDATOR` in `extract.py`). It is incremental and makes no model calls. Once a newer revision exists, extraction no longer reactivates the model revision; new chunks become visible after the next `revalidate`, which the pipeline runs.
- To change validation rules, add them to `convert(..., validator=…)` behind a new version and bump `LATEST_VALIDATOR`, then run `conversation-archive revalidate`. Older claims stay stored, and corrections follow by `claim_key`.
- `conversation-archive rederive SOURCE TARGET` does the same between named revisions.

## Resuming and reprocessing

- `conversation-archive extract-llm` is idempotent. Completed recordings are skipped. Within an unfinished recording, completed chunks are skipped and failed ones retried. A truncated response is retried once automatically at `--retry-tokens` (default 8,192).
- `--order spread` (the default) processes the first recording of every month, then the second, and so on, so partial runs cover the whole timeline.
- `--hours N` stops submitting chunks after N hours.
- After extraction: run `conversation-archive revalidate`, then `conversation-archive reconcile`, then `conversation-archive coverage-report --output docs/private/COVERAGE.md`.
- A changed transcript file creates a new transcript version on `ingest`. Coverage for that recording drops until it is re-extracted, and old claims stay stored but inactive.

## Storage

Expect roughly 150 KB of database for each recording of a few minutes, model results included. Each extracted chunk adds a few KB (raw response plus claims, stored once per claim revision). Media is never copied.

## Backup and recovery

- Snapshot: `conversation-archive export <path>` (SQLite online backup, mode 600). Take one before every migration, regrouping or other bulk change, and keep a note of its SHA-256.
- Check a snapshot: open it and run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`.
- Restore: stop `conversation-archive serve`, and any `extract-llm` run, then copy the snapshot to `archive.sqlite`. A snapshot from before a migration is upgraded the next time any `conversation-archive` command opens it. Remove stale `archive.sqlite-wal` and `-shm` files only after the processes have stopped.
- Integrity: `conversation-archive verify` (also checks `PRAGMA quick_check` and foreign keys).

## Retention and deletion

`conversation-archive purge-derived semantic|relations` clears rebuildable indexes and keeps corrections and reviews. Exclusions hide material without deleting it. No command deletes or edits source recordings or transcripts.

## Data folder

| Situation | Folder used |
|---|---|
| `CONVERSATION_ARCHIVE_DATA` is set | That folder. Use it for a second or a demo archive |
| New archive | `~/Library/Application Support/Conversation Archive` |
| An archive made while the app was called Marco Polo Life Archive | `~/Library/Application Support/Marco Polo Life Archive`, used where it is. Nothing is moved or copied |

`--db FILE` opens one particular database.

## Upgrading from Marco Polo Life Archive

Install the new version. Your archive, `participants.json`, corrections, cached model results and saved views keep working. What changes:

- The command is `conversation-archive` instead of `marco`, and the Python package is `conversation_archive` instead of `marco_archive`. Update your own scripts.
- Launch agents you installed for the idle scheduler still name the old module and would fail. Remove them (`launchctl bootout`, then delete the two `local.marco-archive.*.plist` files), or change `marco_archive.cli` to `conversation_archive.cli` in the scheduler's file.
- To use the new folder name, stop the app and rename the data folder in Finder. The app finds it under either name.
