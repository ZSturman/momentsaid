"""Duration, loudness and quiet intervals, measured from the audio signal in 10 ms windows.

Everything here is a measurement of the recording, not of the speaker: levels are digital (dBFS) and depend on the
microphone, its automatic gain and the distance to it. Source files are only read; compressed media is decoded by
FFmpeg into a pipe, so no temporary file is written.
"""
from array import array
from contextlib import contextmanager
from pathlib import Path
import math
import shutil
import subprocess
import sys
import tempfile
import wave

try:
    import numpy
except ImportError:  # The core works without it, more slowly.
    numpy = None

PAUSE_THRESHOLD = -40.0
MIN_PAUSE_SECONDS = 0.5
WINDOW_SECONDS = 0.01
DECODE_RATE = 16_000
FULL_SCALE = 32768
BLOCK_SECONDS = 30


def check_settings(pause_threshold, min_pause_length):
    if not math.isfinite(pause_threshold) or pause_threshold > 0:
        raise ValueError("Pause threshold must be finite and at most 0 dBFS")
    if not math.isfinite(min_pause_length) or min_pause_length <= 0:
        raise ValueError("Minimum pause length must be finite and greater than zero")


def dbfs(mean_square):
    return 10 * math.log10(mean_square / FULL_SCALE ** 2) if mean_square > 0 else None


@contextmanager
def wav_blocks(path):
    """(byte blocks, rate, channels) of an uncompressed 16-bit WAV."""
    with wave.open(str(path), "rb") as audio:
        if audio.getsampwidth() != 2 or audio.getcomptype() != "NONE":
            raise ValueError("Expected uncompressed 16-bit PCM WAV")
        rate, channels = audio.getframerate(), audio.getnchannels()
        yield iter(lambda: audio.readframes(rate * BLOCK_SECONDS), b""), rate, channels


@contextmanager
def decoded_blocks(path, fill_gaps=False):
    """(byte blocks, rate, channels) of any media FFmpeg can read, mixed to 16 kHz mono.

    A few recordings have holes in their sound track. FFmpeg joins the pieces, which moves everything after a hole
    earlier than in the video; `fill_gaps` puts silence there instead. It changes nothing in other recordings."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ValueError("This format needs FFmpeg; supply a 16-bit PCM WAV or install FFmpeg")
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            [ffmpeg, "-nostdin", "-v", "error", "-i", str(Path(path).resolve()), "-vn",
             *(["-af", "aresample=async=1:min_hard_comp=0.1"] if fill_gaps else []), "-ac", "1",
             "-ar", str(DECODE_RATE), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)

        def blocks():
            while block := process.stdout.read(DECODE_RATE * 2 * BLOCK_SECONDS):
                yield block
            if process.wait():  # Checked before any result is returned, so a partial decode is never reported.
                raise ValueError("FFmpeg could not decode the recording; check that it contains an audio stream")

        try:
            yield blocks(), DECODE_RATE, 1
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.kill()
            process.wait()


def is_pcm_wav(path):
    try:
        with wav_blocks(path):
            return True
    except (wave.Error, EOFError, ValueError):
        return False


def window_energy(blocks, rate, channels):
    """Yield (sum of squares, samples) for each 10 ms window; the last window may be shorter."""
    width = max(1, round(rate * WINDOW_SECONDS)) * channels
    pending = b""
    for block in blocks:
        pending += block
        whole = len(pending) // (width * 2) * width * 2
        if whole:
            yield from _energy(pending[:whole], width)
            pending = pending[whole:]
    pending = pending[:len(pending) // 2 * 2]
    if pending:
        yield from _energy(pending, len(pending) // 2)


def _energy(data, width):
    if numpy is not None:
        samples = numpy.frombuffer(data, dtype="<i2").astype("int64").reshape(-1, width)
        for total in numpy.einsum("ij,ij->i", samples, samples).tolist():
            yield total, width
        return
    samples = array("h", data)
    if sys.byteorder != "little":
        samples.byteswap()
    for start in range(0, len(samples), width):
        yield sum(value * value for value in samples[start:start + width]), width


def summarize(windows, rate, channels, pause_threshold=PAUSE_THRESHOLD, min_pause_length=MIN_PAUSE_SECONDS):
    """Loudness and quiet runs from window energies, including the recording's edges."""
    check_settings(pause_threshold, min_pause_length)
    limit = FULL_SCALE ** 2 * 10 ** (pause_threshold / 10)  # Mean square at the threshold.
    per_window = max(1, round(rate * WINDOW_SECONDS))
    frames, total, active, active_samples, quiet_since = 0, 0, 0, 0, None
    pauses, levels = [], []
    for energy, samples in windows:
        mean = energy / samples
        levels.append(mean)
        total += energy
        if mean < limit:
            if quiet_since is None:
                quiet_since = frames
        else:
            active += energy
            active_samples += samples
            if quiet_since is not None:
                if (frames - quiet_since) / rate + 1e-9 >= min_pause_length:
                    pauses.append((quiet_since / rate, frames / rate))
                quiet_since = None
        frames += samples // channels
    if not frames:
        raise ValueError("Audio contains no samples")
    duration = frames / rate
    if quiet_since is not None and duration - quiet_since / rate + 1e-9 >= min_pause_length:
        pauses.append((quiet_since / rate, duration))
    levels.sort()
    lengths = [end - start for start, end in pauses]
    return {
        "duration_seconds": duration,
        "rms_dbfs": dbfs(total / (frames * channels)),
        "active_rms_dbfs": dbfs(active / active_samples) if active_samples else None,
        "noise_floor_dbfs": dbfs(levels[len(levels) // 20]),
        "pauses": [{"start_seconds": start, "end_seconds": end} for start, end in pauses],
        "pause_count": len(pauses),
        "average_pause_seconds": sum(lengths) / len(lengths) if lengths else 0.0,
        "pause_threshold_dbfs": pause_threshold,
        "minimum_pause_seconds": min_pause_length,
        "window_seconds": per_window / rate,
    }


def pcm_stats(path, pause_threshold=PAUSE_THRESHOLD, min_pause_length=MIN_PAUSE_SECONDS):
    """Measurements of an uncompressed 16-bit WAV at its own rate and channel count."""
    check_settings(pause_threshold, min_pause_length)
    with wav_blocks(path) as (blocks, rate, channels):
        return summarize(window_energy(blocks, rate, channels), rate, channels, pause_threshold, min_pause_length)


def measure(path, pause_threshold=PAUSE_THRESHOLD, min_pause_length=MIN_PAUSE_SECONDS):
    """Measurements of any recording: PCM WAV directly, everything else through FFmpeg."""
    check_settings(pause_threshold, min_pause_length)
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"Recording does not exist: {path}")
    if is_pcm_wav(path):
        return pcm_stats(path, pause_threshold, min_pause_length)
    with decoded_blocks(path) as (blocks, rate, channels):
        return summarize(window_energy(blocks, rate, channels), rate, channels, pause_threshold, min_pause_length)


def detect_pauses(path, pause_threshold=PAUSE_THRESHOLD, min_pause_length=MIN_PAUSE_SECONDS):
    """(start_ms, end_ms) of each quiet interval in a 16-bit PCM WAV."""
    return [(round(pause["start_seconds"] * 1000), round(pause["end_seconds"] * 1000))
            for pause in pcm_stats(path, pause_threshold, min_pause_length)["pauses"]]


def mean_pitch(path):
    """Mean voiced pitch in Hz (65-600 Hz search), or None when no voiced frame was found. Needs librosa."""
    try:
        import librosa
        import numpy as np
    except ImportError as error:
        raise ValueError('Pitch needs optional dependencies: install the "pitch" extra') from error
    if is_pcm_wav(path):
        samples, rate = librosa.load(path, sr=DECODE_RATE)
    else:
        with decoded_blocks(path) as (blocks, rate, _):
            samples = np.frombuffer(b"".join(blocks), dtype="<i2").astype("float32") / FULL_SCALE
    pitch, voiced, _ = librosa.pyin(samples, sr=rate, fmin=65, fmax=600, frame_length=1024)
    valid = pitch[voiced & np.isfinite(pitch)]
    return float(valid.mean()) if valid.size else None


def analyze_audio(path, transcript=None, pitch=False, pause_threshold=PAUSE_THRESHOLD,
                  min_pause_length=MIN_PAUSE_SECONDS):
    """The `audio` report: measurements, plus words per minute when a matching transcript is given."""
    from .text import transcript_record
    path = Path(path)
    metrics = measure(path, pause_threshold, min_pause_length)
    if pitch:
        metrics["mean_voiced_pitch_hz"] = mean_pitch(path)
    if transcript is not None:
        metrics["transcript"] = transcript_record(transcript)
        metrics["words_per_minute"] = metrics["transcript"]["word_count"] * 60 / metrics["duration_seconds"]
    return {"schema_version": 1, "recording": path.name, **metrics}
