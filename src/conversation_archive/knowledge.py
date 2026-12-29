"""Corrections, reconciliation of conflicting claims, and analytics views.

Claims are never edited in place. Corrections append rows keyed by `claim_key`, which is independent of the
extraction revision, so a correction survives re-extraction of the same statement. The `active_claim`
view applies the latest correction everywhere claims are read.
"""
from collections import Counter, defaultdict
from datetime import date, datetime
import json
import re

from .answers import EARLIEST, LATEST, claims, employer_key, evidence, label, position, sessions, topic_rows
from .db import stamp_part
from .participants import active
from .planner import make_plan, scope
from .topics import TAXONOMY

RECONCILE_REVISION = "reconcile-v3"
REVISABLE = {"subject", "predicate", "object", "description", "modality", "stance", "location", "speaker", "kind",
             "activity", "earliest", "latest", "precision", "relation"}


def overlapping(a, b):
    if any(row[key] is None for row in (a, b) for key in ("start_ms", "end_ms")):
        return False
    return max(a["start_ms"], b["start_ms"]) < min(a["end_ms"], b["end_ms"])


def union_ms(intervals):
    total, stop = 0, 0
    for start, end in sorted(intervals):
        if stop < end:
            total += end - max(start, stop)
            stop = end
    return total


# ---------------------------------------------------------------- corrections

def correct(db, target, action, reason, updated=None):
    """Append a correction. Revisions are cumulative: earlier revised fields are kept unless replaced."""
    if action not in {"reject", "restore", "revise", "duplicate"} or not (reason or "").strip():
        raise ValueError("A correction requires an action (reject, restore, revise, duplicate) and a reason")
    claim = db.execute("SELECT c.*,t.earliest,t.latest FROM claim c JOIN temporal_extent t ON t.id=c.event_time "
                       "WHERE c.id=?", (target,)).fetchone()
    if not claim:
        raise ValueError("Unknown claim")
    payload = None
    if action == "revise":
        if not isinstance(updated, dict) or not updated or not set(updated) <= REVISABLE:
            raise ValueError("Revision fields: " + ", ".join(sorted(REVISABLE)))
        if not all(isinstance(v, str) and v.strip() for v in updated.values()):
            raise ValueError("Revised values must be nonempty text")
        updated = {k: v.strip() for k, v in updated.items()}
        for bound in ("earliest", "latest"):
            if bound in updated:
                updated[bound] = date.fromisoformat(updated[bound]).isoformat()
        prior = db.execute("SELECT action,payload FROM claim_correction WHERE claim_key=? ORDER BY id DESC LIMIT 1",
                           (claim["claim_key"],)).fetchone()
        merged = json.loads(prior["payload"]) if prior and prior["action"] == "revise" and prior["payload"] else {}
        merged.update(updated)
        earliest = merged.get("earliest", claim["earliest"])
        latest = merged.get("latest", claim["latest"])
        if earliest and latest and earliest >= latest:
            raise ValueError("Earliest date must precede the exclusive latest bound")
        payload = json.dumps(merged)
    elif action == "duplicate":
        other = (updated or {}).get("duplicate_of") if isinstance(updated, dict) else None
        if not other or other == target or not db.execute("SELECT 1 FROM claim WHERE id=?", (other,)).fetchone():
            raise ValueError("A duplicate correction needs {\"duplicate_of\": \"<another claim id>\"}")
        payload = json.dumps({"duplicate_of": other})
    with db:
        return db.execute("INSERT INTO claim_correction(claim_key,claim_id,action,payload,reason) VALUES (?,?,?,?,?)",
                          (claim["claim_key"], target, action, payload, reason.strip())).lastrowid


def correct_topic(db, recording_id, topic, action, reason):
    if topic not in TAXONOMY or action not in {"add", "remove"} or not (reason or "").strip():
        raise ValueError("Topic corrections need a known topic id, add or remove, and a reason")
    if not db.execute("SELECT 1 FROM recording WHERE id=?", (recording_id,)).fetchone():
        raise ValueError("Unknown recording")
    with db:
        db.execute("INSERT OR IGNORE INTO topic(id,label,family) VALUES (?,?,?)",
                   (topic, TAXONOMY[topic][0], TAXONOMY[topic][1]))
        if action == "add":
            row = db.execute("""
                SELECT r.active_version,min(s.id) AS segment FROM recording r JOIN segment s ON s.version=r.active_version
                WHERE r.id=?
            """, (recording_id,)).fetchone()
            db.execute("""
                INSERT INTO extraction_run(revision,method,config,active) VALUES ('user-corrections','rules',
                    '{"note":"Topics added by the user"}',1) ON CONFLICT(revision) DO NOTHING
            """)
            db.execute("""
                INSERT OR IGNORE INTO topic_mention(recording_id,version,topic,first_segment,last_segment,method,
                    revision,evidence,confidence) VALUES (?,?,?,?,?,'user','user-corrections',?,1.0)
            """, (recording_id, row["active_version"], topic, row["segment"], row["segment"], reason.strip()))
        return db.execute("INSERT INTO topic_correction(recording_id,topic,action,reason) VALUES (?,?,?,?)",
                          (recording_id, topic, action, reason.strip())).lastrowid


def correct_transcript(db, segment_id, text, reason):
    if not (text or "").strip() or not (reason or "").strip():
        raise ValueError("A transcript correction needs corrected text and a reason")
    if not db.execute("SELECT 1 FROM segment WHERE id=?", (segment_id,)).fetchone():
        raise ValueError("Unknown segment")
    with db:
        return db.execute("INSERT INTO transcript_correction(segment_id,text,reason) VALUES (?,?,?)",
                          (segment_id, text.strip(), reason.strip())).lastrowid


def history(db, claim_id):
    claim = db.execute("SELECT claim_key FROM claim WHERE id=?", (claim_id,)).fetchone()
    if not claim:
        return []
    return [dict(row) for row in db.execute(
        "SELECT id,claim_id,action,payload,reason,created_at FROM claim_correction WHERE claim_key=? ORDER BY id",
        (claim["claim_key"],))]


# ---------------------------------------------------------------- reconciliation

PROPOSITION_STOP = set("""a an the and or but if of to in on at for with by from as is are was were be been being am do does
    did doesn't don't didn't not no never n't that this these those it its they them their he she his her him we our you
    your i me my believes believe believed thinks think thought feels feel felt says said states stated that's there
    which who what when how than then so very really just also some any all can could would should will have has
    had""".split())
NEGATION = re.compile(r"\b(?:not|no|never|n't|doesn'?t|don'?t|isn'?t|aren'?t|wasn'?t|cannot|can'?t|nothing|illusion|"
                      r"nonexist\w*|without|lack\w*)\b", re.I)


def proposition(row):
    """Content words of a belief, without the subject's name, negations, or framing verbs."""
    text = f"{row['object']} {row['description']}".casefold().replace("’", "'")
    names = {w.casefold() for w in re.findall(r"[A-Za-z]+", row["subject"] or "")}
    words = set()
    for word in re.findall(r"[a-z']+", text):
        if word in PROPOSITION_STOP or word in names or NEGATION.fullmatch(word) or len(word) < 3:
            continue
        words.add(re.sub(r"(?:ies|es|s|ed|ing)$", "", word) or word)
    return words


JUDGE_MODEL = "google/gemma-4-12b-qat"
JUDGE_VERDICTS = ["same_position", "different_questions", "qualification", "change_of_opinion", "contradiction"]
JUDGE_SYSTEM = (
    "Two statements were made by the same person in transcribed video messages, the first earlier than the second. "
    "Using only the quotes, decide how the second relates to the first. same_position: they agree or restate. "
    "different_questions: they address different claims even if the topic is shared. qualification: the second "
    "limits, nuances, or partly concedes the first. change_of_opinion: the second reverses the first after time "
    "has passed. contradiction: they assert incompatible things. Answer with minified JSON.")


def judge_pairs(db, candidates, model=JUDGE_MODEL, workers=4):
    """Return {(first_key, second_key): verdict}; cached in claim_pair_judgment, missing ones asked of the model."""
    from concurrent.futures import ThreadPoolExecutor
    from .extract import NoRedirect, BASE
    from urllib.request import ProxyHandler, Request, build_opener
    cached = {(r["first_key"], r["second_key"]): r["verdict"] for r in db.execute(
        "SELECT first_key,second_key,verdict FROM claim_pair_judgment WHERE model=?", (model,))}
    missing = [(a, b) for a, b, _ in candidates if (a["claim_key"], b["claim_key"]) not in cached]
    schema = {"type": "object", "properties": {"verdict": {"type": "string", "enum": JUDGE_VERDICTS},
                                               "note": {"type": "string"}},
              "required": ["verdict", "note"], "additionalProperties": False}
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def ask(pair):
        a, b = pair
        text = (f"First ({stamp_part(a['stamp_local'], 10)}): \"{a['quote']}\"\n"
                f"Second ({stamp_part(b['stamp_local'], 10)}): \"{b['quote']}\"\n"
                f"Interpretations: 1) {a['description']} 2) {b['description']}")
        body = {"model": model, "temperature": 0, "max_tokens": 120, "reasoning_effort": "none",
                "response_format": {"type": "json_schema", "json_schema": {"name": "pair", "strict": True,
                                                                          "schema": schema}},
                "messages": [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": text}]}
        try:
            request = Request(BASE + "/chat/completions", data=json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"})
            with opener.open(request, timeout=300) as handle:
                answer = json.loads(json.load(handle)["choices"][0]["message"]["content"])
            return pair, answer["verdict"], answer["note"][:300]
        except Exception:  # Unjudged pairs stay candidates and are retried on the next reconcile.
            return pair, None, None

    if missing:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for (a, b), verdict, note in pool.map(ask, missing):
                if verdict:
                    with db:  # Commit each verdict so no write lock is held while the model works.
                        db.execute("INSERT OR REPLACE INTO claim_pair_judgment(first_key,second_key,model,verdict,"
                                   "note) VALUES (?,?,?,?,?)", (a["claim_key"], b["claim_key"], model, verdict, note))
                    cached[(a["claim_key"], b["claim_key"])] = verdict
    return cached


def same_proposition(a, b):
    shared = a & b
    return len(shared) >= 2 and len(shared) / max(1, min(len(a), len(b))) >= 0.6


def reconcile(db):
    """Rebuild conflict relations between active claims. Both claims are always kept."""
    plan = make_plan("")
    db.commit()
    added = Counter()

    def link(a, b, relation, classification, detail):
        db.execute("""INSERT OR REPLACE INTO claim_relation(source_id,target_id,relation,reason,classification,detail,revision)
                      VALUES (?,?,?,?,?,?,?)""",
                   (a["id"], b["id"], relation, detail.get("reason", ""), classification, json.dumps(detail),
                    RECONCILE_REVISION))
        added[classification] += 1

    def classify(a, b, *, date_gap_days=None):
        if a["recording_id"] == b["recording_id"]:
            return "correction_or_ambiguity"
        if a["sender"] != b["sender"]:
            return "different_perspectives"
        if min(a["confidence"], b["confidence"]) < 0.6:
            return "possible_transcription_or_extraction_error"
        if date_gap_days is not None and date_gap_days <= 400:
            return "possible_misremembered_date"
        return None

    # Beliefs by one person on the same proposition are candidates; the local model reads both quotes and decides
    # whether they conflict. Keyword polarity (reconcile-v1/v2) was wrong for about 15 of 16 reviewed pairs.
    beliefs = claims(db, plan, kinds=["belief"], modalities=["actual"], order="c.subject,c.category,r.stamp_local")
    history, candidates = defaultdict(list), []
    for row in beliefs:
        if row["category"] not in TAXONOMY:
            continue
        key, terms = (row["subject"], row["category"]), proposition(row)
        match = next((prior for prior in reversed(history[key]) if same_proposition(prior[1], terms)), None)
        if match:
            candidates.append((match[0], row, sorted(terms & match[1])))
        history[key].append((row, terms))
    verdicts = judge_pairs(db, candidates)  # Slow model calls happen before any relation is rewritten.
    db.execute("DELETE FROM claim_relation WHERE revision=?", (RECONCILE_REVISION,))
    for a, b, shared in candidates:
        verdict = verdicts.get((a["claim_key"], b["claim_key"]))
        if verdict is None:
            added["candidate_unjudged"] += 1
            continue
        added["judged_" + verdict] += 1
        if verdict not in {"contradiction", "change_of_opinion", "qualification"}:
            continue
        days = ((datetime.fromisoformat(b["stamp_local"]) - datetime.fromisoformat(a["stamp_local"])).days
                if a["stamp_local"] and b["stamp_local"] else None)
        kind = verdict
        if a["recording_id"] == b["recording_id"] and verdict != "qualification":
            kind = "correction_or_ambiguity"
        elif a["sender"] != b["sender"]:
            kind = "different_perspectives"
        link(a, b, "stance_change", kind, {"reason": f"Model judgment: {verdict} ({', '.join(shared)})",
                                           "days_apart": days, "judge": JUDGE_MODEL})

    # The same fact repeated within one recording is one observation, not corroboration.
    repeated = claims(db, plan, kinds=None, order="c.recording_id,c.start_ms,c.id")
    first_seen = {}
    for row in repeated:
        fact_key = (row["recording_id"], row["kind"], row["subject"], employer_key(row["predicate"]),
                    employer_key(row["object"]))
        if fact_key in first_seen:
            db.execute("""INSERT OR REPLACE INTO claim_relation(source_id,target_id,relation,reason,classification,
                          detail,revision) VALUES (?,?,?,?,?,?,?)""",
                       (first_seen[fact_key], row["id"], "same_fact", "Repeated within one recording",
                        "duplicate_mention", "{}", RECONCILE_REVISION))
            added["duplicate_mention"] += 1
        else:
            first_seen[fact_key] = row["id"]

    # A statement and its negation about the same subject and object.
    facts = claims(db, plan, kinds=["employment", "event", "relationship", "education", "location", "health"],
                   modalities=["actual", "negated"], order="r.stamp_local")
    groups = defaultdict(lambda: {"actual": [], "negated": []})
    for row in facts:
        groups[(row["subject"], row["kind"], employer_key(row["object"]))][row["modality"]].append(row)
    for key, sides in groups.items():
        if sides["actual"] and sides["negated"] and key[2] not in {"unspecified", ""}:
            a, b = sides["actual"][0], sides["negated"][0]
            first, second = sorted([a, b], key=lambda r: r["stamp_local"] or "")
            kind = classify(first, second) or "contradiction"
            link(first, second, "status_conflict", kind, {"reason": "Asserted and negated for the same subject and object"})

    # Explicit, non-overlapping dates for what appears to be one event.
    dated = claims(db, plan, kinds=["event", "education", "employment", "relationship"], modalities=["actual"],
                   relations=["past"], extra="t.basis='explicit'", order="r.stamp_local")
    events = defaultdict(list)
    for row in dated:
        verb = (row["predicate"] or "").split(" ")[0].casefold()
        events[(row["subject"], row["kind"], verb, employer_key(row["object"]))].append(row)
    for key, rows in events.items():
        if key[3] in {"unspecified", ""} or len(rows) < 2:
            continue
        base = rows[0]
        for other in rows[1:]:
            if not (base["earliest"] and base["latest"] and other["earliest"] and other["latest"]):
                continue
            if other["earliest"] >= base["latest"] or base["earliest"] >= other["latest"]:
                gap = abs((date.fromisoformat(other["earliest"][:10]) - date.fromisoformat(base["earliest"][:10])).days)
                kind = classify(base, other, date_gap_days=gap) or "conflicting_dates"
                link(base, other, "date_conflict", kind,
                     {"reason": "Different explicit dates for a matching event", "days_apart": gap,
                      "intervals": [[base["earliest"], base["latest"]], [other["earliest"], other["latest"]]]})
                break
    entity_counts = resolve_entities(db)
    db.commit()
    return {"revision": RECONCILE_REVISION, "relations": sum(added.values()), **added, **entity_counts}


# ---------------------------------------------------------------- entities

NAME = re.compile(r"^[A-Z][\w'.-]*(?: (?:[A-Z][\w'.-]*|of|de|the))*$")
NOT_PLACES = {"Home", "Work", "Town", "The House", "House", "Here", "There", "Outside", "Inside"}


def resolve_entities(db):
    """Rebuild people, places, and organizations named in active claims, with the claims that mention them.
    Only proper names become entities; descriptions such as "Alex's mother" stay on the claim."""
    plan = make_plan("")
    db.execute("DELETE FROM claim_entity")
    db.execute("DELETE FROM entity_alias WHERE source='resolver'")
    db.execute("DELETE FROM entity WHERE id NOT IN (SELECT entity_id FROM entity_alias)")
    ids = {}

    def entity(kind, name):
        key = (kind, name.casefold())
        if key not in ids:
            row = db.execute("SELECT id FROM entity WHERE type=? AND lower(name)=lower(?)", (kind, name)).fetchone()
            ids[key] = row[0] if row else db.execute("INSERT INTO entity(type,name) VALUES (?,?)", (kind, name)).lastrowid
            db.execute("INSERT OR IGNORE INTO entity_alias(alias,entity_id) VALUES (?,?)", (name.casefold(), ids[key]))
        return ids[key]

    links = 0
    for row in claims(db, plan, recorded=False, order="c.id"):
        found = []
        subject = (row["subject"] or "").strip()
        if NAME.match(subject) and "'s" not in subject:
            found.append(("person", subject, "subject"))
        obj = (row["object"] or "").strip()
        kind = {"person": "person", "place": "place", "organization": "organization"}.get(row["object_type"])
        if kind and NAME.match(obj) and obj not in NOT_PLACES and "'s" not in obj:
            found.append((kind, obj, "object"))
        place = (row["location"] or "").strip()
        if place and NAME.match(place) and place not in NOT_PLACES:
            found.append(("place", place, "location"))
        for kind, name, role in found:
            db.execute("INSERT OR IGNORE INTO claim_entity(claim_id,entity_id,role) VALUES (?,?,?)",
                       (row["id"], entity(kind, name), role))
            links += 1
    counts = dict(db.execute("SELECT e.type,count(DISTINCT e.id) FROM entity e JOIN claim_entity c ON c.entity_id=e.id "
                             "GROUP BY e.type").fetchall())
    return {"entities": counts, "claim_links": links}


def entities(db, plan, limit=25):
    where, params = scope(plan)
    rows = db.execute(f"""
        SELECT e.type,e.name,count(DISTINCT c.id) AS claims,count(DISTINCT c.recording_id) AS recordings,
               min(substr(c.observed_at,1,10)) AS first,max(substr(c.observed_at,1,10)) AS last
        FROM entity e JOIN claim_entity ce ON ce.entity_id=e.id JOIN active_claim c ON c.id=ce.claim_id
        JOIN recording r ON r.id=c.recording_id WHERE {where}
        GROUP BY e.id ORDER BY recordings DESC,claims DESC
    """, params).fetchall()
    grouped = defaultdict(list)
    for row in rows:
        if len(grouped[row["type"]]) < limit:
            grouped[row["type"]].append(dict(row))
    return dict(grouped)


# ---------------------------------------------------------------- views

def record_claims(db, rid):
    rows = db.execute(f"""
        SELECT c.*,t.relation,{EARLIEST} AS earliest,{LATEST} AS latest,
               coalesce(json_extract(c.correction_payload,'$.precision'),t.precision) AS precision,
               t.expression AS time_expression,t.basis AS date_basis,r.sender,r.thread,r.stamp_local,r.zone,
               r.stamp_basis,r.duration_ms,r.flags,NULL AS source_path
        FROM active_claim c JOIN temporal_extent t ON t.id=c.event_time JOIN recording r ON r.id=c.recording_id
        WHERE c.recording_id=? ORDER BY c.start_ms,c.id
    """, (rid,)).fetchall()
    return [evidence(row) for row in rows]


def analytics(db, plan):
    where, params = scope(plan)
    recordings = db.execute(f"SELECT r.id,r.sender,r.thread,r.stamp_local,r.duration_ms FROM recording r WHERE {where}",
                            params).fetchall()
    by_id = {r["id"]: r for r in recordings}
    per_year = Counter(stamp_part(r["stamp_local"], 4) for r in recordings)
    per_person = Counter(r["sender"].split(" ")[0] for r in recordings)
    mentions = topic_rows(db, plan, list(TAXONOMY))
    topic_recs = defaultdict(set)
    for m in mentions:
        topic_recs[m["topic"]].add(m["recording_id"])
    top_topics = sorted(topic_recs, key=lambda t: -len(topic_recs[t]))[:16]
    topic_by_year = []
    for topic in top_topics:
        years = Counter(stamp_part(by_id[rid]["stamp_local"], 4) for rid in topic_recs[topic] if rid in by_id)
        topic_by_year.append({"topic": topic, "label": label(topic), "recordings": len(topic_recs[topic]),
                              "by_year": {y: {"recordings": years[y], "share": round(years[y] / per_year[y], 3)}
                                          for y in sorted(per_year)}})
    by_person = {}
    for person in per_person:
        counts = Counter()
        for topic, rids in topic_recs.items():
            counts[topic] = sum(1 for rid in rids if rid in by_id and by_id[rid]["sender"].split(" ")[0] == person)
        by_person[person] = [{"topic": t, "label": label(t), "recordings": c, "share": round(c / per_person[person], 3)}
                             for t, c in counts.most_common(10) if c]
    co = Counter()
    by_recording = defaultdict(set)
    for topic, rids in topic_recs.items():
        for rid in rids:
            by_recording[rid].add(topic)
    for topics in by_recording.values():
        ordered = sorted(topics)
        for i, a in enumerate(ordered):
            for b in ordered[i + 1:]:
                co[(a, b)] += 1
    total = max(1, len(recordings))
    cooccurrence = []
    for (a, b), count in co.most_common(60):
        expected = len(topic_recs[a]) * len(topic_recs[b]) / total
        cooccurrence.append({"a": label(a), "b": label(b), "recordings": count,
                             "lift": round(count / expected, 2) if expected else None})
    cooccurrence = sorted([c for c in cooccurrence if c["recordings"] >= 5], key=lambda c: -(c["lift"] or 0))[:20]
    activity_rows = claims(db, plan, kinds=["activity"], modalities=["actual"], relations=["now"])
    activities = defaultdict(lambda: defaultdict(set))
    for row in activity_rows:
        activities[row["activity"] or row["category"]][stamp_part(row["stamp_local"], 4)].add(row["recording_id"])
    activity_frequency = [{"activity": a.replace("_", " "), "recordings": len(set().union(*years.values())),
                           "by_year": {y: len(v) for y, v in sorted(years.items())}}
                          for a, years in activities.items() if a not in {"none", "other"}]
    activity_frequency.sort(key=lambda a: -a["recordings"])
    employment_rows = claims(db, plan, kinds=["employment"], modalities=["actual"], recorded=True)
    from .answers import employment_status
    changes = [{"date": stamp_part(row["stamp_local"], 10), "subject": row["subject"], "status": employment_status(row),
                "employer": row["object"], "description": row["description"], "claim_id": row["id"],
                "recording_id": row["recording_id"]}
               for row in employment_rows if employment_status(row) in {"started", "ended"}]
    location_rows = claims(db, plan, kinds=["location"], modalities=["actual", "habitual"])
    places = Counter()
    place_people = defaultdict(Counter)
    for row in location_rows:
        place = (row["location"] or row["object"] or "").strip()
        if row["object_type"] == "place" and place:
            places[place] += 1
            place_people[place][row["subject"]] += 1
    locations = [{"place": p, "statements": c, "people": dict(place_people[p])} for p, c in places.most_common(25)]
    frequency = defaultdict(lambda: Counter())
    hours = defaultdict(float)
    for r in recordings:
        month = stamp_part(r["stamp_local"], 7)
        frequency[month][r["sender"].split(" ")[0]] += 1
        hours[month] += (r["duration_ms"] or 0) / 3_600_000
    conversation = [{"month": m, "by_sender": dict(frequency[m]), "recordings": sum(frequency[m].values()),
                     "hours": round(hours[m], 1)} for m in sorted(frequency)]
    session_of = sessions(db)
    disagreement_rows = claims(db, plan, kinds=["disagreement"])
    disputes = defaultdict(list)
    for row in disagreement_rows:
        disputes[row["category"]].append(row)
    disagreement_summary = sorted(({"topic": label(t) if t in TAXONOMY else "Unclassified", "statements": len(v),
                                    "sessions": len({session_of.get(r["recording_id"]) for r in v})}
                                   for t, v in disputes.items()), key=lambda d: -d["sessions"])
    from .longitudinal import life_phases
    phases = {person: life_phases(db, plan, person) for person in list(active().names.values())[:2]}
    return {
        "units": {"recordings": "distinct recordings", "share": "recordings with the topic / all recordings in scope "
                  "for that year or person", "mentions": "tagged transcript segments", "sessions": "exchanges with gaps "
                  "under 12 hours", "lift": "observed co-occurrence / co-occurrence expected if independent"},
        "recordings_in_scope": len(recordings), "recordings_by_year": dict(sorted(per_year.items())),
        "topic_by_year": topic_by_year, "topics_by_person": by_person, "activity_frequency": activity_frequency,
        "employment_changes": changes[:200], "locations": locations, "conversation_frequency": conversation,
        "topic_cooccurrence": cooccurrence, "disagreements": disagreement_summary, "life_phases": phases,
        "entities": entities(db, plan),
    }
