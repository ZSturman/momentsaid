# Evaluation

Measured in November 2026 on one real archive (several thousand recordings). Labels were made by the AI agent that built the system, reading transcripts in context. The archive's owner has not reviewed them, so treat the numbers as a careful second reading, not ground truth. Label files and examples are private and stay in the data folder.

## Fact extraction (Gemma 4 12B, `facts-v1`)

Holdout: 24 recordings from conversation sessions that contained no development material; 90 sampled claims.

| Measure | n | Result |
|---|---|---|
| Claim precision | 90 | 90.0% |
| Subject correct | 90 | 95.6% |
| Modality correct (stated, planned, hypothetical…) | 90 | 96.7% |
| Event date correct, where given | 70 | 97.1% |
| Recall of important facts | 27 | 77.8% |

A larger review of one conversation after full extraction:

| Sample | Correct |
|---|---|
| Random claims | 18/20 |
| About the person addressed | **11/15** (weakest) |
| About other people | 13/14, 1 unclear |
| Dates of past events | 15/15 |

Common errors: a statement relayed from someone else attributed to the speaker, quoted ideas recorded as beliefs, fictional characters recorded as people, and "you" read as the wrong person. Wrong claims about a person can be hurtful or damaging, which is why every claim shows its quote.

Automated checks over all claims: no quote differed from the transcript, and no playback offset fell outside its video. Confidence scores do not separate right from wrong claims well and are labelled provisional.

## Choice of model

Gemma 4 12B and Qwen3.5 9B took about the same time on 8 passages. Qwen attributed the content of a book to a real person and reversed a stated belief, so Gemma was chosen. All 8 synthetic trap statements (hypothetical job, job application, past commute, quoted book…) passed; they are in `evaluate.py`.

## Search

| Test | Hybrid | Full text | Semantic only |
|---|---|---|---|
| Known facts, source recording in top 10 | 10/14 | 8/14 | 6/14 |
| Paraphrased claims, source recording in top 10 | 37/40 | 38/40 | 20/40 |

The semantic model is the weak part. Median search time is about 40 ms.

## Transcription (2026-12-28)

Run with Whisper large-v3-turbo through the installed package, with network access blocked.

| Test | Result |
|---|---|
| One real recording (50 s, 156 words) against its existing transcript | Text file identical byte for byte; the same 20 segments. Segment starts within 0.2 s of the word times in the old file, ends within 0.1 s |
| The same with word timestamps | Every word time identical |
| Speaking style from the new transcript | All stored values identical |
| Known text, 4 synthetic voices, 472 words | 3 wrong words (0.6%); 2 and 3 wrong with added noise |
| Known text, 7.5 minutes of legal prose, 1,220 words | 20 differences (1.6%) |
| Speed on an M5 Pro | 50 s in 4 to 8 s; 7.5 minutes in 16 s, including loading the model |
| Peak memory | 3.2 GB for the short recording, 4.0 GB for 7.5 minutes |

The existing transcript came from the same model, so the first three rows show that the pipeline reproduces it, not that it is right. Synthetic voices are clearer than real ones; expect more errors on real recordings. A clip repeating the same 40 words 25 times made Whisper loop, a known weakness.

The invented demo archive (`conversation-archive make-demo`: 13 messages, 3 synthetic voices, 1,217 words) was transcribed on 2026-12-29 by a clean install that downloaded Whisper itself: about 10 seconds after the download. One word is wrong ("root" for "route"). Twenty more are spelled differently from the script, such as "book binder" for "bookbinder" and "11" for "eleven". A second run with the network blocked worked as well. An 11-second public recording of a real person (the President Kennedy clip in Whisper's own tests) was transcribed without a mistake. An earlier version of one message, 30.1 seconds long, got about 130 invented words after the end of the recording. That led to the rule that leaves out text where nothing can have been said ([OPERATIONS.md](OPERATIONS.md#transcription)); with it the clip is transcribed correctly.

## Rules, links and conflicts

| Item | Result |
|---|---|
| Keyword topics (`rules-v4`) | 38/40 correct |
| Commute recordings (rules) | 9/9 correct, explicit wording only |
| Reply links graded *strong* | 5/5 correct or plausible; *weak* links 6/20 |
| Conflicts judged by the model (`reconcile-v3`) | 10/16 worth reviewing; keyword methods found 1 or 2 in 40 |

Themes have not been reviewed by hand.

## Source checks (`conversation-archive verify`)

All transcript checksums and 60 sampled videos matched, and every declared time zone agreed with daylight-saving rules. More than a third of the Whisper transcripts contain at least one segment with an invalid interval; those are never used as playback positions.

## Repeat it

```sh
conversation-archive verify --mp4-sample 60
conversation-archive demo --output "$HOME/demo-report.json"
conversation-archive evaluate-labels LABELS.json
```
