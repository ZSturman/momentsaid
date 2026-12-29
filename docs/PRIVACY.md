# Privacy

Conversation Archive works with some of the most personal data there is: hours of people talking to each other. This page says exactly what the app does with it, and what it cannot protect you from.

## What the app guarantees

| Guarantee | How |
|---|---|
| Recordings and transcripts never leave your Mac | There is no account, server, upload, analytics or crash report. Transcription, search and analysis all run locally |
| Your originals are not changed | Recordings are opened for reading only. The app adds files in two cases: a transcript next to a video that has none, and files you upload under `Added/` |
| Only your Mac can open the app's page | The server listens on 127.0.0.1 and rejects requests addressed to any other host or sent by another website |
| Questions and transcript text are not logged | The processing log names recordings, and file names can include a sender's name |
| Decoded audio is not left behind | It is held in memory and never written to a temporary file |

Everything the app creates is in one [data folder](OPERATIONS.md#data-folder), readable by your user account only. Delete that folder and it is gone. The transcripts written next to your videos are separate files.

## When the network is used

| When | Contacts | Sends |
|---|---|---|
| Installing | GitHub, PyPI and Homebrew, through uv and brew. uv may download Python from GitHub | Package names |
| First search index | Hugging Face | A request for the search model (about 30 MB) |
| First transcription | Hugging Face | A request for the Whisper model (about 1.6 GB) |

Like any download, these show your IP address to those services. Hugging Face telemetry is turned off. After that, importing, transcribing, searching, measuring and exporting work with the network blocked; this is tested before each release.

The optional facts and themes use a model in [LM Studio](https://lmstudio.ai) on the same Mac, through 127.0.0.1. LM Studio is a separate program with its own privacy terms.

## What the app cannot protect you from

- **The database is not encrypted.** Turn on FileVault. Backups and exports are plain copies.
- **Other programs under your account** can read the data folder and the page while the server runs. There is no password.
- **Copies you make** (exports, CSV files, screenshots, cloud-synced folders) are outside the app's control. A recordings folder inside iCloud Drive or Dropbox is uploaded by that service.
- **Hiding is not deleting.** `conversation-archive exclude` hides a person, recording or topic everywhere in the app, but the data stays in the database. No command erases one person.
- **Transcripts and model results contain mistakes.** Whisper can invent words in noisy recordings. A model can attribute a statement to the wrong person. Check the recording before relying on anything, above all about health, work or relationships.

## Other people

An archive holds other people's words. Laws about recording and keeping conversations differ from place to place, and being allowed to is not the same as having agreed. Ask the people in your recordings before you share answers, exports or transcripts.

## Reporting a problem

Never attach recordings, transcripts, databases or logs to a public issue. Reproduce the problem with the invented demo archive (`conversation-archive make-demo`) if you can.
