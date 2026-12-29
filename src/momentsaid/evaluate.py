"""Evaluation: functional query cases, reviewed extraction labels, model negative controls, retrieval tests,
and the demonstration report. Every number reported here is computed from stored rows or live runs."""
from collections import Counter, defaultdict
import statistics
import time

from .answers import label
from .participants import active, senders
from .query import answer, make_plan

# {owner} and {partner} are filled in from the archive's participants, {year} from its recordings.
DEMONSTRATION = [
    "Where was {owner} on specific dates in {year}?",
    "Where did {partner} work in {year}?",
    "What jobs did {partner} hold?",
    "When did {owner} discuss quantum mechanics most frequently?",
    "How many recordings show {owner} commuting to work?",
    "How many recordings show {owner} commuting to work while discussing history?",
    "What did {owner} say about music during {year}?",
    "How did {owner}'s opinions about free will evolve?",
    "What subjects did {owner} and {partner} repeatedly disagree about?",
    "What significant life events occurred in {year}?",
    "Which historical events were described without precise dates?",
    "Which interests disappeared and later returned?",
    "What subjects were discussed most frequently while driving?",
    "What significant events were described retrospectively?",
    "Which conclusions have conflicting evidence?",
    "What did {partner} say in {year} about something that happened in {earlier}?",
    "What did the archive establish about {partner}'s employment by the end of {year}?",
]
SUGGESTED = (1, 4, 7, 9, 14)  # Shown under the search box.


def questions(db):
    """The demonstration questions for this archive. Without a partner or dates, those that need them are left out."""
    people = active()
    partner = next((name for name in senders(db) if name != people.owner), None)
    years = [row[0] for row in db.execute("""SELECT substr(stamp_local,1,4) FROM recording
        WHERE present=1 AND stamp_local IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC,1 DESC""")]
    values = {"owner": people.owner, "partner": partner, "year": years[0] if years else None,
              "earlier": str(int(years[0]) - 1) if years else None}
    return [None if any(value is None and "{" + key + "}" in text for key, value in values.items())
            else text.format(**values) for text in DEMONSTRATION]


def transcript_questions(db):
    """Questions this archive can answer from transcripts alone, before a model has read anything."""
    names, found = active().names, []
    for row in db.execute("""SELECT r.sender,m.topic,count(DISTINCT r.id) AS n FROM active_topic_mention m
                             JOIN recording r ON r.id=m.recording_id WHERE r.sender IS NOT NULL AND m.topic<>'other'
                             GROUP BY 1,2 ORDER BY n DESC,1,2"""):
        name, subject = names.get(row["sender"], row["sender"]), label(row["topic"])
        text = f"When did {name} discuss {subject.lower()} most frequently?"
        if len(found) < 2 and not any(name in other for other in found) and make_plan(text).intent == "topic_frequency":
            found.append(text)
    animal = db.execute("""SELECT value FROM active_subject_mention WHERE facet='animal' AND value NOT IN ('animal','pet')
                           GROUP BY 1 ORDER BY count(DISTINCT recording_id) DESC,1 LIMIT 1""").fetchone()
    return found + ([animal[0]] if animal else [])


def has_facts(db):
    return bool(db.execute("SELECT 1 FROM active_claim WHERE method='llm' LIMIT 1").fetchone())


def example_questions(db):
    if not has_facts(db):
        return transcript_questions(db)
    found = questions(db) if active().owner else []
    return [found[i] for i in SUGGESTED if found and found[i]]


def best_evidence(result):
    structured = result.get("structured")
    return structured["evidence"] if structured and structured.get("evidence") else result["evidence"]


def verify_citation(db, item):
    """A citation is valid when its quote is stored transcript text and its offsets match the cited segments."""
    start, end = item.get("start_ms"), item.get("end_ms")
    if item.get("segment_id") is None:
        row = db.execute("SELECT t.text FROM transcript t WHERE t.id=?", (item.get("transcript_version"),)).fetchone()
        canon = " ".join(row["text"].split()) if row else ""
        return bool(item["quote"]) and " ".join(item["quote"].split()) in canon and start is None
    last = item.get("segment_end_id") or item["segment_id"]
    rows = db.execute("""
        SELECT s.id,s.text,s.start_ms,s.end_ms,s.version,r.duration_ms,r.id AS recording_id
        FROM segment s JOIN segment f ON f.id=? JOIN segment l ON l.id=? JOIN recording r ON r.active_version=s.version
        WHERE s.version=f.version AND s.ordinal BETWEEN f.ordinal AND l.ordinal ORDER BY s.ordinal
    """, (item["segment_id"], last)).fetchall()
    if not rows or rows[0]["recording_id"] != item["recording_id"]:
        return False
    # Extraction shows consecutive repeated decoder lines once, so the cited span is read the same way.
    texts, previous = [], None
    for row in rows:
        text = " ".join(row["text"].split())
        if text and text != previous:
            texts.append(text)
        previous = text or previous
    joined = " ".join(texts)
    if " ".join(item["quote"].split()) not in joined:
        return False
    if start is None and end is None:
        return True
    duration = rows[0]["duration_ms"]
    return (duration is not None and 0 <= start < end <= duration and start == rows[0]["start_ms"]
            and end == rows[-1]["end_ms"])


def evaluate(db, cases):
    """Functional cases: expected recordings, valid citations, intents, counts, and modalities."""
    results = []
    for case in cases:
        result = answer(db, make_plan(case["question"], **case.get("filters", {})), limit=10)
        evidence = best_evidence(result)
        structured = result["structured"] or {}
        expected = set(case.get("expected_recordings", []))
        seen = {item["recording_id"] for item in evidence} | {item["recording_id"] for item in result["evidence"]}
        checks = {"citations_valid": all(verify_citation(db, item) for item in evidence if "quote" in item),
                  "expected_evidence_found": expected <= seen}
        if "intent" in case:
            wanted = [case["intent"]] if isinstance(case["intent"], str) else case["intent"]
            checks["intent"] = result["plan"]["intent"] in wanted
        if "confirmed" in case:
            checks["confirmed"] = structured.get("confirmed") == case["confirmed"]
        if "min_confirmed" in case:
            checks["min_confirmed"] = (structured.get("confirmed") or 0) >= case["min_confirmed"]
        if "possible" in case:
            checks["possible"] = structured.get("possible") == case["possible"]
        if "forbidden_recordings" in case:
            checks["excluded_from_confirmed"] = not set(case["forbidden_recordings"]).intersection(
                structured.get("confirmed_recording_ids", []))
        if "modality" in case:
            checks["modality"] = set(case["modality"]) <= {item.get("modality") for item in evidence}
        if "historical_unknown" in case:
            checks["historical_unknown"] = any(item.get("event_time", {}).get("relation") == "past"
                                               and item["event_time"]["earliest"] is None for item in evidence)
        if "cluster" in case:
            checks["cluster"] = structured.get("kind") == "inferred recurring interest"
        if "status" in case:
            checks["status"] = result["status"] in case["status"]
        if "evidence_recorded_before" in case:
            checks["knowledge_time_respected"] = all((item.get("date") or "") < case["evidence_recorded_before"]
                                                     for item in evidence)
        if "evidence_event_overlaps" in case:
            lo, hi = case["evidence_event_overlaps"]
            checks["event_time_respected"] = all(
                (item["event_time"]["latest_exclusive"] or "9999") > lo and (item["event_time"]["earliest"] or "0000") < hi
                for item in evidence if item.get("event_time"))
        results.append({"name": case["name"], "pass": all(checks.values()), "checks": checks,
                        "elapsed_ms": result["elapsed_ms"], "answer": result["answer"]})
    times = [item["elapsed_ms"] for item in results]
    return {"passed": sum(item["pass"] for item in results), "total": len(results),
            "median_ms": statistics.median(times) if times else None, "cases": results}


def score_labels(db, labels):
    """Score reviewed claim labels (precision and attribute accuracy) and recall annotations."""
    reviewed = labels.get("claims", [])
    rows = {row["id"]: row for row in db.execute(
        f"SELECT id,confidence,kind,method FROM claim WHERE id IN ({','.join('?' * len(reviewed))})",
        [item["claim_id"] for item in reviewed]).fetchall()} if reviewed else {}
    fields = ["correct", "subject_ok", "modality_ok", "time_relation_ok", "date_ok", "kind_ok"]
    scores = {}
    for field in fields:
        values = [item[field] for item in reviewed if item.get(field) is not None]
        scores[field] = {"n": len(values), "rate": round(sum(values) / len(values), 3) if values else None}
    by_kind = defaultdict(list)
    for item in reviewed:
        if item["claim_id"] in rows:
            by_kind[rows[item["claim_id"]]["kind"]].append(item["correct"])
    buckets = defaultdict(list)
    for item in reviewed:
        row = rows.get(item["claim_id"])
        if row:
            bucket = "<0.6" if row["confidence"] < 0.6 else "0.6-0.8" if row["confidence"] < 0.8 else ">=0.8"
            buckets[bucket].append((row["confidence"], item["correct"]))
    calibration = {b: {"n": len(v), "mean_score": round(statistics.mean(c for c, _ in v), 3),
                       "observed_precision": round(sum(ok for _, ok in v) / len(v), 3)} for b, v in sorted(buckets.items())}
    recall_items = [e for unit in labels.get("recall", []) for e in unit["expected"]]
    found = [e for e in recall_items if e.get("found_claim_ids")]
    return {"claims_reviewed": len(reviewed), "attribute_accuracy": scores,
            "precision_by_kind": {k: {"n": len(v), "precision": round(sum(v) / len(v), 3)} for k, v in sorted(by_kind.items())},
            "calibration": calibration,
            "recall": {"units": len(labels.get("recall", [])), "expected_facts": len(recall_items),
                       "extracted": len(found), "rate": round(len(found) / len(recall_items), 3) if recall_items else None},
            "errors": [item for item in reviewed if not item["correct"]]}


NEGATIVE_CONTROLS = [
    {"name": "hypothetical employment", "text": "If I got the job at Google, I would probably move to Seattle.",
     "forbid": {"kind": "employment", "modality": "actual"}},
    {"name": "application is not employment",
     "text": "I applied to Microsoft last week. I have an interview with them on Tuesday.",
     "forbid": {"kind": "employment", "modality": "actual", "predicate_has": ("works", "working", "employed", "hired")}},
    {"name": "historical commute", "text": "Back when I lived in Chicago, I used to drive to work every morning on the highway.",
     "forbid": {"activity": "driving_to_work", "relation": "now"}},
    {"name": "future commute", "text": "Tomorrow I might drive to work instead of taking the bus.",
     "forbid": {"activity": "driving_to_work", "relation": "now"}},
    {"name": "question is not belief", "text": "Do you think free will actually exists? I keep wondering what you'd say.",
     "forbid": {"kind": "belief", "modality": "actual", "stance": "endorses"}},
    {"name": "third-party statement", "text": "My brother told me he's moving to Texas next month for a new job.",
     "forbid": {"subject": "<speaker>", "kind": "location"}},
    {"name": "quoted media", "text": "In the book the main character says that God is dead and we killed him.",
     "forbid": {"kind": "belief", "subject": "<speaker>", "stance": "endorses"}},
    {"name": "no date invention", "text": "When I was a kid we went camping at Yellowstone with my grandparents.",
     "forbid": {"date_known": True}},
]


def model_negative_controls(db, model=None):
    """Run deliberately tricky statements through the live extraction model and check forbidden readings."""
    from .extract import DEFAULT_MODEL, call_model, convert, request_text
    model = model or DEFAULT_MODEL
    row = {"id": "control", "sender": "Alex R", "thread": "Jordan M", "stamp_local": "2024-06-12T08:15:00",
           "zone": "PDT", "duration_ms": 120000, "active_version": "control", "language": "en", "flags": "[]"}
    results = []
    for case in NEGATIVE_CONTROLS:
        sentences = [part.strip() for part in case["text"].split(". ") if part.strip()]
        lines = [{"id": i, "ordinal": i, "start_ms": i * 5000, "end_ms": i * 5000 + 4000,
                  "text": sentence if sentence.endswith((".", "?")) else sentence + "."}
                 for i, sentence in enumerate(sentences)]
        try:
            response = call_model(model, request_text(row, lines))
            claims, _, rejected = convert(response["content"], row, lines, "control", "control", model)
        except Exception as error:
            results.append({"name": case["name"], "pass": None, "error": str(error)})
            continue
        violations = []
        for claim in claims:
            hit = True
            for key, value in case["forbid"].items():
                value = "Alex" if value == "<speaker>" else value
                if key == "predicate_has":
                    hit &= any(word in claim["predicate"].casefold() for word in value)
                elif key == "date_known":
                    hit &= bool(claim["time"]["earliest"])
                else:
                    hit &= claim.get(key) == value
            if hit:
                violations.append({k: claim[k] for k in ("kind", "subject", "predicate", "object", "modality",
                                                          "relation", "activity", "stance", "quote")})
        results.append({"name": case["name"], "pass": not violations, "claims": len(claims),
                        "extracted": [f"{c['kind']}|{c['subject']}|{c['predicate']}|{c['object']}|{c['modality']}|"
                                      f"{c['relation']}" for c in claims],
                        "violations": violations, "rejected": dict(rejected)})
    return {"model": model, "passed": sum(1 for r in results if r["pass"]), "total": len(results), "cases": results}


def retrieval_eval(db, cases, k=10):
    """Hit rate for known evidence: does hybrid search return the expected recording in the top k?"""
    from .query import retrieve
    hits, details, times = 0, [], []
    for case in cases:
        begin = time.perf_counter()
        plan = make_plan(case["query"], **case.get("filters", {}))
        plan.methods = ["full_text", "semantic"]
        found, _ = retrieve(db, plan, k)
        times.append((time.perf_counter() - begin) * 1000)
        ranks = [i for i, item in enumerate(found, 1) if item["recording_id"] in case["expected"]]
        hits += bool(ranks)
        details.append({"query": case["query"], "hit": bool(ranks), "rank": ranks[0] if ranks else None})
    return {"k": k, "cases": len(cases), "hits": hits, "hit_rate": round(hits / len(cases), 3) if cases else None,
            "median_ms": round(statistics.median(times)) if times else None, "details": details}


def demonstration(db):
    """Run the demonstration questions and verify every citation against stored transcript text."""
    report, latencies = [], []
    for question in filter(None, questions(db)):
        result = answer(db, make_plan(question), limit=10)
        latencies.append(result["elapsed_ms"])
        structured = result.get("structured") or {}
        evidence = structured.get("evidence") or result["evidence"]
        checked = [verify_citation(db, item) for item in evidence if item.get("quote")]
        report.append({
            "question": question, "intent": result["plan"]["intent"], "status": result["status"],
            "confidence": result["confidence"], "answer": result["answer"], "elapsed_ms": result["elapsed_ms"],
            "citations": len(checked), "citations_verified": sum(checked),
            "coverage": result["explanation"]["coverage"]["scope"],
            "count_definition": structured.get("count_definition"),
            "top_evidence": [{k: item.get(k) for k in ("date", "speaker", "quote", "start_ms", "end_ms", "temporal_label",
                                                     "recording_id", "claim_id", "description")} for item in evidence[:6]],
            "limitations": result["explanation"]["coverage_limitations"],
        })
    return {"questions": len(report), "status_counts": dict(Counter(r["status"] for r in report)),
            "citations_verified": f"{sum(r['citations_verified'] for r in report)}/{sum(r['citations'] for r in report)}",
            "median_ms": statistics.median(latencies), "max_ms": max(latencies), "results": report}
