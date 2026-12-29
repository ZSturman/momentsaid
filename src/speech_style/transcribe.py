"""Local Whisper transcripts (MLX, Apple Silicon). Recordings are only read: never moved, renamed or rewritten.

The audio is decoded into memory, so no copy of it is left on disk if the process is killed. The network is used once,
to download the model weights; after that everything works offline.
"""
from pathlib import Path
import json
import os
import time

from .audio import DECODE_RATE, dbfs, decoded_blocks

MODELS = {"turbo": "mlx-community/whisper-large-v3-turbo", "large-v3": "mlx-community/whisper-large-v3-mlx"}
# Exact versions, so the weights that were tested are the ones downloaded.
REVISIONS = {MODELS["turbo"]: "a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb",
             MODELS["large-v3"]: "49e6aa286ad60c14352c404340ded53710378a11"}
MEDIA = {".mp4", ".mov", ".m4v", ".m4a", ".mp3", ".wav", ".flac", ".aac"}
SUFFIXES = (".json", ".srt", ".txt")
# Whisper invents words ("Thank you.") when there is nothing to hear. A recording whose loudest 10 ms stays below this
# level is treated as silent and gets an empty transcript.
SILENCE_DBFS = -60.0
SHORTEST_WORD = 0.2  # Seconds. Nothing can be said in less.


class ModelUnavailable(ValueError):
    """Whisper cannot run at all, so trying the next recording is pointless."""


def model_id(name):
    if name in MODELS:
        return MODELS[name]
    if "/" not in name:
        raise ValueError(f"Model must be one of {', '.join(MODELS)}, or an MLX Whisper model such as {MODELS['turbo']}")
    return name


def atomic_write(path, content, *, replace=False):
    """Write a new file in one step. Refuses to touch an existing file unless `replace` is set."""
    if path.exists() and not replace:
        raise FileExistsError(f"{path.name} already exists")
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        temporary.write_text(content, encoding="utf-8")
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)  # Fails rather than replacing a file created meanwhile.
    finally:
        temporary.unlink(missing_ok=True)


def srt_stamp(seconds):
    total = max(0, round(float(seconds) * 1000))
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def transcript_files(result, model, video):
    """Whisper output as JSON, SRT and TXT text (schema_version 1). JSON comes first because it holds everything:
    if writing stops after one file, nothing is lost."""
    segments = [{"id": segment.get("id", index), "start": float(segment.get("start", 0)),
                 "end": float(segment.get("end", segment.get("start", 0))), "text": str(segment.get("text", "")).strip(),
                 **({"words": segment["words"]} if segment.get("words") else {})}
                for index, segment in enumerate(result.get("segments") or [])]
    text = str(result.get("text", "")).strip() or " ".join(s["text"] for s in segments).strip()
    srt = "\n".join(f"{i}\n{srt_stamp(s['start'])} --> {srt_stamp(s['end'])}\n{s['text']}\n"
                    for i, s in enumerate(segments, 1) if s["text"])
    details = {"schema_version": 1, "source": Path(video).name, "language": result.get("language"), "model": model,
               "segments": segments, "text": text}
    return {".json": json.dumps(details, ensure_ascii=False, indent=2) + "\n", ".srt": srt, ".txt": text + "\n"}


def local_model(name):
    """Folder with the model weights, downloading them the first time (about 1.6 GB for turbo)."""
    if Path(name).is_dir():
        return name
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from huggingface_hub import snapshot_download

    def complete(folder):
        folder = Path(folder)
        return (folder / "config.json").exists() and any((folder / f"weights.{kind}").exists() for kind in ("safetensors", "npz"))

    options = {"revision": REVISIONS.get(name), "allow_patterns": ["config.json", "weights.*"]}
    try:
        folder = snapshot_download(name, local_files_only=True, **options)  # No request once the model is here.
        if complete(folder):
            return folder
    except Exception:  # Not downloaded yet.
        pass
    try:
        folder = snapshot_download(name, **options)
    except Exception as error:
        raise ModelUnavailable(f"The Whisper model {name} could not be downloaded ({type(error).__name__}). It is needed once "
                               "(about 1.6 GB). Check the internet connection and free disk space, then try again.") from error
    if not complete(folder):
        raise ModelUnavailable(f"{name} is not an MLX Whisper model")
    return folder


def decode(path):
    """16 kHz mono samples between -1 and 1."""
    try:
        import numpy
    except ImportError as error:
        raise ModelUnavailable("Transcription needs MLX Whisper (Apple Silicon)") from error
    with decoded_blocks(path, fill_gaps=True) as (blocks, _, _):
        samples = numpy.frombuffer(b"".join(blocks), dtype="<i2")
    if not samples.size:
        raise ValueError("The recording has no sound track")
    return samples.astype("float32") / 32768


def silent(samples):
    width = DECODE_RATE // 100
    whole = samples[:max(1, len(samples) // width) * width]
    windows = whole.reshape(-1, width) if len(whole) >= width else whole.reshape(1, -1)
    level = dbfs(float((windows.astype("float64") ** 2).mean(axis=1).max()) * 32768 ** 2)
    return level is None or level < SILENCE_DBFS


def without_inventions(result, samples):
    """Leave out text where nothing can have been said: in the last instant, after the end, or over silence.

    Whisper reads 30-second windows. When a recording is a moment longer than a window, the last one is almost empty
    and Whisper fills it with invented, often endlessly repeated words. Everything else is returned unchanged."""
    segments, duration = result.get("segments") or [], len(samples) / DECODE_RATE

    def possible(segment):
        start, end = float(segment.get("start", 0)), float(segment.get("end", 0))
        if start > duration - SHORTEST_WORD:
            return start <= 0  # A recording this short is judged by silent() alone.
        heard = samples[int(start * DECODE_RATE):int(end * DECODE_RATE)]
        return end <= start or not silent(heard)

    kept = [segment for segment in segments if possible(segment)]
    if len(kept) == len(segments):
        return result
    return {**result, "segments": kept, "text": "".join(str(segment.get("text", "")) for segment in kept)}


def transcribe_media(path, model=MODELS["turbo"], language=None, transcriber=None):
    samples = decode(path)
    if silent(samples):
        return transcript_files({"language": language, "segments": [], "text": ""}, model, path)
    weights = model
    if transcriber is None:
        try:
            import mlx_whisper
        except ImportError as error:
            raise ModelUnavailable("Transcription needs MLX Whisper (Apple Silicon)") from error
        transcriber, weights = mlx_whisper.transcribe, local_model(model)
    options = {"language": language} if language else {}
    result = transcriber(samples, path_or_hf_repo=weights, condition_on_previous_text=True, **options)
    return transcript_files(without_inventions(result, samples), model, path)


def transcribe_folder(directory, *, output=None, model="turbo", language=None, force=False, dry_run=False,
                      transcriber=None, progress=lambda _: None):
    """Transcribe recordings that have no transcript yet, beside each recording or mirrored under `output`."""
    root = Path(directory).expanduser()
    if not root.is_dir():
        raise ValueError(f"Folder does not exist: {root}")
    if force and not output:
        raise ValueError("--force replaces transcripts, so it needs --output with a separate folder")
    if output:
        output = Path(output).expanduser()
        if force and output.resolve().is_relative_to(root.resolve()):
            raise ValueError("With --force, choose an output folder outside the recordings")
    chosen = model_id(model)
    waiting, skipped = [], 0
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in MEDIA or path.name.startswith(".") or path.is_symlink() or not path.is_file():
            continue
        target = (output / path.relative_to(root)) if output else path
        if not force and any(target.with_suffix(suffix).exists() for suffix in SUFFIXES):
            skipped += 1  # Any existing transcript is reused.
            continue
        waiting.append((path, target))
    begin, completed, failures, interrupted = time.monotonic(), 0, [], False
    for index, (path, target) in enumerate(waiting, 1):
        progress(f"[{index}/{len(waiting)}] {path}")
        if dry_run:
            continue
        try:
            files = transcribe_media(path, chosen, language, transcriber)
            target.parent.mkdir(parents=True, exist_ok=True)
            for suffix, content in files.items():
                atomic_write(target.with_suffix(suffix), content, replace=force)
            completed += 1
        except KeyboardInterrupt:
            interrupted = True
            break
        except ModelUnavailable:
            raise
        except Exception as error:  # One bad recording must not stop the batch.
            failures.append({"path": str(path), "error": str(error)})
            progress(f"FAILED: {path}: {error}")
    return {"recordings_found": len(waiting) + skipped, "already_transcribed": skipped, "waiting": len(waiting),
            "completed": completed, "failures": failures, "interrupted": interrupted, "dry_run": dry_run,
            "elapsed_seconds": round(time.monotonic() - begin, 1), "model": chosen}
