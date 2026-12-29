"""Word, sentence and filler counts. Heuristics over text: no downloads, no inferred emotion or health labels."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import re

WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
RECORDING_NAME = re.compile(
    r"(?P<speaker>.+)_(?P<date>\d{4}-\d{2}-\d{2})_(?P<time>\d{2}-\d{2}-\d{2})(?:_transcript)?$")
FILLERS = ("um", "uh", "erm", "hmm")


def analyze_text(text):
    words = WORD.findall(text)
    sentences = sum(bool(WORD.search(part)) for part in re.split(r"[.!?]+", text))
    counts = Counter(word.casefold() for word in words)
    return {
        "word_count": len(words),
        "sentence_count": sentences,
        "average_words_per_sentence": len(words) / sentences if sentences else 0.0,
        "filler_counts": {word: counts[word] for word in FILLERS},
    }


def collapse_repeats(lines):
    """Drop consecutive identical lines, which are usually a Whisper decoder loop. Returns (kept, dropped)."""
    kept, previous, dropped = [], None, 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line == previous:
            dropped += 1
            continue
        kept.append(line)
        previous = line
    return kept, dropped


def transcript_record(path, base=None):
    """Counts for one UTF-8 transcript named `Speaker_YYYY-MM-DD_HH-MM-SS.txt`. Labels are never predictions."""
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig")
    match = RECORDING_NAME.fullmatch(path.stem)
    recorded_at = None
    if match:
        try:
            recorded_at = datetime.strptime(f"{match['date']}_{match['time']}", "%Y-%m-%d_%H-%M-%S").isoformat()
        except ValueError:
            pass
    return {
        "path": path.relative_to(base).as_posix() if base else path.name,
        "speaker": match["speaker"] if match else None,
        "recorded_at_local": recorded_at,
        "metadata_status": "parsed" if recorded_at else "unrecognized_filename",
        **analyze_text(text),
    }


def analyze_corpus(directory):
    """Counts for every .txt transcript below a folder, with a summary per speaker."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError(f"Transcript directory does not exist: {directory}")
    paths = sorted(p for p in directory.rglob("*") if p.is_file() and p.suffix.lower() == ".txt")
    if not paths:
        raise ValueError("No .txt transcripts found in the supplied directory")
    records, errors = [], []
    for path in paths:
        try:
            records.append(transcript_record(path, directory))
        except (OSError, UnicodeError) as error:
            errors.append({"path": path.relative_to(directory).as_posix(), "error": str(error)})
    speakers = {}
    for record in records:
        summary = speakers.setdefault(record["speaker"] or "(unknown)", {"transcript_count": 0, "word_count": 0})
        summary["transcript_count"] += 1
        summary["word_count"] += record["word_count"]
    return {
        "schema_version": 1,
        "files_found": len(paths),
        "transcripts_analyzed": len(records),
        "empty_transcripts": sum(record["word_count"] == 0 for record in records),
        "unrecognized_filenames": sum(record["metadata_status"] != "parsed" for record in records),
        "word_count": sum(record["word_count"] for record in records),
        "speakers": speakers,
        "errors": errors,
        "records": records,
    }
