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
| Public release | Source on GitHub, private for now: [DISTRIBUTION_AUDIT.md](DISTRIBUTION_AUDIT.md) |

## Supported platforms

| Platform | State |
|---|---|
| macOS on Apple Silicon | Supported. Developed and tested on one Mac (M5 Pro) with macOS 27.3 and Python 3.12 |
| macOS on Intel | Not tested. Transcription is not available; recordings need existing transcripts |
| Linux, Windows | Not supported |

Memory while transcribing: 3 to 4.5 GB. Disk: about 1.2 GB for the program and its Python, 1.6 GB for Whisper and 30 MB for the search model. The optional facts and themes need about 7 GB of memory more.
