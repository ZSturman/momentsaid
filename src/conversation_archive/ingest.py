from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import file_digest, sha256
from pathlib import Path
import json
import math
import re
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor

from . import participants
from .db import mark

# Hours from UTC for the zone labels that can appear in file names. Labels shared by several countries (CST, BST) are read
# as in the US and the UK. IST could be India, Ireland or Israel, so its recordings keep their clock time but get no UTC time.
OFFSETS = {"PST": -8, "PDT": -7, "MST": -7, "MDT": -6, "CST": -6, "CDT": -5, "EST": -5, "EDT": -4, "AST": -4, "ADT": -3,
           "AKST": -9, "AKDT": -8, "HST": -10, "UTC": 0, "GMT": 0, "BST": 1, "WET": 0, "WEST": 1, "CET": 1, "CEST": 2,
           "EET": 2, "EEST": 3, "MSK": 3, "SAST": 2, "JST": 9, "KST": 9, "AWST": 8, "ACST": 9.5, "ACDT": 10.5, "AEST": 10,
           "AEDT": 11, "NZST": 12, "NZDT": 13, "IST": None}
ZONE = "|".join(sorted(OFFSETS, key=len, reverse=True))
NAME = re.compile(rf"^(\d{{4}}-\d\d-\d\d)_(\d\d-\d\d-\d\d)_((?:GMT|UTC)[+-]\d{{1,2}}(?:\d\d)?|{ZONE})_(.+)$")
PART = re.compile(r"^(.+)_\d+_of_\d+$")
KINDS = {".mp4": "video", ".json": "json", ".srt": "srt", ".txt": "txt"}
FTS_REVISION = "passages-v1"
# Media the importer does not read. They are reported so nothing in an export goes missing silently.
UNSUPPORTED = {".mov", ".m4v", ".m4a", ".mp3", ".wav", ".jpg", ".jpeg", ".png", ".heic", ".gif", ".zip"}


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def discover(root):
    groups = defaultdict(dict)
    for path in root.rglob("*"):
        kind = KINDS.get(path.suffix.lower())
        if kind and not path.is_symlink() and path.is_file():
            groups[path.with_suffix("").relative_to(root).as_posix()][kind] = path
    return groups


def unsupported(root):
    """Count media files in the archive folder that the importer cannot read, by type."""
    return dict(Counter(path.suffix.lower() for path in root.rglob("*")
                        if path.suffix.lower() in UNSUPPORTED and not path.name.startswith(".") and path.is_file()))


def zone_offset(zone):
    """timedelta from UTC for a file-name zone such as PDT or GMT+0530, or None when it is unknown."""
    if match := re.fullmatch(r"(?:GMT|UTC)([+-])(\d{1,2})(\d\d)?", zone or ""):
        size = timedelta(hours=int(match[2]), minutes=int(match[3] or 0))
        return -size if match[1] == "-" else size
    hours = OFFSETS.get(zone)
    return None if hours is None else timedelta(hours=hours)


def recording_id(key):
    return sha256(key.encode()).hexdigest()[:24]


def indexed(db):
    """Recordings that already have results or corrections attached."""
    return {row["id"] for row in db.execute("SELECT id FROM recording WHERE present=1 AND active_version IS NOT NULL")}


def canonical_groups(groups, known=frozenset()):
    """{copy: original} for byte-identical videos. A recording that is already indexed stays the original, so a later
    export or upload that repeats it never replaces it."""
    by_size = defaultdict(list)
    for key, assets in groups.items():
        if "video" in assets:
            by_size[assets["video"].stat().st_size].append(key)
    aliases = {}
    for candidates in by_size.values():
        if len(candidates) < 2:
            continue
        by_hash = {}
        for key in sorted(candidates, key=lambda item: (recording_id(item) not in known, -len(groups[item]), item)):
            signature = digest(groups[key]["video"])
            existing = by_hash.setdefault(signature, key)
            if existing != key:
                aliases[key] = existing
    return aliases


def identity(key):
    path = Path(key)
    part = PART.fullmatch(path.parts[0])
    if part:
        thread = part.group(1).replace("_", " ")
    elif path.parts[0] == "Added" and len(path.parts) > 2:
        thread = path.parts[1].replace("_", " ")  # Added from the explorer: Added/<Thread>/<stamp>_<zone>_<Sender>/
    else:
        thread = "Unassigned"
    match = NAME.fullmatch(path.name)
    if not match:
        return thread, "Unknown", None, None, None
    date, clock, zone, sender = match.groups()
    local = datetime.fromisoformat(date + "T" + clock.replace("-", ":"))
    offset = zone_offset(zone)
    utc = None if offset is None else local.replace(tzinfo=timezone(offset)).astimezone(timezone.utc).isoformat()
    return thread, sender.replace("_", " "), local.isoformat(), zone, utc


def ms(value):
    return round(float(value) * 1000) if isinstance(value, (float, int)) and math.isfinite(value) else None


def srt_time(text):
    h, m, seconds = text.replace(",", ".").split(":")
    return int(h)*3600 + int(m)*60 + float(seconds)


def read_transcript(assets):
    flags = []
    if "json" in assets:
        try:
            doc = json.loads(assets["json"].read_bytes())
            if not isinstance(doc["segments"], list):
                raise ValueError("expected segments array")
            rows = [(x.get("id"), ms(x.get("start")), ms(x.get("end")), x["text"],
                     json.dumps(x["words"], ensure_ascii=False) if x.get("words") else None)
                    for x in doc["segments"]]
            if "txt" in assets and not doc.get("text"):
                doc["text"] = assets["txt"].read_text(encoding="utf-8-sig")
            if any(row[3].strip() for row in rows) or doc.get("text", "").strip():
                return "json", doc.get("model"), doc.get("language"), doc.get("text", ""), rows, flags
            flags.append("empty_json")
        except (ValueError, TypeError, AttributeError, KeyError):
            flags.append("invalid_json")
    if "srt" in assets:
        rows = []
        for block in re.split(r"\n\s*\n", assets["srt"].read_text(encoding="utf-8-sig").strip()):
            lines = block.splitlines()
            if len(lines) < 3 or " --> " not in lines[1]:
                continue
            try:
                start, end = [ms(srt_time(t)) for t in lines[1].split(" --> ", 1)]
            except ValueError:
                continue
            rows.append((lines[0], start, end, " ".join(lines[2:]), None))
        if rows:
            return "srt", None, None, " ".join(x[3] for x in rows), rows, flags
    if "txt" in assets:
        return "txt", None, None, assets["txt"].read_text(encoding="utf-8-sig"), [], flags
    raise ValueError("No readable transcript")


def passages(rows, text):
    pending = []
    length = 0
    previous_text = None
    for ordinal, (_, start, end, line, _) in enumerate(rows):
        line = line.strip()
        if not line:
            continue
        if line == previous_text and pending:
            continue
        if pending and length + len(line) > 1100:
            yield window(pending)
            pending = pending[-2:] if len(pending) > 3 else []
            length = sum(len(row[3]) for row in pending)
        pending.append((ordinal, start, end, line))
        length += len(line)
        previous_text = line
    if pending:
        yield window(pending)
    if not rows or " ".join(text.split()) != " ".join(" ".join(x[3] for x in rows).split()):
        if not text.strip():
            return
        words = text.split()
        for i in range(0, len(words), 150):
            yield (None, None, None, None, " ".join(words[i:i+175]))


def window(rows):
    start, end = rows[0][1], rows[-1][2]
    valid = all(a is not None and b is not None and 0 <= a < b for _, a, b, _ in rows)
    ordered = valid and all(a[1] <= b[1] and a[2] <= b[2] for a, b in zip(rows, rows[1:]))
    return rows[0][0], rows[-1][0], start if ordered else None, end if ordered else None, " ".join(x[3] for x in rows)


def update_recording(db, root, key, rid, sources):
    vals = identity(key)
    db.execute("""
        INSERT INTO recording(id,thread,sender,stamp_local,zone,stamp_utc) VALUES(?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET present=1,thread=excluded.thread,sender=excluded.sender,
        stamp_local=excluded.stamp_local,zone=excluded.zone,stamp_utc=excluded.stamp_utc
    """, (rid, *vals))
    old = {row["kind"]: row for row in db.execute("SELECT * FROM asset WHERE recording_id=?", (rid,))}
    current = {}
    for kind, source in sources.items():
        stat = source.stat()
        rel = source.relative_to(root).as_posix()
        prior = old.get(kind)
        unchanged = prior and (prior["path"], prior["bytes"], prior["mtime_ns"]) == (rel, stat.st_size, stat.st_mtime_ns)
        checksum = prior["sha256"] if unchanged else (None if kind == "video" else digest(source))
        if kind == "video" and not unchanged:
            db.execute("UPDATE recording SET duration_ms=NULL WHERE id=?", (rid,))
            db.execute("DELETE FROM stage WHERE recording_id=? AND name='media'", (rid,))
        db.execute("""
            INSERT INTO asset(recording_id,kind,path,bytes,mtime_ns,sha256) VALUES(?,?,?,?,?,?)
            ON CONFLICT(recording_id,kind) DO UPDATE SET path=excluded.path,bytes=excluded.bytes,
            mtime_ns=excluded.mtime_ns,sha256=excluded.sha256
        """, (rid, kind, rel, stat.st_size, stat.st_mtime_ns, checksum))
        current[kind] = checksum
    for kind in old.keys() - sources.keys():
        db.execute("DELETE FROM asset WHERE recording_id=? AND kind=?", (rid, kind))
        if kind == "video":
            db.execute("UPDATE recording SET duration_ms=NULL WHERE id=?", (rid,))
            db.execute("DELETE FROM stage WHERE recording_id=? AND name='media'", (rid,))
    key_bytes = json.dumps([FTS_REVISION, sorted((k, h) for k, h in current.items() if k != "video")]).encode()
    version = sha256(rid.encode() + key_bytes).hexdigest()
    if db.execute("SELECT 1 FROM transcript WHERE id=?", (version,)).fetchone():
        db.execute("UPDATE recording SET active_version=? WHERE id=?", (version, rid))
        mark(db, rid, "fts", FTS_REVISION, version)
        return False
    fmt, model, lang, text, rows, flags = read_transcript(sources)
    if any(a is None or b is None or a < 0 or b <= a for _, a, b, _, _ in rows):
        flags.append("invalid_segment_intervals")
    if any(a[1] is not None and b[1] is not None and b[1] < a[1] for a, b in zip(rows, rows[1:])):
        flags.append("out_of_order_segments")
    if any(a[3].strip() and a[3].strip() == b[3].strip() == c[3].strip()
           for a, b, c in zip(rows, rows[1:], rows[2:])):
        flags.append("repeated_segments")
    db.execute("INSERT INTO transcript VALUES(?,?,?,?,?,?,?)", (version, rid, fmt, model, lang, current[fmt], text))
    db.executemany("""
        INSERT INTO segment(version,ordinal,source_id,start_ms,end_ms,text,words) VALUES (?,?,?,?,?,?,?)
    """, ((version, i, *row) for i, row in enumerate(rows)))
    db.executemany("""
        INSERT INTO passage(version,first_ordinal,last_ordinal,start_ms,end_ms,text) VALUES (?,?,?,?,?,?)
    """, ((version, *row) for row in passages(rows, text)))
    db.execute("UPDATE recording SET active_version=?, flags=? WHERE id=?", (version, json.dumps(flags), rid))
    mark(db, rid, "fts", FTS_REVISION, version)
    return True


def register(db, root):
    """Remember the archive's folder, once. Returns the folder and the recordings found in it."""
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"There is no folder at {root}")
    groups = discover(root)
    if not groups:
        raise ValueError(f"No .mp4 recordings or transcripts were found in {root}")
    prior = db.execute("SELECT value FROM settings WHERE key='source_root'").fetchone()
    if prior and Path(prior["value"]) != root:
        raise ValueError(f"This archive reads {prior['value']}. Keep each folder in an archive of its own: set "
                         "CONVERSATION_ARCHIVE_DATA to another data folder first")
    with db:
        db.execute("INSERT OR IGNORE INTO settings VALUES('source_root',?)", (str(root),))
    return root, groups


def ingest(db, root, announce):
    root, groups = register(db, root)
    aliases = canonical_groups(groups, indexed(db))
    counts = Counter()
    seen = set()
    for i, (key, assets) in enumerate(sorted(groups.items()), 1):
        if key in aliases:
            continue
        rid = recording_id(key)
        seen.add(rid)
        untranscribed = set(assets) == {"video"}
        try:
            with db:
                changed = update_recording(db, root, key, rid, assets)
            counts["indexed" if changed else "unchanged"] += 1
        except (OSError, ValueError, sqlite3.IntegrityError) as error:
            with db:
                db.execute("""
                    INSERT INTO recording(id,thread,sender,stamp_local,zone,stamp_utc) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET present=1,active_version=NULL
                """, (rid, *identity(key)))
                if untranscribed:
                    mark(db, rid, "fts", FTS_REVISION, "", "waiting", "No transcript yet")
                else:
                    mark(db, rid, "fts", FTS_REVISION, "", "failed", str(error))
            counts["without_transcript" if untranscribed else "failed"] += 1
        if i % 500 == 0:
            announce(f"Scanned {i:,}/{len(groups):,} source sets")
    with db:
        db.execute("CREATE TEMP TABLE IF NOT EXISTS seen_recording(id TEXT PRIMARY KEY)")
        db.execute("DELETE FROM seen_recording")
        db.executemany("INSERT INTO seen_recording VALUES(?)", ((rid,) for rid in seen))
        db.execute("UPDATE recording SET present=0 WHERE id NOT IN (SELECT id FROM seen_recording)")
        db.execute("DELETE FROM recording_alias")
        db.executemany("INSERT INTO recording_alias VALUES (?,?)",
                       ((key, recording_id(target)) for key, target in aliases.items()))
    participants.refresh(db)  # New senders and conversations are recognized at once.
    return {"source_sets": len(groups), "byte_duplicates": len(aliases), "unsupported_files": unsupported(root), **counts}


def media_probe(row, root):
    source = (root / row["path"]).resolve(strict=True)
    if not source.is_relative_to(root):
        raise ValueError("Media path leaves source root")
    before = source.stat()
    meta = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(source)
    ], text=True, timeout=20).strip()
    signature = row["sha256"] or digest(source)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (row["bytes"], row["mtime_ns"]) or before != after:
        # Equality of stat_result may include access time after hashing.
        if (after.st_size, after.st_mtime_ns) != (row["bytes"], row["mtime_ns"]):
            raise ValueError("Source changed; rerun ingest")
    return round(float(meta)*1000), signature


def verify_media(db, root, announce, *, limit=None):
    query = """
        SELECT a.*,r.active_version FROM asset a JOIN recording r ON a.recording_id=r.id
        WHERE r.present=1 AND a.kind='video' AND r.active_version IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM stage WHERE recording_id=r.id AND name='media'
            AND revision='ffprobe-sha256-v1' AND input_key=r.active_version AND status='complete'
        ) ORDER BY r.thread,r.stamp_local
    """
    rows = db.execute(query + (" LIMIT ?" if limit else ""), (limit,) if limit else ()).fetchall()

    def probe(row):
        try:
            return media_probe(row, root)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return error

    counts = Counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, (row, result) in enumerate(zip(rows, pool.map(probe, rows)), 1):
            rid, version = row["recording_id"], row["active_version"]
            with db:
                if isinstance(result, Exception):
                    mark(db, rid, "media", "ffprobe-sha256-v1", version, "failed", str(result))
                    counts["failed"] += 1
                else:
                    duration, signature = result
                    current = db.execute("""
                        SELECT 1 FROM asset a JOIN recording r ON r.id=a.recording_id
                        WHERE a.recording_id=? AND a.kind='video' AND a.mtime_ns=? AND r.active_version=?
                    """, (rid, row["mtime_ns"], version)).fetchone()
                    if current:
                        db.execute("UPDATE asset SET sha256=? WHERE recording_id=? AND kind='video'", (signature, rid))
                        db.execute("UPDATE recording SET duration_ms=? WHERE id=?", (duration, rid))
                        mark(db, rid, "media", "ffprobe-sha256-v1", version)
                        counts["verified"] += 1
            if i % 500 == 0:
                announce(f"Verified media {i:,}/{len(rows):,}")
    return dict(counts)
