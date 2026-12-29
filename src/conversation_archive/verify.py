"""Independent integrity checks of the generated database against the original archive.

`conversation-archive verify` reads source files only. It recomputes identifiers, hashes, transcript timing flags,
date conversions, and search round trips, then reports measured counts rather than stored claims.
"""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import random
import re

from .ingest import NAME, digest, discover, zone_offset
from .pipeline import PLACES, source_root
from .query import make_plan, retrieve



def source_flags(path):
    doc = json.loads(path.read_bytes())
    rows = [(x.get("start"), x.get("end"), x.get("text", "")) for x in doc["segments"]]

    def ms(value):
        return round(float(value) * 1000) if isinstance(value, (int, float)) else None

    rows = [(ms(a), ms(b), text) for a, b, text in rows]
    flags = set()
    if any(a is None or b is None or a < 0 or b <= a for a, b, _ in rows):
        flags.add("invalid_segment_intervals")
    if any(x[0] is not None and y[0] is not None and y[0] < x[0] for x, y in zip(rows, rows[1:])):
        flags.add("out_of_order_segments")
    if any(a[2].strip() and a[2].strip() == b[2].strip() == c[2].strip() for a, b, c in zip(rows, rows[1:], rows[2:])):
        flags.add("repeated_segments")
    detail = {
        "zero_or_negative_length": sum(1 for a, b, _ in rows if a is not None and b is not None and b <= a),
        "negative_start": sum(1 for a, _, _ in rows if a is not None and a < 0),
        "missing_bounds": sum(1 for a, b, _ in rows if a is None or b is None),
    }
    return flags, detail, len(rows)


def verify(db, *, mp4_sample=40, query_sample=30, seed=20261120, announce=print):
    rng = random.Random(seed)
    root = source_root(db)
    report = {"source_root": str(root), "checked_at": datetime.now().isoformat(timespec="seconds")}
    recordings = db.execute("SELECT * FROM recording WHERE present=1").fetchall()
    assets = {}
    for row in db.execute("SELECT * FROM asset"):
        assets.setdefault(row["recording_id"], {})[row["kind"]] = row

    # 1. Identity: one canonical recording per basename, alternate formats grouped, stable IDs.
    announce("Checking identifiers and source paths")
    groups = discover(root)
    stems_in_db = {}
    id_mismatch, mixed_stems, missing_kinds = [], [], Counter()
    for rec in recordings:
        kinds = assets.get(rec["id"], {})
        stems = {str(Path(a["path"]).with_suffix("")) for a in kinds.values()}
        if len(stems) != 1:
            mixed_stems.append(rec["id"])
            continue
        stem = stems.pop()
        stems_in_db[stem] = rec["id"]
        if sha256(stem.encode()).hexdigest()[:24] != rec["id"]:
            id_mismatch.append(rec["id"])
        for kind in ("video", "json", "srt", "txt"):
            if kind not in kinds:
                missing_kinds[kind] += 1
    report["identity"] = {
        "recordings": len(recordings), "source_basenames": len(groups),
        "basenames_without_recording": sorted(set(groups) - set(stems_in_db))[:20],
        "recordings_without_basename": sorted(set(stems_in_db) - set(groups))[:20],
        "id_not_derived_from_basename": len(id_mismatch), "recordings_mixing_basenames": len(mixed_stems),
        "missing_asset_kinds": dict(missing_kinds),
        "asset_files": sum(len(v) for v in assets.values()),
        "distinct_ids": len({r["id"] for r in recordings}),
    }

    # 2. Paths, sizes, modification times, and checksums.
    announce("Re-hashing transcript files")
    path_problems, text_hash_mismatch, text_hashed = [], 0, 0
    for rec_assets in assets.values():
        for kind, asset in rec_assets.items():
            path = root / asset["path"]
            if not path.is_file():
                path_problems.append({"path": asset["path"], "problem": "missing"})
                continue
            stat = path.stat()
            if (stat.st_size, stat.st_mtime_ns) != (asset["bytes"], asset["mtime_ns"]):
                path_problems.append({"path": asset["path"], "problem": "size or mtime changed"})
            if kind != "video":
                text_hashed += 1
                if digest(path) != asset["sha256"]:
                    text_hash_mismatch += 1
    videos = [a for rec_assets in assets.values() for k, a in rec_assets.items() if k == "video"]
    sample = rng.sample(videos, min(mp4_sample, len(videos))) if mp4_sample else []
    announce(f"Re-hashing {len(sample)} sampled MP4 files")
    video_mismatch = sum(1 for a in sample if digest(root / a["path"]) != a["sha256"])
    report["sources"] = {
        "path_problems": len(path_problems), "path_problem_examples": path_problems[:10],
        "transcript_files_rehashed": text_hashed, "transcript_hash_mismatches": text_hash_mismatch,
        "mp4_with_stored_sha256": sum(1 for a in videos if a["sha256"]),
        "mp4_rehashed_sample": len(sample), "mp4_hash_mismatches_in_sample": video_mismatch,
    }

    # 3. Transcript timing flags recomputed from source JSON, and playback bounds.
    announce("Recomputing transcript timing flags from source JSON")
    flag_counts, stored_counts, disagreements = Counter(), Counter(), []
    segment_detail = Counter()
    segments_total = 0
    for rec in recordings:
        json_asset = assets.get(rec["id"], {}).get("json")
        if not json_asset:
            continue
        flags, detail, count = source_flags(root / json_asset["path"])
        segments_total += count
        segment_detail.update(detail)
        stored = set(json.loads(rec["flags"]))
        flag_counts.update(flags)
        stored_counts.update(stored)
        if flags != stored & {"invalid_segment_intervals", "out_of_order_segments", "repeated_segments"}:
            disagreements.append(rec["id"])
    beyond = db.execute("""
        SELECT count(*) AS segments,count(DISTINCT r.id) AS recordings FROM segment s
        JOIN recording r ON r.active_version=s.version
        WHERE s.end_ms IS NOT NULL AND r.duration_ms IS NOT NULL AND s.end_ms > r.duration_ms + 150
    """).fetchone()
    report["transcripts"] = {
        "segments_in_source_json": segments_total,
        "segments_in_database": db.execute("SELECT count(*) FROM segment s JOIN recording r ON r.active_version=s.version").fetchone()[0],
        "recomputed_flag_counts": dict(flag_counts), "stored_flag_counts": dict(stored_counts),
        "recordings_where_flags_disagree": len(disagreements), "segment_issue_counts": dict(segment_detail),
        "segments_ending_over_150ms_past_video": dict(beyond),
        "durations_recorded": db.execute("SELECT count(*) FROM recording WHERE present=1 AND duration_ms IS NOT NULL").fetchone()[0],
    }

    # 4. Dates: filename clock, declared zone, and UTC conversion.
    announce("Checking recording dates")
    utc_errors, zone_mismatch, unparsed = 0, [], 0
    for rec in recordings:
        if not rec["stamp_local"]:
            unparsed += 1
            continue
        local = datetime.fromisoformat(rec["stamp_local"])
        offset = zone_offset(rec["zone"])
        expected = None if offset is None else local.replace(tzinfo=timezone(offset)).astimezone(timezone.utc).isoformat()
        if expected != rec["stamp_utc"]:
            utc_errors += 1
        place = PLACES.get(rec["zone"])
        actual_zone = local.replace(tzinfo=ZoneInfo(place)).tzname() if place else rec["zone"]
        if actual_zone != rec["zone"]:
            zone_mismatch.append({"recording": rec["id"], "local": rec["stamp_local"], "declared": rec["zone"],
                                  "daylight_saving_rules": actual_zone})
    report["dates"] = {
        "with_filename_timestamp": len(recordings) - unparsed, "without_timestamp": unparsed,
        "utc_conversion_errors": utc_errors,
        "declared_zone_differs_from_daylight_saving_rules": len(zone_mismatch), "zone_examples": zone_mismatch[:5],
        "basis": sorted({r["stamp_basis"] for r in recordings}),
    }

    # 5. Index coverage.
    announce("Measuring index coverage")
    semantic_revision = db.execute("SELECT value FROM settings WHERE key='semantic_revision'").fetchone()
    coverage = db.execute("""
        SELECT count(*) AS passages, sum(p.first_ordinal IS NULL) AS untimed_text_windows,
               count(DISTINCT p.version) AS versions,
               sum(EXISTS(SELECT 1 FROM embedding e WHERE e.passage_id=p.id AND e.revision=?)) AS embedded
        FROM passage p JOIN recording r ON r.active_version=p.version AND r.present=1
    """, (semantic_revision[0] if semantic_revision else "",)).fetchone()
    uncovered = db.execute("""
        SELECT count(*) FROM segment s JOIN recording r ON r.active_version=s.version
        WHERE trim(s.text)<>'' AND NOT EXISTS (SELECT 1 FROM passage p WHERE p.version=s.version
            AND s.ordinal BETWEEN p.first_ordinal AND p.last_ordinal)
    """).fetchone()[0]
    report["indexes"] = {
        **dict(coverage), "fts_rows": db.execute("SELECT count(*) FROM passage_fts").fetchone()[0],
        "nonempty_segments_outside_any_timed_passage": uncovered,
        "recordings_with_untimed_windows": db.execute(
            "SELECT count(DISTINCT version) FROM passage WHERE first_ordinal IS NULL").fetchone()[0],
        "embedding_revision": semantic_revision[0] if semantic_revision else None,
        "granularity": "passages of about 1,100 characters (two-segment overlap); embeddings are per passage",
    }

    # 6. Retrieval round trips with random transcript phrases.
    announce("Running retrieval round trips")
    lines = db.execute("""
        SELECT s.id,s.text,r.id AS recording_id FROM segment s JOIN recording r ON r.active_version=s.version
        WHERE length(s.text) > 60 ORDER BY s.id
    """).fetchall()
    exact_hits = semantic_hits = 0
    examples = []
    for line in rng.sample(lines, min(query_sample, len(lines))):
        words = re.findall(r"[^\W_]+", line["text"])
        phrase = " ".join(words[2:12])
        plan = make_plan(phrase, exact=True)
        found, _ = retrieve(db, plan, 12)
        exact = any(item["recording_id"] == line["recording_id"] for item in found)
        exact_hits += exact
        plan = make_plan(phrase)
        plan.methods = ["semantic"]
        plan.match = ""
        found, _ = retrieve(db, plan, 10)
        semantic = any(item["recording_id"] == line["recording_id"] for item in found)
        semantic_hits += semantic
        if len(examples) < 5:
            examples.append({"phrase": phrase, "exact_found": exact, "semantic_top10": semantic})
    report["retrieval"] = {"sampled_phrases": query_sample, "exact_phrase_found_source": exact_hits,
                           "semantic_only_source_in_top10": semantic_hits, "examples": examples}
    report["sqlite"] = {"quick_check": db.execute("PRAGMA quick_check").fetchone()[0],
                        "foreign_key_violations": len(db.execute("PRAGMA foreign_key_check").fetchall())}
    return report
