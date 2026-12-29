"""Adding material: scan the archive folder, transcribe new videos, and refresh every stage for what changed.

New recordings arrive two ways:
- exported into the archive folder in the usual layout (`<Thread>_N_of_M/<stamp>_<zone>_<Sender>/...`), or
- added from the explorer, which stores them under `Added/<Thread>/<stamp>_<zone>_<Sender>/`.

The pipeline only ever *adds* files to the archive folder: uploads, and Whisper transcripts written next to a video
that has none. It never modifies, moves or deletes an existing file. Model stages run only for recordings that
are new or whose transcript changed, so pressing "Process" twice does nothing the second time.
"""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from urllib.request import ProxyHandler, build_opener
from zoneinfo import ZoneInfo
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback

from .db import setting
from .ingest import KINDS, OFFSETS, canonical_groups, discover, identity, indexed, recording_id, unsupported
from speech_style.transcribe import MODELS, ModelUnavailable, atomic_write, transcribe_media, transcript_files

WHISPER_MODEL = MODELS["turbo"]
ADDED = "Added"
# A place whose clock uses each label, to turn the time typed for an upload into the right label for its date.
PLACES = {label: place for place, labels in {
    "America/Los_Angeles": "PST PDT", "America/Denver": "MST MDT", "America/Chicago": "CST CDT", "America/New_York": "EST EDT",
    "America/Halifax": "AST ADT", "America/Anchorage": "AKST AKDT", "Pacific/Honolulu": "HST", "Europe/London": "GMT BST",
    "Europe/Paris": "CET CEST", "Europe/Athens": "EET EEST", "Australia/Sydney": "AEST AEDT",
    "Pacific/Auckland": "NZST NZDT"}.items() for label in labels.split()}
JOB_LOCK = threading.RLock()  # Requests run in threads; only one may start a job.
SAFE_NAME = re.compile(r"^[A-Za-z][A-Za-z .'-]{0,39}$")
UPLOAD_KINDS = {".mp4", ".json", ".srt", ".txt"}


def source_root(db):
    root = setting(db, "source_root")
    if not root:
        raise ValueError('No recordings have been added yet. In Terminal, run: conversation-archive process "/path/to/your/folder" --no-model')
    return Path(root).resolve()


def scan(db):
    """What `process` would do, without changing anything."""
    root = source_root(db)
    groups = discover(root)
    known = {row["recording_id"] for row in db.execute("SELECT recording_id FROM asset")}
    assets = {}
    for row in db.execute("SELECT recording_id,kind,path,bytes,mtime_ns,sha256 FROM asset"):
        assets[(row["recording_id"], row["kind"])] = row
    present = {row["id"] for row in db.execute("SELECT id FROM recording WHERE present=1")}
    recorded_copies = {row["path"] for row in db.execute("SELECT path FROM recording_alias")}
    copies = canonical_groups(groups, indexed(db))  # The same rule `ingest` uses.
    new, changed, untranscribed, duplicates, seen = [], [], [], [], set()
    for key, files in sorted(groups.items()):
        if key in copies and key in recorded_copies:
            continue
        rid = recording_id(key)
        seen.add(rid)
        thread, sender, stamp, zone, _ = identity(key)
        entry = {"key": key, "thread": thread, "sender": sender, "recorded": stamp, "zone": zone,
                 "files": sorted(KINDS[path.suffix.lower()] for path in files.values())}
        has_transcript = any(kind in files for kind in ("json", "srt", "txt"))
        if key in copies:
            duplicates.append({**entry, "duplicate_of": groups[copies[key]]["video"].relative_to(root).as_posix()})
            continue
        if rid not in known:
            new.append(entry)
            if "video" in files and not has_transcript:
                untranscribed.append(entry)
            continue
        for kind, path in files.items():
            stat = path.stat()
            prior = assets.get((rid, kind))
            if not prior or (prior["bytes"], prior["mtime_ns"]) != (stat.st_size, stat.st_mtime_ns):
                changed.append(entry)
                break
        if "video" in files and not has_transcript:
            untranscribed.append(entry)
    missing = [rid for rid in present if rid not in seen]
    failed = [dict(row) for row in db.execute("""
        SELECT r.id,r.thread,r.sender,r.stamp_local,s.name,s.detail FROM stage s JOIN recording r ON r.id=s.recording_id
        WHERE r.present=1 AND s.status='failed' AND s.name IN ('fts','media') ORDER BY r.stamp_local""")]
    return {"root": str(root), "source_sets": len(groups), "new": new, "changed": changed,
            "untranscribed": untranscribed, "duplicates": duplicates, "missing": len(missing), "failed": failed,
            "unsupported": unsupported(root),
            "transcriber": transcriber_status(), "model_server": model_server_status()}


def transcriber_status():
    try:
        import mlx_whisper  # noqa: F401
        if not shutil.which("ffmpeg"):
            return {"available": False, "model": WHISPER_MODEL,
                    "note": "Transcription needs FFmpeg. Install it with: brew install ffmpeg"}
        return {"available": True, "model": WHISPER_MODEL}
    except ImportError:
        return {"available": False, "model": WHISPER_MODEL,
                "note": "MLX Whisper is not installed. Transcription needs a Mac with Apple Silicon"}


def model_server_status():
    from .extract import BASE, DEFAULT_MODEL
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(BASE + "/models", timeout=3) as handle:
            models = [item["id"] for item in json.load(handle)["data"]]
        return {"reachable": True, "model": DEFAULT_MODEL, "model_available": DEFAULT_MODEL in models}
    except (OSError, ValueError, KeyError):
        return {"reachable": False, "model": DEFAULT_MODEL,
                "note": "Start LM Studio's local server to run model extraction and themes"}


def transcribe_missing(db, announce, *, model=WHISPER_MODEL, limit=None, entries=None, language=None):
    root = source_root(db)
    entries = entries if entries is not None else scan(db)["untranscribed"]
    done, failed = [], []
    for entry in entries[:limit] if limit else entries:
        video = (root / entry["key"]).with_suffix(".mp4")
        if not video.resolve().is_relative_to(root) or not video.is_file():
            failed.append({"key": entry["key"], "error": "video not found"})
            continue
        try:
            begin = time.time()
            existing = [suffix for suffix in (".json", ".srt", ".txt") if video.with_suffix(suffix).exists()]
            if existing:
                raise FileExistsError(f"{video.with_suffix(existing[0]).name} already exists")
            for suffix, content in transcript_files_for(video, model, *([language] if language else [])).items():
                atomic_write(video.with_suffix(suffix), content)
            done.append({"key": entry["key"], "seconds": round(time.time() - begin, 1)})
            announce(f"Transcribed {entry['key']} ({done[-1]['seconds']} s)")
        except ModelUnavailable:
            raise
        except Exception as error:  # One bad recording must not stop the rest.
            failed.append({"key": entry["key"], "error": str(error) or type(error).__name__})
            announce(f"Transcription failed for {entry['key']}: {error}")
    return {"model": model, "transcribed": done, "failed": failed}


def transcript_files_for(video, model, language=None):
    return transcribe_media(video, model, language)


def home_zone(db):
    """Time zone for uploads: the one most recordings use, otherwise this Mac's."""
    for row in db.execute("SELECT zone FROM recording WHERE zone IS NOT NULL GROUP BY zone ORDER BY count(*) DESC"):
        if row["zone"] in PLACES:
            return PLACES[row["zone"]]
    try:
        name = str(Path("/etc/localtime").resolve()).split("/zoneinfo/", 1)[1]
        ZoneInfo(name)
        return name
    except (IndexError, KeyError, OSError, ValueError):
        return "UTC"


def zone_label(local, place):
    """The label file names use at that moment, such as PDT; GMT+0530 where a zone has no known label."""
    aware = local.replace(tzinfo=ZoneInfo(place))
    if OFFSETS.get(aware.tzname()) is not None and aware.utcoffset().total_seconds() == OFFSETS[aware.tzname()] * 3600:
        return aware.tzname()
    minutes = round(aware.utcoffset().total_seconds() / 60)
    return f"GMT{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02}{abs(minutes) % 60:02}"


def save_upload(db, stream, length, *, filename, thread, sender, recorded):
    """Store one uploaded file under Added/. Returns the archive-relative path. Never overwrites."""
    root = source_root(db)
    suffix = Path(filename or "").suffix.lower()
    if suffix not in UPLOAD_KINDS:
        raise ValueError("Add .mp4 videos or .json, .srt or .txt transcripts")
    thread, sender = " ".join(str(thread).split()), " ".join(str(sender).split())
    if not SAFE_NAME.fullmatch(thread) or not SAFE_NAME.fullmatch(sender):
        raise ValueError("Conversation and sender names may use letters, spaces, apostrophes and hyphens (40 at most)")
    try:
        local = datetime.fromisoformat(str(recorded)).replace(tzinfo=None, microsecond=0)
    except ValueError as error:
        raise ValueError("Give the recording date and time") from error
    zone = zone_label(local, home_zone(db))
    stem = f"{local:%Y-%m-%d_%H-%M-%S}_{zone}_{sender.replace(' ', '_')}"
    folder = root / ADDED / thread.replace(" ", "_") / stem
    target = folder / (stem + suffix)
    if not target.resolve().is_relative_to(root):
        raise ValueError("Invalid destination")
    if target.exists():
        raise FileExistsError(f"{target.relative_to(root)} already exists")
    if not 0 < length <= 8 * 1024 ** 3:
        raise ValueError("Files must be between 1 byte and 8 GB")
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{target.name}.upload-{os.getpid()}"
    try:
        with temporary.open("xb") as out:
            remaining = length
            while remaining:
                block = stream.read(min(remaining, 1024 * 1024))
                if not block:
                    raise ValueError("Upload ended early")
                out.write(block)
                remaining -= len(block)
        if suffix == ".json":
            doc = json.loads(temporary.read_bytes())
            if not isinstance(doc.get("segments"), list):
                raise ValueError("A JSON transcript needs a segments list (Whisper format)")
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target.relative_to(root).as_posix()


# ------------------------------------------------------------------------------------------- process job

class Job:
    """Progress reporting to the `job` table, read by the explorer."""

    def __init__(self, db, job_id, announce):
        self.db, self.id, self.announce, self.steps, self.lines = db, job_id, announce, [], []

    def save(self, status="running"):
        if not self.id:
            return
        with self.db:
            self.db.execute("""UPDATE job SET status=?,steps=?,log=?,finished=CASE WHEN ?<>'running'
                THEN CURRENT_TIMESTAMP END WHERE id=?""", (status, json.dumps(self.steps), "\n".join(self.lines[-300:]),
                                                           status, self.id))

    def log(self, text):
        self.lines.append(f"{time.strftime('%H:%M:%S')} {text}")
        self.announce(text)
        self.save()

    def step(self, name, function, *args, skip=None, optional=False, **kwargs):
        """Run one stage. When an `optional` stage fails, the failure is recorded and the later stages still run."""
        entry = {"name": name, "status": "running", "started": time.strftime("%H:%M:%S")}
        self.steps.append(entry)
        if skip:
            entry.update(status="skipped", detail=skip)
            self.log(f"{name}: skipped ({skip})")
            return None
        self.log(f"{name}: started")
        begin = time.time()
        try:
            result = function(*args, **kwargs)
        except Exception as error:
            entry.update(status="failed", detail=f"{type(error).__name__}: {error}"[:600],
                         seconds=round(time.time() - begin, 1))
            self.log(f"{name}: failed: {error}")
            if optional:
                return None
            raise
        entry.update(status="complete", seconds=round(time.time() - begin, 1), detail=brief(result))
        self.log(f"{name}: done in {entry['seconds']} s")
        return result


def brief(result):
    if not isinstance(result, dict):
        return result
    return {key: (len(value) if isinstance(value, list) else value) for key, value in result.items()
            if not isinstance(value, dict) or key in {"groups"}}


def active_versions(db):
    return {row["id"]: row["active_version"] for row in db.execute("SELECT id,active_version FROM recording WHERE present=1")}


def process(db, db_path, announce, *, transcribe=True, use_model=True, speaking=False, job=None):
    from .extract import DEFAULT_MODEL, revalidate, run as extract
    from .ingest import ingest, verify_media
    from .knowledge import reconcile
    from .lexicon import run_lexicon
    from .semantic import build_index, model_directory
    from .themes import group_items, run as run_themes
    from .threads import analyze_replies
    from .topics import run_rules

    tracker = Job(db, job, announce)
    try:
        found = tracker.step("Scan the archive folder", scan, db)
        tracker.step("Transcribe new videos", transcribe_missing, db, tracker.log, entries=found["untranscribed"], optional=True,
                     skip=None if transcribe and found["untranscribed"] and found["transcriber"]["available"] else
                     ("nothing to transcribe" if not found["untranscribed"] else
                      "transcription turned off" if not transcribe else found["transcriber"]["note"]))
        before = active_versions(db)
        tracker.step("Index transcripts", ingest, db, source_root(db), tracker.log)
        after = active_versions(db)
        fresh = sorted(rid for rid, version in after.items() if version and before.get(rid) != version)
        tracker.log(f"{len(fresh)} new or changed recordings")
        tracker.step("Verify videos", verify_media, db, source_root(db), tracker.log)
        tracker.step("Semantic index", build_index, db, model_directory(db, Path(db_path).parent), tracker.log, optional=True)
        tracker.step("Keyword topics and activities", run_rules, db, tracker.log)
        tracker.step("Animals and subjects", run_lexicon, db, tracker.log)
        from .speaking import run as measure_speaking
        tracker.step("Speaking style (pauses, pace, loudness)", measure_speaking, db, tracker.log,
                     skip=None if speaking else "optional; not selected")
        server = model_server_status()
        reason = ("model stages turned off" if not use_model else
                  "no new recordings" if not fresh else
                  server["note"] if not server["reachable"] else
                  None if server["model_available"] else f"{server['model']} is not installed in LM Studio")
        extracted = tracker.step("Model extraction of facts", extract, db, tracker.log, model=DEFAULT_MODEL, ids=fresh, workers=4,
                                 order="chronological", skip=reason)
        if extracted and extracted.get("chunks"):
            tracker.step("Apply validation rules", revalidate, db, tracker.log)
        from .scheduler import status as scheduler_status
        idle = scheduler_status(Path(db_path).parent)
        scheduled = (idle.get("config") or {}).get("enabled") and idle.get("running")
        tracker.step("Themes (stories, ideas, deaths, emotions…)", run_themes, db, tracker.log, model=DEFAULT_MODEL,
                     ids=fresh, workers=4,
                     skip=reason or ("the idle scheduler reads new recordings when the Mac is free" if scheduled else None))
        tracker.step("Reply links", analyze_replies, db, tracker.log)
        tracker.step("Conflicts and entities", reconcile, db,
                     skip=reason or (None if extracted and extracted.get("chunks") else "no new facts"))
        tracker.step("Group themes", group_items, db, tracker.log)
        tracker.save("complete")
        if not job:
            announce("Finished. Open the app with: conversation-archive serve --open")
        return {"new_or_changed": len(fresh), "steps": tracker.steps}
    except Exception:
        tracker.lines.append(traceback.format_exc(limit=4))
        tracker.save("failed")
        raise


def start_job(db, db_path, options):
    """Launch `conversation-archive process` in its own process so the explorer stays responsive."""
    with JOB_LOCK:
        running = running_job(db)
        if running:
            raise ValueError("A processing job is already running")
        job_id = sha256(f"{time.time()}:{os.getpid()}".encode()).hexdigest()[:16]
        command = [str(Path(sys.executable)), "-m", "conversation_archive.cli", "--db", str(db_path), "process", "--job", job_id]
        if not options.get("transcribe", True):
            command.append("--no-transcribe")
        if not options.get("model", True):
            command.append("--no-model")
        if options.get("speaking"):
            command.append("--speaking")
        with db:
            db.execute("INSERT INTO job(id,kind,status,options) VALUES (?,?,?,?)", (job_id, "process", "running",
                                                                                  json.dumps(options)))
        log = Path(db_path).parent / "process-latest.log"
        with log.open("w") as handle:
            child = subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     start_new_session=True, cwd=str(Path(db_path).parent))
        with db:
            db.execute("UPDATE job SET pid=? WHERE id=?", (child.pid, job_id))
        return job_id


def alive(pid, job_id):
    """Whether that process is still this job. A process number alone is not enough: a killed job stays listed until the
    server collects it, and macOS reuses numbers after a restart."""
    if not pid:
        return False
    listed = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
    return job_id in listed.stdout


def running_job(db):
    with JOB_LOCK:
        for row in db.execute("SELECT * FROM job WHERE status='running'").fetchall():
            if alive(row["pid"], row["id"]):
                return dict(row)
            with db:  # The process ended without reporting (killed, crashed, Mac restarted).
                db.execute("""UPDATE job SET status='failed',finished=CURRENT_TIMESTAMP,log=coalesce(log,'') || ?
                    WHERE id=? AND status='running'""",
                           ("\nThe processing job stopped unexpectedly. Press Process to continue.", row["id"]))
        return None


def jobs(db, limit=8):
    running_job(db)
    rows = db.execute("SELECT * FROM job ORDER BY started DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(row), "steps": json.loads(row["steps"] or "[]")} for row in rows]
