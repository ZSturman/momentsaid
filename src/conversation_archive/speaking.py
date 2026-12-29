"""Speaking style (optional): pauses, pace and loudness for each recording, using the `speech_style` package.

Audio is decoded from the original video, which is only read. Words come from the transcript already in the archive;
nothing is transcribed again. Measurements and estimates are stored in separate columns and never mixed.
"""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
import json
import time

from speech_style.audio import MIN_PAUSE_SECONDS, PAUSE_THRESHOLD, measure
from speech_style.style import FLAGS, LIMITATIONS, METRICS, UNRELIABLE_PACE, UNRELIABLE_PAUSES, speaking_style

from .db import mark, setting, stamp_part
from .planner import make_plan, scope

REVISION = f"speaking-v1{PAUSE_THRESHOLD:.0f}dB-{MIN_PAUSE_SECONDS}s"
COLUMNS = ("duration_ms", "rms_dbfs", "active_rms_dbfs", "noise_floor_dbfs", "quiet_ms", "inner_quiet_ms", "pause_count",
           "longest_pause_ms")
MIN_GROUP = 5  # Recordings needed before a typical value is shown.


def waiting(db, limit=None):
    return db.execute("""
        SELECT r.id,r.active_version,a.path,t.language FROM eligible_recording r
        JOIN asset a ON a.recording_id=r.id AND a.kind='video' JOIN transcript t ON t.id=r.active_version
        WHERE NOT EXISTS (SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='speaking' AND s.revision=?
            AND s.input_key=r.active_version AND s.status='complete')
        ORDER BY r.stamp_local,r.id LIMIT ?""", (REVISION, -1 if limit is None else limit)).fetchall()


def run(db, announce, *, limit=None, workers=6):
    """Measure every recording not measured yet. Safe to stop and run again."""
    root = Path(setting(db, "source_root") or "")
    if not root.is_absolute():
        raise ValueError('No recordings have been added yet. In Terminal, run: conversation-archive ingest "/path/to/your/folder"')
    root = root.resolve()
    if limit is not None and limit <= 0 or workers <= 0:
        raise ValueError("Limit and workers must be positive")
    with db:
        db.execute("INSERT INTO settings VALUES('speaking_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (REVISION,))
    rows = waiting(db, limit)

    def audio(row):
        try:
            path = (root / row["path"]).resolve()
            if not path.is_relative_to(root):
                raise ValueError("Media path leaves source root")
            return measure(path)
        except (OSError, ValueError, EOFError) as error:
            return error

    counts, begin = Counter(), time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(rows), workers * 8):  # Small batches keep memory flat and progress saved.
            batch = rows[start:start + workers * 8]
            for row, result in zip(batch, pool.map(audio, batch)):
                with db:
                    if isinstance(result, Exception):
                        mark(db, row["id"], "speaking", REVISION, row["active_version"], "failed", str(result))
                        counts["failed"] += 1
                        continue
                    store(db, row, result)
                    counts["measured"] += 1
            if (start // (workers * 8)) % 10 == 9:
                announce(f"Speaking style: {counts['measured']:,} of {len(rows):,} recordings measured")
    return {"revision": REVISION, "selected": len(rows), "measured": counts["measured"], "failed": counts["failed"],
            "elapsed_s": round(time.time() - begin, 1)}


def store(db, row, audio):
    lines = [r[0] for r in db.execute("SELECT text FROM segment WHERE version=? ORDER BY ordinal", (row["active_version"],))]
    if not lines:
        text = db.execute("SELECT text FROM transcript WHERE id=?", (row["active_version"],)).fetchone()[0]
        lines = text.splitlines()
    style = speaking_style(audio, lines, language=row["language"])
    m, e = style["measured"], style["estimated"]
    db.execute(f"""INSERT OR REPLACE INTO speaking_style(recording_id,version,revision,{','.join(COLUMNS)},pauses,words,
        fillers,wpm_overall,wpm_speaking,flags) VALUES ({','.join('?' * (10 + len(COLUMNS) - 1))})""",
               (row["id"], row["active_version"], REVISION, *(m[c] for c in COLUMNS), json.dumps(m["pauses"]), e["words"],
                json.dumps(e["fillers"]) if e["fillers"] is not None else None, e["wpm_overall"], e["wpm_speaking"],
                json.dumps(style["flags"])))
    mark(db, row["id"], "speaking", REVISION, row["active_version"])


def definitions():
    return {"metrics": {name: {"basis": basis, "meaning": text} for name, (basis, text) in METRICS.items()},
            "limitations": LIMITATIONS,
            "settings": {"pause_threshold_dbfs": PAUSE_THRESHOLD, "minimum_pause_seconds": MIN_PAUSE_SECONDS}}


def detail(db, rid):
    """One recording's speaking style for the viewer, or None when it has not been measured."""
    row = db.execute("SELECT * FROM active_speaking_style WHERE recording_id=?", (rid,)).fetchone()
    if not row:
        return None
    pauses = json.loads(row["pauses"])
    longest = sorted(sorted(pauses, key=lambda p: p[0] - p[1])[:5])
    return {"measured": {**{c: row[c] for c in COLUMNS}, "longest_pauses": longest},
            "estimated": {"words": row["words"], "wpm_overall": row["wpm_overall"], "wpm_speaking": row["wpm_speaking"],
                          "fillers": json.loads(row["fillers"]) if row["fillers"] else None},
            "flags": [{"flag": f, "meaning": FLAGS[f]} for f in json.loads(row["flags"])], **definitions()}


def progress(db):
    measured = db.execute("SELECT count(*) FROM active_speaking_style").fetchone()[0]
    with_video = db.execute("""SELECT count(*) FROM eligible_recording r JOIN asset a ON a.recording_id=r.id AND a.kind='video'
        WHERE r.active_version IS NOT NULL""").fetchone()[0]
    failed = db.execute("""SELECT count(*) FROM stage s JOIN eligible_recording r ON r.id=s.recording_id AND s.input_key=r.active_version
        WHERE s.name='speaking' AND s.status='failed' AND s.revision=?""", (REVISION,)).fetchone()[0]
    return {"revision": REVISION, "measured": measured, "recordings_with_video": with_video, "failed": failed}


def typical(rows):
    """Medians over the recordings whose numbers can be trusted, with how many that was."""
    pace = [r["wpm_speaking"] for r in rows if r["wpm_speaking"] and not r["marks"] & UNRELIABLE_PACE]
    steady = [r for r in rows if not r["marks"] & UNRELIABLE_PAUSES]
    per_minute = [r["pause_count"] * 60_000 / r["duration_ms"] for r in steady]
    share = [r["inner_quiet_ms"] / r["duration_ms"] for r in steady]
    loud = [r["active_rms_dbfs"] for r in rows if r["active_rms_dbfs"] is not None]
    middle = lambda values, digits: round(median(values), digits) if len(values) >= MIN_GROUP else None
    return {"recordings": len(rows), "pace_recordings": len(pace), "pause_recordings": len(steady),
            "wpm_speaking": middle(pace, 0), "pauses_per_minute": middle(per_minute, 1),
            "pause_share": middle(share, 3), "active_rms_dbfs": middle(loud, 1)}


def summary(db, params):
    """Typical speaking style per person and year."""
    plan = make_plan("", speaker=params.get("speaker"), thread=params.get("thread"), start=params.get("start"),
                     end=params.get("end"))
    where, args = scope(plan)
    people, flags = defaultdict(lambda: defaultdict(list)), Counter()
    for row in db.execute(f"""SELECT s.* FROM active_speaking_style s JOIN recording r ON r.id=s.recording_id
            WHERE {where}""", args):
        marks = set(json.loads(row["flags"]))
        flags.update(marks)
        people[row["sender"]][stamp_part(row["stamp_local"], 4)].append({**dict(row), "marks": marks})
    return {"progress": progress(db),
            "people": [{"name": name, **typical([r for rows in years.values() for r in rows]),
                        "by_year": [{"year": year, **typical(rows)} for year, rows in sorted(years.items())]}
                       for name, years in sorted(people.items(), key=lambda kv: -sum(map(len, kv[1].values())))],
            "flags": [{"flag": f, "meaning": FLAGS[f], "recordings": n} for f, n in flags.most_common()],
            "count_definition": f"Values are medians over recordings. Pace leaves out recordings marked "
                                f"{', '.join(sorted(UNRELIABLE_PACE)).replace('_', ' ')}; pauses leave out those marked "
                                f"{', '.join(sorted(UNRELIABLE_PAUSES)).replace('_', ' ')}. Groups under {MIN_GROUP} recordings show no value.",
            **definitions()}
