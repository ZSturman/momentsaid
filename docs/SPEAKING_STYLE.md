# Speaking style

An optional feature that describes how something was said. It uses FFmpeg only, reads existing transcripts, and never transcribes or changes a recording.

| Value | Basis | How it is obtained |
|---|---|---|
| Pauses, longest pause, time in pauses | Measured | Stretches of at least 0.5 s in which every 10 ms window is below −40 dBFS. Silence at the very start and end is not counted as a pause |
| Loudness while sounding | Measured | RMS level of the windows above the threshold, in dBFS |
| Background level | Measured | The level that the quietest twentieth of the recording stays below |
| Pace while speaking | Estimate | Transcript words ÷ time outside quiet stretches |
| Pace overall | Estimate | Transcript words ÷ length of the recording |
| Filler words | Estimate, a lower limit | "um", "uh", "erm" and "hmm" as written in the transcript. English only |
| Pitch (`speech-style audio --pitch`) | Estimate | Mean voiced pitch from librosa. Needs `uv sync --extra pitch`; not part of the archive |

## Limits

- **Whisper usually leaves out fillers, stutters and restarts.** A filler count says what was written down, not what was said. Do not compare filler counts between people or years.
- **Whisper can skip, repeat or invent words**, mostly in noise and silence. Lines repeated by the decoder are counted once and the recording is flagged. Pace is only as good as the transcript.
- **Background noise hides pauses.** In the archive used for development, recordings with a background below −55 dBFS had about 18 pauses a minute, those between −50 and −45 dBFS about 6, and those above −45 dBFS almost none. Recordings with a background within 10 dB of the threshold are flagged and left out of pause summaries.
- **Loudness describes the recording, not the voice.** Phones adjust their gain, and distance to the microphone matters.
- **Differences between years mostly reflect phones and places.**
- Other voices in a recording count as the speaker's.
- **A few recordings have holes in their sound track** (about 1 in 400 loses half a second or more). Measurements join the pieces, so pause positions after a hole are early by its length. New transcripts do not have this problem.
- None of these numbers measure mood, health, honesty or ability.

## Flags

| Flag | Meaning | Left out of |
|---|---|---|
| `short` | Under 30 seconds or 50 words | pace, pauses |
| `silent` | Nothing rises above the threshold | pace, pauses |
| `noisy_background` | Background near or above the threshold | pauses |
| `transcript_repetition` | The transcript repeats lines | pace |
| `implausible_pace` | Faster than anyone speaks | pace |
| `no_words` | Empty transcript | pace |
| `not_english` | Fillers are not counted | – |

Summaries are medians over recordings. Groups of fewer than 5 recordings show no value.

## Using it elsewhere

`src/speech_style/` is a separate package that imports nothing from the archive. It works on any audio or video file and has its own command, `speech-style`:

| Command | Does |
|---|---|
| `transcript FILE`, `corpus FOLDER` | Word, sentence and filler counts for one transcript or a folder |
| `audio FILE [--transcript FILE] [--pitch]` | Length, loudness, pauses, optional pace and pitch |
| `style FILE --transcript FILE` | The values and flags above |
| `transcribe FOLDER [--dry-run]` | Local Whisper transcripts, written next to the recordings or to `--output` |

Existing transcripts are always reused, and no recording is moved or converted.
