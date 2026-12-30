# Momentsaid

**Find the moment it was said.** Search and explore a personal library of recorded video messages on your own Mac. Look for "bookbinder story" or ask "How many recordings show Jordan commuting to work?", and every result links to the recording, the transcript passage and the moment it was said. With an optional local model it also answers questions such as "Where did Jordan work in 2024?"

![An answer that counts recordings, with the date, speaker and transcript passage behind it](docs/images/search.png)

- **Private.** Everything is processed and stored on your Mac. There is no account, upload or analytics, and it works offline after two model downloads. See [Privacy](docs/PRIVACY.md).
- **Safe for your originals.** Recordings are only read, never changed, moved or deleted.
- **Transcribes** what has no transcript yet, with Whisper.

**Supported import source:** exports from the Marco Polo app. Other `.mp4` recordings work with limits: see [File names](#file-names). Momentsaid is an independent project. It is not affiliated with, endorsed by or sponsored by Marco Polo or its owner, Joya Communications.

## Install

You need a Mac with Apple Silicon and [Homebrew](https://brew.sh). In Terminal:

```sh
brew install uv ffmpeg
uv tool install --python 3.12 https://github.com/ZSturman/momentsaid/releases/download/v0.2.0/momentsaid-0.2.0-py3-none-any.whl
uv tool update-shell        # once; then open a new Terminal window
```

| It needs | |
|---|---|
| macOS on Apple Silicon | Tested with macOS 15, 26 and 27, not with macOS 14 or older. On an Intel Mac, transcription is not available and installing has not been tested. Linux and Windows are not supported |
| About 3 GB of disk space | 1.2 GB for the program and its Python, 1.6 GB for Whisper (downloaded the first time you transcribe) and 30 MB for the search model |
| 8 GB of memory, better 16 GB | Transcription uses 3 to 4.5 GB while it runs |

To update, run the install command of the new version with `--force`. To uninstall: `uv tool uninstall momentsaid`. Your archive and recordings stay where they are; see [Your data](#your-data).

## Try it with invented recordings

```sh
export MOMENTSAID_DATA=~/demo-data        # in this window, keep the demo apart from your own archive
momentsaid make-demo ~/demo
momentsaid process ~/demo --no-model --speaking
momentsaid serve --open
```

This makes 13 short video messages between three people who do not exist, transcribes them and opens the app. The first run downloads Whisper, which takes a few minutes; the demo itself is then done in under a minute. Try "bookbinder story" or "otter". The pictures on this page show this demo. To remove it, delete `~/demo` and `~/demo-data`.

## Import your recordings

**From Marco Polo:** open a chat, go to its chat archive, tap ⋮ and choose "Download all Polos in the chat" ([Marco Polo's instructions](https://support.marcopolo.me/article/324-saving-polos-multi-select-and-bulk-export)). Messages from people who restrict saving are not included. Put all downloaded conversation folders in one folder. This was tested with the exports of one account, so check the names and the Timeline after importing.

Open a new Terminal window, so that the demo setting is gone, and run:

```sh
momentsaid process "/path/to/your/export" --no-model      # import, transcribe and index
momentsaid participants                                   # check who is in the archive and who "I" is
momentsaid serve --open                                   # open the app: http://127.0.0.1:8767
```

Existing transcripts (`.json`, `.srt` or `.txt` next to a video) are always reused. Only videos without one are transcribed, and the new transcript is written next to the video. Transcription runs at roughly 10 to 30 times playback speed on an M5 Pro. You can stop it with Ctrl-C; finished recordings are kept.

When you add recordings, run `momentsaid process --no-model` again, or use **Add & process** in the app. Finished work is skipped. `momentsaid scan` shows what would happen without changing anything. Each archive reads one folder; `MOMENTSAID_DATA` chooses another archive.

### File names

The importer reads Marco Polo's export layout. Files can sit directly in the conversation folder or in a folder of their own:

```
Jordan_M_1_of_2/2026-08-05_14-12-23_PDT_Alex_R.mp4
                date       time     zone sender
```

- A file with any other name is still searchable, but has no date or speaker, so it is missing from the timeline and from answers about people.
- US, Canadian, European, Australian and New Zealand zone names, `JST`, `KST`, `SAST` and offsets such as `GMT+0530` are recognized. `CST` and `BST` are read as US Central and British Summer Time. `IST` keeps its clock time but gets no UTC time, because three countries use it.
- Photos and other formats (`.jpg`, `.mov`, `.m4a`) are not imported. `momentsaid scan` and **Add & process** list them.

### Who is in the archive

Names are worked out from the export: the owner is the person who sends to several conversations. If that is wrong, or people are called by other spellings, run `momentsaid participants --save` and edit `participants.json` in the data folder:

```json
{"owner": "Alex R",
 "people": [{"label": "Alex R", "name": "Alex", "aliases": ["lex"]},
            {"label": "Jordan M", "name": "Jordan", "aliases": ["jordy"]}]}
```

Set the owner before extracting facts or themes. The owner's name is part of the model prompt, so changing it later means reading every recording again.

## What you can do

| Tab | Use it for |
|---|---|
| **Search** | Questions and phrases. Each answer shows its status, how it was counted, its evidence and what was excluded |
| **Collections** | Story ideas, inventions, theories, explanations, memories and more, plus every animal and subject mentioned |
| **Explore** | Combined filters over themes, facts, transcript moments, mentions or recordings; CSV export |
| **Timeline** | One lane per conversation and sender, with topics, events and life phases on top |
| **People** | A profile for each person |
| **Analytics** | Topics by year and person, conversation frequency, activities, places |
| **Speaking style** | Optional: pauses, loudness and pace |
| **Add & process** | Add files, run processing, see progress |
| **Coverage** | How much of the archive each stage has read |

![Timeline with one lane for each conversation and sender](docs/images/timeline.png)

**Play** opens the original video at the cited moment, next to its transcript. You can correct or reject any statement there. Corrections are stored separately and never overwrite the original text.

Search, topics, animals and subjects need no language model. Facts (jobs, places, events, beliefs) and themes come from a local model and are interpretations: the quote beside them is always the transcript. Measured accuracy is in [docs/EVALUATION.md](docs/EVALUATION.md).

```sh
momentsaid query "Where did Jordan work in 2024?" --brief
momentsaid query '"on my way to work"' --exact
momentsaid exclude person Jordan          # hide someone everywhere; --restore brings them back
```

## Speaking style (optional)

```sh
momentsaid speaking-style                 # about an hour of video per second; no model
momentsaid speaking-summary --speaker Alex
```

Pauses and loudness are **measured** from the audio. Pace and filler words are **estimates** that depend on Whisper's transcript, and Whisper usually leaves out "um" and "uh". Read [docs/SPEAKING_STYLE.md](docs/SPEAKING_STYLE.md) before drawing conclusions.

![Speaking style page with typical pace and pauses for each person](docs/images/speaking.png)

The same measurements work on any recording, without an archive:

```sh
speech-style audio recording.m4a --transcript recording.txt
speech-style transcribe "/path/to/folder" --dry-run
```

## Facts and themes (optional, local model)

Install [LM Studio](https://lmstudio.ai), download the model `google/gemma-4-12b-qat` there and start its local server. Load the model with one slot per parallel request, then run the passes. Both can be stopped at any time and continue where they left off.

```sh
~/.lmstudio/bin/lms load google/gemma-4-12b-qat --parallel 8 -c 40960 --ttl 7200 -y
momentsaid extract-llm --hours 2
momentsaid themes-llm --hours 2
momentsaid group-themes
```

The model needs about 7 GB of memory and can slow down a 24 GB Mac. See [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Your data

Everything the app creates is in `~/Library/Application Support/Momentsaid/`, readable only by your user account. It is not encrypted, so turn on FileVault. An archive made while the app was called Marco Polo Life Archive keeps [its old folder](docs/OPERATIONS.md#data-folder).

```sh
momentsaid export ~/Backups/momentsaid.sqlite   # consistent snapshot
momentsaid verify                                  # check the archive against the recordings
```

An archive holds other people's words as well as your own. Ask them before you share answers, exports or backups.

## Limits

- Transcripts contain mistakes. Whisper can invent words in noisy recordings.
- Everything in a recording is attributed to the person who sent it. Voices are not told apart.
- Facts and themes are a model's interpretation. Check the recording before relying on them.
- Only `.mp4` files are imported, and only Marco Polo's file names give a date and a speaker.
- A video whose only transcript is a plain `.txt` file can be searched, but it has no times, so it is missing from topics, animals, subjects and activity counts, and an answer can wrongly say 0. `.json` and `.srt` transcripts, and those the app makes, are not affected.
- Searching by meaning always returns the closest passages, even when nothing really matches. To find only exact words, choose **Exact phrase** under Filters, or use `--exact`.
- Whisper splits and spells some words its own way ("book binder", "farmer's market"), which exact search will miss.
- Tested with English recordings and exports from one Marco Polo account. Large archives have not been tested on Macs with 8 GB of memory. See [what has and has not been tested](docs/STATUS.md#tested).

More in [known limits](docs/NEXT_STEPS.md).

## Documentation

- [Privacy](docs/PRIVACY.md): guarantees, network use, and what the app cannot protect you from
- [Status and supported platforms](docs/STATUS.md), [release notes](CHANGELOG.md)
- [Operations](docs/OPERATIONS.md): models, processing, backup, recovery, upgrading
- [Architecture](docs/ARCHITECTURE.md) and [data model](docs/SCHEMA.md)
- [Speaking style](docs/SPEAKING_STYLE.md) and [evaluation](docs/EVALUATION.md)
- [Release checklist](docs/RELEASE.md) and [distribution audit](docs/DISTRIBUTION_AUDIT.md)

### Work on the code

```sh
git clone https://github.com/ZSturman/momentsaid.git && cd momentsaid
uv sync                                              # then put `uv run` before each command
uv run python -m unittest discover -s tests          # synthetic data only
git config core.hooksPath ops/hooks                  # refuse private files in commits
```

## License

[MIT](LICENSE). Dependencies and models have [their own licences](docs/THIRD_PARTY.md).
