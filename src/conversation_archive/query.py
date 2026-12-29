from dataclasses import asdict
import json
import re
import time

from .db import coverage
from .planner import WORD, Plan, make_plan, scope, stop_words  # noqa: F401  (re-exported for callers)
from .semantic import semantic_rank
from .topics import TAXONOMY


def retrieval_coverage(db, plan):
    where, params = scope(plan, dates=plan.time_axis != "event")
    row = db.execute(f"""
        SELECT count(*) AS recordings,
               coalesce(sum(active_version IS NOT NULL),0) AS fts,
               coalesce(sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id
                   AND s.name='semantic' AND s.status='complete' AND s.input_key=r.active_version
                   AND s.revision=(SELECT value FROM settings WHERE key='semantic_revision'))),0) AS semantic,
               coalesce(sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id
                   AND s.name='extraction' AND s.status='complete' AND s.input_key=r.active_version
                   AND s.revision=(SELECT value FROM settings WHERE key='extraction_revision'))),0) AS extraction,
               coalesce(sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id
                   AND s.name='rules' AND s.status='complete' AND s.input_key=r.active_version
                   AND s.revision=(SELECT value FROM settings WHERE key='rules_revision'))),0) AS rules
        FROM recording r WHERE {where}
    """, params).fetchone()
    return {"archive": coverage(db), "scope": dict(row)}


def exclusion_filter(db):
    """Extra passage conditions for person and topic exclusions, which reach beyond the sender."""
    people = [row[0] for row in db.execute("SELECT value FROM exclusion WHERE kind='person'")]
    topics = [row[0] for row in db.execute("SELECT value FROM exclusion WHERE kind='topic'")]
    conditions, params = [], []
    names = [" ".join(WORD.findall(name)) for name in people if WORD.findall(name)]
    if names:
        conditions.append("p.id NOT IN (SELECT rowid FROM passage_fts WHERE passage_fts MATCH ?)")
        params.append(" OR ".join(f'"{name}"' for name in names))
    if topics:
        marks = ",".join("?" for _ in topics)
        conditions.append(f"""NOT EXISTS (SELECT 1 FROM topic_mention m JOIN segment s ON s.id=m.first_segment
            WHERE m.version=p.version AND m.topic IN ({marks})
              AND (p.first_ordinal IS NULL OR s.ordinal BETWEEN p.first_ordinal AND p.last_ordinal))""")
        params.extend(topics)
    return (" AND " + " AND ".join(conditions)) if conditions else "", params


def rows_for_passages(db, ids):
    if not ids:
        return {}
    args = ",".join("?" for _ in ids)
    rows = db.execute(f"""
        SELECT p.*,r.id AS recording_id,r.thread,r.sender,r.stamp_local,r.stamp_utc,r.zone,
               r.stamp_basis,r.duration_ms,r.flags,a.path
        FROM passage p JOIN recording r ON p.version=r.active_version
        LEFT JOIN asset a ON a.recording_id=r.id AND a.kind='video' WHERE p.id IN ({args})
    """, ids).fetchall()
    return {row["id"]: row for row in rows}


def passage_evidence(db, row, match):
    words = set(WORD.findall(match.casefold())) - stop_words() - {"and", "or"}
    corrected = None
    if row["first_ordinal"] is None:
        start, end, quote, segment_id = None, None, row["text"], None
    else:
        segments = db.execute("""
            SELECT s.*,(SELECT text FROM transcript_correction k WHERE k.segment_id=s.id ORDER BY k.id DESC LIMIT 1)
                AS corrected
            FROM segment s WHERE s.version=? AND s.ordinal BETWEEN ? AND ? AND trim(s.text)<>'' ORDER BY s.ordinal
        """, (row["version"], row["first_ordinal"], row["last_ordinal"])).fetchall()
        chosen = max(segments, key=lambda s: (len(words.intersection(WORD.findall((s["corrected"] or s["text"]).casefold()))),
                                              len(s["text"].strip()) > 25))
        start, end, quote, segment_id = chosen["start_ms"], chosen["end_ms"], chosen["text"].strip(), chosen["id"]
        corrected = chosen["corrected"]
        if start is None or end is None or not 0 <= start < end or (row["duration_ms"] is not None and end > row["duration_ms"]):
            start, end = None, None
    return {"recording_id": row["recording_id"], "passage_id": row["id"], "segment_id": segment_id,
            "transcript_version": row["version"], "speaker": row["sender"], "thread": row["thread"],
            "date": row["stamp_local"], "zone": row["zone"], "timestamp_basis": row["stamp_basis"],
            "source_path": row["path"], "start_ms": start, "end_ms": end,
            "timing_status": "untimed" if start is None else ("bounds checked" if row["duration_ms"] is not None else "unverified bounds"),
            "quote": quote, "corrected_text": corrected, "context": row["text"],
            "transcript_flags": json.loads(row["flags"]), "evidence_type": "transcript text"}


def retrieval_plan(plan):
    """Transcript search for event-time questions looks at recordings made near the period, since people mostly
    describe current circumstances; the structured answer still filters by event time."""
    if plan.time_axis != "event" or not (plan.start or plan.end):
        return plan
    from dataclasses import replace
    from datetime import date, timedelta
    pad = timedelta(days=60)
    return replace(plan, time_axis="recording",
                   start=(date.fromisoformat(plan.start) - pad).isoformat() if plan.start else None,
                   end=(date.fromisoformat(plan.end) + pad).isoformat() if plan.end else None)


def retrieve(db, plan, limit):
    plan = retrieval_plan(plan)
    where, params = scope(plan, dates=plan.time_axis != "event")
    excluded, excluded_params = exclusion_filter(db)
    candidates = min(120, limit * 6)
    lexical = []
    if plan.match and "full_text" in plan.methods:
        expressions = [plan.match]
        if " OR " in plan.match:
            # Passages containing every content word rank first; any-word matches fill the remaining slots.
            expressions.insert(0, plan.match.replace(" OR ", " AND "))
        seen_ids = set()
        for expression in expressions:
            for row in db.execute(f"""
                SELECT p.id,bm25(passage_fts) AS score FROM passage_fts
                JOIN passage p ON p.id=passage_fts.rowid JOIN recording r ON r.active_version=p.version
                WHERE passage_fts MATCH ? AND {where}{excluded} ORDER BY score LIMIT ?
            """, (expression, *params, *excluded_params, candidates)).fetchall():
                if row["id"] not in seen_ids:
                    seen_ids.add(row["id"])
                    lexical.append(row)
        corrected = db.execute(f"""
            SELECT p.id,bm25(transcript_correction_fts) AS score FROM transcript_correction_fts
            JOIN transcript_correction k ON k.id=transcript_correction_fts.rowid JOIN segment s ON s.id=k.segment_id
            JOIN passage p ON p.version=s.version AND s.ordinal BETWEEN p.first_ordinal AND p.last_ordinal
            JOIN recording r ON r.active_version=p.version
            WHERE transcript_correction_fts MATCH ? AND {where}{excluded} ORDER BY score LIMIT 20
        """, (plan.match, *params, *excluded_params)).fetchall()
        corrected_ids = {row["id"] for row in corrected}
        lexical = list(corrected) + [row for row in lexical if row["id"] not in corrected_ids]
    semantic_text = " ".join(re.findall(r'"([^"]+)"', plan.match)) or plan.question
    semantic = []
    if "semantic" in plan.methods and semantic_text:
        semantic = semantic_rank(db, semantic_text, where + excluded, [*params, *excluded_params], candidates)
    rank = {}
    for source, pairs in [("lexical", [(r["id"], r["score"]) for r in lexical]), ("semantic", semantic)]:
        for index, (pid, score) in enumerate(pairs, 1):
            entry = rank.setdefault(pid, {"rank": 0})
            entry["rank"] += 1 / (25 + index)
            entry[source] = round(float(score), 4)
    pids = sorted(rank, key=lambda pid: (-rank[pid]["rank"], pid))
    rows = rows_for_passages(db, pids)
    output = []
    seen = {}
    for pid in pids:
        row = rows.get(pid)
        if not row:
            continue
        rid = row["recording_id"]
        if seen.get(rid, 0) >= 2:
            continue
        evidence = passage_evidence(db, row, plan.match)
        if evidence["segment_id"] is not None and any(old["segment_id"] == evidence["segment_id"] for old in output):
            continue
        seen[rid] = seen.get(rid, 0) + 1
        output.append({**evidence, **rank[pid]})
        if len(output) >= limit:
            break
    return output, {"lexical_candidates": len(lexical), "semantic_candidates": len(semantic)}


def related_claims(db, plan, limit=8):
    """Structured claims whose text matches the question, shown beside transcript search results."""
    if not plan.match:
        return []
    from .answers import claims, evidence
    where, params = scope(plan, dates=plan.time_axis == "recording")
    ids = [row[0] for row in db.execute(f"""
        SELECT c.id FROM claim_fts f JOIN claim c ON c.rowid=f.rowid
            JOIN extraction_run x ON x.revision=c.revision AND x.active=1 JOIN recording r ON r.id=c.recording_id
        WHERE claim_fts MATCH ? AND {where} ORDER BY bm25(claim_fts) LIMIT 60
    """, (plan.match, *params))]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = claims(db, plan, extra=f"c.id IN ({marks})", extra_params=ids, recorded=plan.time_axis == "recording",
                  order="c.confidence DESC,r.stamp_local")
    return [evidence(row) for row in rows[:limit]]


def explanation(plan, structured, diagnostics, coverage_info):
    structured = structured or {}
    return {
        "parsed_question": plan.question,
        "intent": plan.intent,
        "resolved_entities": {"people": plan.people, "subject": plan.subject, "speaker_filter": plan.speaker,
                              "thread": plan.thread,
                              "topics": [{"id": t, "label": TAXONOMY[t][0]} for t in plan.topics if t in TAXONOMY],
                              "activity": plan.activity},
        "temporal_constraints": {"axis": plan.time_axis, "window": [plan.start, plan.end],
                                 "event_window": [plan.event_start, plan.event_end], "known_by": plan.known_by},
        "notes": plan.notes,
        "search_methods": plan.methods,
        "full_text_expression": plan.match,
        "candidates": {**diagnostics, "structured_evidence": len(structured.get("evidence", [])),
                       "excluded": len(structured.get("excluded", []))},
        "excluded_examples": structured.get("excluded", [])[:10],
        "count_definition": structured.get("count_definition"),
        "coverage": coverage_info,
        "coverage_limitations": structured.get("limitations", []) + [
            "Recording dates come from export filenames and may be send times rather than recording times."],
    }


def answer(db, plan, *, limit=12, synthesize=False):
    from .answers import structured_answer

    begin = time.perf_counter()
    measured = retrieval_coverage(db, plan)
    structured = structured_answer(db, plan) if "structured" in plan.methods else None
    passages, diagnostics = retrieve(db, plan, limit) if plan.question else ([], {})
    result = {
        "plan": asdict(plan), "coverage": measured, "diagnostics": diagnostics,
        "evidence": passages, "structured": structured,
        "status": "unknown",
        "confidence": 0.0,
        "confidence_basis": "These are quotes from the transcripts. No conclusion is drawn from them.",
        "answer": ("The closest passage in the transcripts is quoted below." if len(passages) == 1 else
                   f"The {len(passages)} closest passages in the transcripts are quoted below, best match first." if passages else
                   "Insufficient transcript evidence in the searched scope."),
    }
    if structured:
        for field in ("answer", "status", "confidence", "confidence_basis"):
            result[field] = structured[field]
    else:
        result["related_claims"] = related_claims(db, plan)
        if passages:
            # An extractive response works offline even when no local language model is running.
            result["extractive_summary"] = [
                {"evidence": i, "quote": evidence["quote"][:700]} for i, evidence in enumerate(passages[:3], 1)]
    if synthesize and passages and not structured:
        from .synthesis import synthesize_passages
        result.update(synthesize_passages(plan.question, passages))
        if result.get("synthesis"):
            result["status"] = "partially supported"
            result["confidence_basis"] = "The cited excerpts match the retrieved text. The synthesis has no calibrated confidence score."
    result["explanation"] = explanation(plan, structured, diagnostics, measured)
    result["elapsed_ms"] = round((time.perf_counter() - begin) * 1000)
    return result
