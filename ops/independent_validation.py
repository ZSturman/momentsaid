"""Reproduce the life-timeline checks without a model server or database writes."""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import replace
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

from conversation_archive import db as archive_db
from conversation_archive import evaluate, extract, verify
from conversation_archive.planner import make_plan
from conversation_archive.query import answer, related_claims, retrieve

PRIVATE = Path(__file__).resolve().parents[1] / "docs" / "private"


def connect_readonly(path):
    db = sqlite3.connect(path.expanduser().resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def baseline(db, mp4_sample):
    functional = evaluate.evaluate(
        db, json.loads((archive_db.DATA / "eval-cases.json").read_text())
    )
    demo = evaluate.demonstration(db)
    return {
        "archive": archive_db.status(db),
        "extraction": extract.progress(db),
        "claims_by_thread_and_method": [
            dict(row) for row in db.execute("""
                SELECT r.thread, c.revision, c.method, count(*) AS claims
                FROM active_claim c JOIN recording r ON r.id = c.recording_id
                GROUP BY r.thread, c.revision, c.method
            """)
        ],
        "functional": {key: functional[key] for key in ("passed", "total")},
        "demo": {key: demo[key] for key in ("questions", "status_counts", "citations_verified")},
        "source_verification": verify.verify(
            db, mp4_sample=mp4_sample, announce=lambda message: print(message, file=sys.stderr)
        ),
    }


def check_index(db, path):
    index = json.loads(path.read_text())
    root = Path(archive_db.setting(db, "source_root"))

    @lru_cache(maxsize=None)
    def original(relative_path):
        return json.loads((root / relative_path).read_bytes())["segments"]

    roles, senders, threads, confidence = Counter(), Counter(), Counter(), Counter()
    recordings = set()
    checks = 0
    for event in index["events"]:
        confidence[event["confidence"]] += 1
        for source in event["sources"]:
            rid = source["recording_id"]
            row = db.execute("""
                SELECT r.*, a.path FROM recording r JOIN asset a ON a.recording_id = r.id
                WHERE r.id = ? AND a.kind = 'json'
            """, (rid,)).fetchone()
            first, last = source["first_ordinal"], source["last_ordinal"]
            rows = db.execute("""
                SELECT * FROM segment WHERE version = ? AND ordinal BETWEEN ? AND ?
                ORDER BY ordinal
            """, (source["transcript_version"], first, last)).fetchall()
            if (
                row is None or row["active_version"] != source["transcript_version"]
                or row["path"] != source["transcript_path"] or row["sender"] != source["speaker"]
                or row["stamp_local"] != source["recorded_at_local"] or row["zone"] != source["zone"]
                or row["thread"] != source["thread"]
                or hashlib.sha256(str(Path(row["path"]).with_suffix("")).encode()).hexdigest()[:24] != rid
                or [segment["ordinal"] for segment in rows] != list(range(first, last + 1))
                or rows[0]["id"] != source["first_segment_id"] or rows[-1]["id"] != source["last_segment_id"]
            ):
                raise ValueError(f"{event['id']} has a stale recording or segment reference")
            raw = original(row["path"])[first:last + 1]
            for segment, item in zip(rows, raw, strict=True):
                expected = (item["text"], str(item["id"]), round(item["start"] * 1000), round(item["end"] * 1000))
                stored = tuple(segment[col] for col in ("text", "source_id", "start_ms", "end_ms"))
                if expected != stored:
                    raise ValueError(f"{event['id']} differs from its raw source at segment {segment['ordinal']}")
                checks += 1
            start, end = rows[0]["start_ms"], rows[-1]["end_ms"]
            expected_bounds = (start, end) if 0 <= start < end <= row["duration_ms"] else (None, None)
            if (source["start_ms"], source["end_ms"]) != expected_bounds:
                raise ValueError(f"{event['id']} has incorrect playback bounds")
            roles[source["relationship_to_event"]] += 1
            senders[row["sender"]] += 1
            threads[row["thread"]] += 1
            recordings.add(rid)
    return {
        "events": len(index["events"]), "confidence": confidence, "sources": sum(roles.values()),
        "recordings": len(recordings), "segment_comparisons": checks,
        "roles": roles, "senders": senders, "threads": threads,
    }


def spans(db, hits):
    for hit in hits:
        if hit.get("passage_id") is not None:
            row = db.execute("SELECT first_ordinal, last_ordinal FROM passage WHERE id = ?", (hit["passage_id"],)).fetchone()
            if row is not None and row[0] is not None:
                yield (hit["recording_id"], row[0], row[1])
                continue
        first = hit.get("segment_id")
        last = hit.get("segment_end_id") or first
        if first is not None:
            row = db.execute("SELECT f.ordinal, l.ordinal FROM segment f, segment l WHERE f.id = ? AND l.id = ?", (first, last)).fetchone()
            if row is not None:
                yield (hit["recording_id"], row[0], row[1])
                continue
        yield (hit["recording_id"], None, None)


def scores(candidates, gold):
    exact, recording = None, None
    for rank, (rid, start, end) in enumerate(candidates, start=1):
        for anchor in gold:
            if rid != anchor["recording_id"]:
                continue
            if recording is None:
                recording = rank
            if exact is None and start is not None and start <= anchor["last_ordinal"] and end >= anchor["first_ordinal"]:
                exact = rank
    return {"span_rank": exact, "recording_rank": recording}


def overlapping_claims(db, anchors):
    claims = {}
    for anchor in anchors:
        for row in db.execute("""
            SELECT c.id, c.speaker, c.subject, c.description, c.quote, c.modality, c.confidence,
                   c.start_ms, c.end_ms, e.earliest, e.latest, e.relation, c.recording_id,
                   f.ordinal AS first_ordinal, l.ordinal AS last_ordinal
            FROM active_claim c JOIN segment f ON f.id = c.segment_id
            JOIN segment l ON l.id = coalesce(c.segment_end_id, c.segment_id)
            LEFT JOIN temporal_extent e ON e.id = c.event_time
            WHERE c.recording_id = ? AND f.ordinal <= ? AND l.ordinal >= ?
            ORDER BY c.start_ms, c.id
        """, (anchor["recording_id"], anchor["last_ordinal"], anchor["first_ordinal"])):
            claims[row["id"]] = dict(row)
    return list(claims.values())


def retrieval(db, path, k):
    cases = json.loads(path.read_text())
    totals = Counter()
    output = []
    for case in cases:
        plan = make_plan(case["question"])
        result = answer(db, plan, limit=k)
        structured = (result["structured"] or {}).get("evidence", [])[:k]
        lexical, _ = retrieve(db, replace(plan, methods=["full_text"]), k)
        semantic, _ = retrieve(db, replace(plan, methods=["semantic"]), k)
        edited, _ = retrieve(db, replace(
            plan, speaker=None, thread=None, start=None, end=None, time_axis="recording",
            match=case["discovery_fts"], methods=["full_text"],
        ), k)
        methods = {
            "structured": structured,
            "claim_fts": related_claims(db, plan, k),
            "lexical": lexical,
            "semantic": semantic,
            "hybrid": result["evidence"][:k],
            "focused_fts": edited,
        }
        results = {name: scores(spans(db, hits), case["gold"]) for name, hits in methods.items()}
        for name, score in results.items():
            totals[name] += score["span_rank"] is not None
        output.append({
            "id": case["id"], "event": case["event"], "question": case["question"],
            "intent": plan.intent, "status": result["status"], "answer": result["answer"],
            "filters": result["explanation"]["resolved_entities"],
            "time": result["explanation"]["temporal_constraints"],
            "ranks": results, "overlapping_claims": overlapping_claims(db, case["gold"]),
            "top": {
                name: [{key: hit.get(key) for key in (
                    "recording_id", "segment_id", "start_ms", "speaker", "subject", "description", "quote"
                )} for hit in hits[:3]]
                for name, hits in methods.items()
            },
        })
    return {"questions": len(cases), "k": k, "span_hits": dict(totals), "results": output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("baseline", "evidence", "retrieval"))
    parser.add_argument("--db", type=Path, default=archive_db.DATA / "archive.sqlite")
    parser.add_argument("--input", type=Path, help="Override the private evidence or case file")
    parser.add_argument("--mp4-sample", type=int, default=0)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--output", type=Path, help="Write JSON to a new private file")
    args = parser.parse_args()
    if args.top < 1 or args.mp4_sample < 0:
        parser.error("--top must be positive and --mp4-sample cannot be negative")
    with closing(connect_readonly(args.db)) as db:
        if args.check == "baseline":
            results = baseline(db, args.mp4_sample)
        elif args.check == "evidence":
            results = check_index(db, args.input or PRIVATE / "timeline-evidence.json")
        else:
            results = retrieval(db, args.input or PRIVATE / "timeline-retrieval-cases.json", args.top)
    content = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        db_path = args.db.expanduser().resolve()
        target = args.output.expanduser().resolve()
        if target == db_path or target.is_relative_to(Path(archive_db.DATA, "backups")):
            parser.error("choose a new output file outside the archive database and backups")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(content)
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
