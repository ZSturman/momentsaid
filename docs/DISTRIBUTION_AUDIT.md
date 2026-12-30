# Distribution audit

2026-12-29, version 0.2.0. **Result: ready to be published as source code for technical users. Not ready as an app for everyone.** The source is public since that day. The release is still a draft.

## Conditions

| Step | Why |
|---|---|
| Publish only the `public` branch | The private development history carries a personal email address and first names. `public` starts with one commit and has no older history ([RELEASE.md](RELEASE.md)) |
| Install on another Mac | Done on GitHub's Macs with macOS 15 and 26 ([results](STATUS.md#tested)). Nobody else has tried it yet |

## Name

Called Momentsaid since 2026-12-29. The earlier working title, Conversation Archive, was dropped because `hansonbros/conversation-archive` has the same title, package name, command and a similar purpose. No exact match for Momentsaid was found on GitHub, PyPI, npm, Homebrew, the App Store or in a web search for trademarks. Registered marks with a similar beginning exist for photo and video software (Moment, Momenti). That is not a trademark clearance.

## What still limits the audience

| Limit | Effect |
|---|---|
| Only `.mp4` files, and only Marco Polo's file names give a date and speaker | Few features work for recordings from other sources |
| Setup needs Terminal, Homebrew and a 1.2 GB install | Too much for most people. A signed Mac app would solve it |

## Ways to install

| Way | Decision |
|---|---|
| `uv tool install` with the wheel from the release | **Chosen.** One command, no Git or source code, its own Python, clean uninstall |
| Clone and `uv sync` | Kept for people who work on the code. Uses the exact versions in `uv.lock` |
| Homebrew formula | Free, but needs a second repository and a formula that lists every dependency. Worth it only if people ask |
| Install script piped into a shell | Rejected: asks for trust and saves one command |
| Signed Mac app | Needs a paid Apple developer account and bundling FFmpeg and PyTorch |

## Personal data

| Checked | Result |
|---|---|
| Every file version and commit on `public` | No recordings, transcripts, databases, credentials, email addresses or home-folder paths. No participant's name except the author's own in the licence and package data |
| Names and places | Every person, place and organization known to the development archive was compared with the code, ignoring upper and lower case. This second pass found first names in a word list and a few rules tuned to one person's life, which an earlier pass had missed. They were removed, and the commit check now looks for first names and nicknames in any case |
| Phrases | Six-word runs shared with real transcripts are everyday phrases and counting words |
| Docs | Exact counts, dates and time zone of the development archive were removed |
| Test data, examples and screenshots | Invented people, places and events; macOS voices; plain-color video |
| Wheel and source package | An explicit list of folders and documents, minus every media, transcript and database type |

Repeat the checks in [RELEASE.md](RELEASE.md) before every release. The `Private :: Do Not Upload` classifier makes PyPI refuse the package until it is removed on purpose.

## Security

| Area | Finding |
|---|---|
| Network | The server listens on 127.0.0.1 only and checks the `Host` header. Changes need a custom header and a matching `Origin`, which stops other websites from sending them |
| Outgoing connections | Model downloads from Hugging Face on first use, telemetry off. Requests to LM Studio go to 127.0.0.1 without a proxy or redirects |
| Page content | A content security policy allows only the app's own files. No HTML is built from archive text |
| Model files | Pinned to exact versions, in formats that cannot run code when loaded |
| Repository | Secret scanning with push protection, Dependabot alerts and private vulnerability reports are on. Workflows have read-only access, and those from other people's forks wait for approval |
| Dependencies | `pip-audit` reports no known vulnerabilities. Licences: [THIRD_PARTY.md](THIRD_PARTY.md) |

What the app cannot protect against is in [PRIVACY.md](PRIVACY.md).

`mlx-whisper` brings in PyTorch and most of the 1.1 GB environment. Moving transcription to an optional extra would make search-only installs much smaller.
