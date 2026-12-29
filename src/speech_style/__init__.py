"""Speech measurement for recordings and transcripts, independent of any one application.

- `text`: word, sentence and filler counts; transcript collections
- `audio`: duration, loudness and quiet intervals, measured from the signal (FFmpeg decodes, nothing is written)
- `style`: one recording's speaking style, with measurements and transcript-based estimates kept apart
- `transcribe`: local Whisper transcripts, written beside a recording or to another folder; sources are never moved
- `cli`: the same functions from the terminal (`speech-style`)

The package knows nothing about Marco Polo or the archive and imports nothing from it. The core needs only the
standard library and FFmpeg; numpy makes it faster, librosa adds pitch and mlx-whisper adds transcription.
"""
from .audio import analyze_audio, detect_pauses, measure, pcm_stats
from .style import LIMITATIONS, METRICS, speaking_style
from .text import analyze_corpus, analyze_text, transcript_record

__all__ = ["analyze_audio", "analyze_corpus", "analyze_text", "detect_pauses", "measure", "pcm_stats",
           "speaking_style", "transcript_record", "LIMITATIONS", "METRICS"]
