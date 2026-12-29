# Known limits and next steps

## Known limits

- **Dates** come from file names and may be send times. The zone is the one in the file name, even for recordings made elsewhere.
- **Speakers**: everything in a recording is attributed to its sender. Other voices are not separated.
- **Transcripts** contain Whisper errors and repeated lines. Segments with invalid times are not used for playback.
- **Facts** are 90% precise and 78% complete on the holdout ([EVALUATION.md](EVALUATION.md)). "Missing evidence" means nothing matched, not that it did not happen.
- **Themes** have not been reviewed by hand. Retellings in different words can stay in separate groups.
- **Subjects** match keywords and favor finding too much over too little.
- **Activity counts** by rule need explicit wording such as "I'm driving to work".
- **Names**: spelling variants are merged only for participants, through `aliases`. Two other people who share a name are not told apart.
- **Speaking style**: see [SPEAKING_STYLE.md](SPEAKING_STYLE.md).

## Before a public release

The blockers and their order are in [DISTRIBUTION_AUDIT.md](DISTRIBUTION_AUDIT.md).

## Improvements, most valuable first

1. Finish the themes pass on the development archive, then review a sample by hand.
2. Reduce wrong attribution of statements about the person addressed: give the model the message being answered, or check those claims in a second pass.
3. Mark fiction, so that characters are not recorded as people.
4. Use a stronger local model for semantic search.
5. Link events to each other ("after I moved") to date undated memories.
6. Separate speakers in recordings with several voices.
