"""One recording's speaking style: signal measurements and transcript-based estimates, kept apart.

`measured` comes from the audio alone and is repeatable. `estimated` also depends on what Whisper wrote down.
`flags` say why a number should not be trusted or compared.
"""
from .text import FILLERS, analyze_text, collapse_repeats

MIN_SECONDS, MIN_WORDS = 30, 50
NOISE_MARGIN_DB = 10  # Pauses fall from about 18 to 6 a minute once background comes this close to the threshold.
FASTEST_WPM = 330  # Faster than fluent conversation: the transcript or the quiet detection is wrong.

METRICS = {
    "duration_ms": ("measured", "Length of the audio track"),
    "rms_dbfs": ("measured", "Average digital level of the whole recording, including silence"),
    "active_rms_dbfs": ("measured", "Average digital level outside quiet windows"),
    "noise_floor_dbfs": ("measured", "Level that the quietest twentieth of the recording stays below"),
    "pause_count": ("measured", "Quiet intervals of at least the minimum length, not counting the start and end"),
    "quiet_ms": ("measured", "Total length of all quiet intervals, including the start and end"),
    "longest_pause_ms": ("measured", "Longest quiet interval between sounds"),
    "words": ("estimated", "Words in the Whisper transcript, with looped lines counted once"),
    "wpm_overall": ("estimated", "Transcribed words per minute of recording"),
    "wpm_speaking": ("estimated", "Transcribed words per minute outside quiet intervals"),
    "fillers": ("estimated", "Filler words Whisper wrote down; the real number is usually higher"),
}
FLAGS = {
    "short": "Under 30 seconds or 50 words: rates swing widely",
    "noisy_background": "Background sound is near or above the quiet threshold, so pauses are missed",
    "silent": "No window rises above the quiet threshold",
    "transcript_repetition": "Whisper repeated lines; word counts and pace may be wrong",
    "implausible_pace": "More words than anyone speaks in this time: the transcript or the quiet detection is wrong",
    "not_english": "Filler words are only counted in English",
    "no_words": "The transcript has no words",
}
UNRELIABLE_PACE = {"short", "transcript_repetition", "implausible_pace", "no_words", "silent"}
UNRELIABLE_PAUSES = {"short", "noisy_background", "silent"}
LIMITATIONS = [
    "A pause is a stretch quieter than the threshold. Music, traffic or a TV hides pauses, and very quiet speech "
    "can be counted as one.",
    "Background noise strongly affects how many pauses are found, even below the caution level. A difference between "
    "years, places or phones usually shows how the recordings were made, not a change in how someone speaks.",
    "Loudness is a digital level. It depends on the phone, its automatic gain and the distance to the microphone, "
    "so it does not show how loudly someone spoke and should not be compared between people or devices.",
    "Pace uses Whisper's words. Whisper can skip, repeat or invent words, especially in noise and silence.",
    "Whisper usually leaves out \"um\", \"uh\", stutters and restarts. Filler counts are what it wrote down, "
    "a lower limit, and say nothing about how often someone really used them.",
    "Other voices in a recording are counted as the speaker's.",
    "None of these numbers measure mood, health, honesty or ability.",
]


def speaking_style(audio, lines, *, language="en"):
    """Combine `audio.measure()` output with transcript lines (Whisper segments in order)."""
    duration = audio["duration_seconds"]
    edge = audio["window_seconds"] * 1.5
    inner = [p for p in audio["pauses"] if p["start_seconds"] > edge and p["end_seconds"] < duration - edge]
    length = lambda pauses: sum(p["end_seconds"] - p["start_seconds"] for p in pauses)
    quiet = length(audio["pauses"])
    kept, repeated = collapse_repeats(lines)
    counts = analyze_text(" ".join(kept))
    words, speaking = counts["word_count"], duration - quiet
    english = language in (None, "en", "english")
    flags = []
    if duration < MIN_SECONDS or words < MIN_WORDS:
        flags.append("short")
    if audio["active_rms_dbfs"] is None:
        flags.append("silent")
    elif audio["noise_floor_dbfs"] is not None and audio["noise_floor_dbfs"] >= audio["pause_threshold_dbfs"] - NOISE_MARGIN_DB:
        flags.append("noisy_background")
    if repeated > max(2, len(kept) * 0.05):
        flags.append("transcript_repetition")
    if not words:
        flags.append("no_words")
    if not english:
        flags.append("not_english")
    pace = words * 60 / speaking if words and speaking >= 1 else None
    if pace is not None and pace > FASTEST_WPM:
        flags.append("implausible_pace")
    decibels = lambda value: None if value is None else round(value, 2)
    return {
        "measured": {
            "duration_ms": round(duration * 1000),
            "rms_dbfs": decibels(audio["rms_dbfs"]),
            "active_rms_dbfs": decibels(audio["active_rms_dbfs"]),
            "noise_floor_dbfs": decibels(audio["noise_floor_dbfs"]),
            "quiet_ms": round(quiet * 1000),
            "inner_quiet_ms": round(length(inner) * 1000),
            "pause_count": len(inner),
            "longest_pause_ms": round(max((length([p]) for p in inner), default=0) * 1000),
            "pauses": [[round(p["start_seconds"] * 1000), round(p["end_seconds"] * 1000)] for p in inner],
        },
        "estimated": {
            "words": words,
            "wpm_overall": round(words * 60 / duration, 1) if words else None,
            "wpm_speaking": round(pace, 1) if pace is not None else None,
            "fillers": {word: counts["filler_counts"][word] for word in FILLERS} if english else None,
        },
        "flags": flags,
        "settings": {"pause_threshold_dbfs": audio["pause_threshold_dbfs"],
                     "minimum_pause_seconds": audio["minimum_pause_seconds"]},
    }
