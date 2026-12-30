# Status

Updated 2026-12-29 for version 0.2.0. Release notes are in [CHANGELOG.md](../CHANGELOG.md).

| Area | State |
|---|---|
| Import, search, topics, animals, subjects, timeline, people, analytics | Working. Tested on one large real archive and on synthetic data |
| Transcription | Working. Tested with real Whisper from the command line and the page ([EVALUATION.md](EVALUATION.md)) |
| Speaking style | Working |
| Export (database snapshot, CSV) | Working |
| Fact extraction, themes and collections | Working, optional. Needs LM Studio. Themes have not been reviewed by hand |
| Idle scheduler and menu-bar helper | Optional, built for one Mac, off by default |
| Recordings that are not from Marco Polo | Limited: `.mp4` only, and no date or speaker unless the file name follows the export layout |
| Public release | Source is public on GitHub since 2026-12-29. Version 0.2.0 is an unpublished draft: [DISTRIBUTION_AUDIT.md](DISTRIBUTION_AUDIT.md) |

## Supported platforms

| Platform | State |
|---|---|
| macOS 15, 26 and 27 on Apple Silicon | Supported |
| macOS 14 and older | Not tested |
| macOS on Intel | Limited. Transcription is not available; recordings need existing transcripts. The tests that need no FFmpeg pass on macOS 15. Homebrew has no ready-made FFmpeg for Intel and compiles it, which was not finished after 38 minutes on GitHub's Mac |
| Linux, Windows | Not supported |

Memory while transcribing: 3 to 4.5 GB. Disk: about 1.2 GB for the program and its Python, 1.6 GB for Whisper and 30 MB for the search model. The optional facts and themes need about 7 GB of memory more.

## Tested

| Where | What |
|---|---|
| Development Mac: M5 Pro, 24 GB, macOS 27.3, Python 3.12 | Everything, with a large real archive and invented recordings; clean installs in an empty home folder; the page in Chrome |
| GitHub's Macs: Apple Silicon virtual machines (M1, 7 GB) with macOS 15 and 26 | Install, demo, transcription with real Whisper, speaking style, search and opening the page (workflow **Fresh Mac**). All 115 tests, on macOS 26 also with Python 3.13 and 3.14 (workflow **Checks**) |

Not tested:

- Installing the app and importing on an Intel Mac.
- A Mac that belongs to someone else, set up by a person who follows the README. GitHub's Macs come with Homebrew and developer tools.
- Real recordings on any Mac but the development one. The demo is clear speech by macOS voices.
- Exports from other Marco Polo accounts, and other languages than English.
- Large archives on Macs with 8 GB of memory.
- The page in Safari and Firefox.
- Facts and themes with LM Studio, and the idle scheduler, on any other Mac.
- Real transcription with Python 3.13 or 3.14. The install command uses 3.12.

FFmpeg 9.1 has a fault: its AAC encoder can hang on 16 kHz sound that starts with a second of pure silence. Momentsaid only reads recordings, which is not affected, and `make-demo` avoids the setting.
