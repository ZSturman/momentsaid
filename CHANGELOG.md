# Release notes

## 0.2.0 (2026-12-29)

The first version prepared for other people. The app was called Marco Polo Life Archive while it was a private project.

**What it does**

- Imports a folder of dated video messages without changing it. Marco Polo exports are the supported source.
- Transcribes recordings that have no transcript, with Whisper on your Mac.
- Answers questions with the recording, the passage and the moment it was said.
- Shows a timeline, people, topics, animals and subjects, and combined filters with CSV export.
- Measures pauses and loudness and estimates pace (optional).
- Extracts facts and themes with a local model in LM Studio (optional).
- Works offline after two model downloads.

**Requirements:** macOS, Python 3.12 or later, FFmpeg. Transcription needs Apple Silicon.

**Changed since the private version**

- New name: the command is `momentsaid`, the package `momentsaid`. Existing archives keep working where they are: [upgrading](docs/OPERATIONS.md#upgrading-from-marco-polo-life-archive).
- MIT license.
- An invented demo archive to try the app with: `momentsaid make-demo ~/demo`.
- `MOMENTSAID_DATA` chooses another data folder.
- Installs with one command, without the source code.
- `momentsaid process FOLDER` imports, transcribes and indexes in one step. `serve --open` opens the browser.
- Suggested questions can be answered before any model has run, and errors say how to fix the problem.

**Fixed**

- Whisper could add many invented words after the end of a recording that was a moment longer than its 30-second window. Text in the last instant, past the end or over silence is now left out.
- A repeated video could hide the original together with its corrections.
- Silent recordings got invented words.
- A failed model download stopped every later step, and a killed job blocked processing until a restart.
- Words after a hole in the sound track were timed too early.
- Only Pacific time zones were recognized.
- The demo no longer uses an FFmpeg 9.1 setting that can hang.

**Known limits**

- Only `.mp4` files are imported, and only Marco Polo's file names give a date and a speaker.
- A video whose only transcript is a plain `.txt` file can be searched, but it has no times, so it is missing from topics, animals, subjects and activity counts, and an answer can wrongly say 0. `.json` and `.srt` transcripts, and those the app makes, are not affected.
- Everything in a recording is attributed to its sender. Voices are not told apart.
- Exports from one Marco Polo account were tested.
- Transcripts contain mistakes, and noisy recordings can contain invented words.
- Developed on one Apple Silicon Mac; installation, transcription and search also ran on GitHub's Macs with macOS 15 and 26. On an Intel Mac, transcription is not available, and installing the app there has not been tested. Linux and Windows are not supported.
- Not tested either: macOS 14 and older, recordings in other languages than English, and large archives on Macs with 8 GB of memory.
- Setup needs Terminal, Homebrew, uv and FFmpeg.
- Search by meaning always returns the closest passages, even when nothing really matches.
