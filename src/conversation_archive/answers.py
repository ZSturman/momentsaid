"""Structured answers over extracted claims and topic mentions.

Each intent uses parameterized SQL over `active_claim` and `active_topic_mention`, so user corrections and
exclusions apply everywhere. Answers are templated from the evidence they cite; they report what was
counted, what was excluded and why, and how much of the scope has been processed.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import json
import re

from .db import stamp_part
from .participants import active
from .planner import scope
from .topics import TAXONOMY

EVENTFUL = ("event", "employment", "relationship", "health", "education", "location", "decision", "project")
ASSERTED = ("actual", "habitual", "habitual_past")
PROSPECTIVE = ("planned", "possible", "hypothetical", "desired", "question")
EARLIEST = ("coalesce(json_extract(c.correction_payload,'$.earliest'),t.earliest,"
            "CASE WHEN t.precision='holds at recording' THEN substr(c.observed_at,1,10) END)")
LATEST = ("coalesce(json_extract(c.correction_payload,'$.latest'),t.latest,"
          "CASE WHEN t.precision='holds at recording' THEN date(substr(c.observed_at,1,10),'+1 day') END)")


def label(topic):
    return TAXONOMY.get(topic, (topic.replace("_", " ").capitalize(),))[0] if topic else ""


# ---------------------------------------------------------------- claim access

def claims(db, plan, *, kinds=None, categories=None, topic=None, subject=None, subject_prefix=False,
           modalities=None, relations=None, window=None, bounded=True, methods=None, importance=None,
           min_confidence=0.0, recorded=True, extra=None, extra_params=(), order="r.stamp_local,c.start_ms",
           limit=None):
    """Active claims in scope. `window` filters event time; `recorded` applies recording-date filters."""
    where, params = scope(plan, dates=recorded)
    relation = "coalesce(json_extract(c.correction_payload,'$.relation'),t.relation)"
    conditions = [where]

    def inlist(column, values):
        conditions.append(f"{column} IN ({','.join('?' for _ in values)})")
        params.extend(values)

    if kinds:
        inlist("c.kind", list(kinds))
    if categories:
        inlist("c.category", list(categories))
    if topic:
        conditions.append("(c.category=? OR EXISTS (SELECT 1 FROM json_each(coalesce(c.topics,'[]')) j WHERE j.value=?))")
        params.extend([topic, topic])
    if subject:
        if subject_prefix:
            conditions.append("(c.subject=? OR c.subject LIKE ?)")
            params.extend([subject, subject + "'s %"])
        else:
            conditions.append("c.subject=?")
            params.append(subject)
    if modalities:
        inlist("c.modality", list(modalities))
    if relations:
        inlist(relation, list(relations))
    if methods:
        inlist("c.method", list(methods))
    if importance:
        inlist("c.importance", list(importance))
    if min_confidence:
        conditions.append("c.confidence>=?")
        params.append(min_confidence)
    if window:
        start, end = window
        if bounded:
            conditions.append(f"{EARLIEST} IS NOT NULL AND {LATEST} IS NOT NULL")
        else:
            conditions.append(f"({EARLIEST} IS NOT NULL OR {LATEST} IS NOT NULL)")
        if start:
            conditions.append(f"({LATEST} IS NULL OR {LATEST}>?)")
            params.append(start)
        if end:
            conditions.append(f"({EARLIEST} IS NULL OR {EARLIEST}<?)")
            params.append(end)
    if extra:
        conditions.append(extra)
        params.extend(extra_params)
    sql = f"""
        SELECT c.*,r.sender,r.thread,r.stamp_local,r.zone,r.stamp_basis,r.duration_ms,r.flags,
            {relation} AS relation,{EARLIEST} AS earliest,{LATEST} AS latest,
            coalesce(json_extract(c.correction_payload,'$.precision'),t.precision) AS precision,
            t.expression AS time_expression,t.basis AS date_basis,a.path AS source_path
        FROM active_claim c JOIN recording r ON r.id=c.recording_id
        JOIN temporal_extent t ON t.id=c.event_time
        LEFT JOIN asset a ON a.recording_id=r.id AND a.kind='video'
        WHERE {' AND '.join(conditions)} ORDER BY {order}"""
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    return db.execute(sql, params).fetchall()


def timing_valid(row):
    start, end, duration = row["start_ms"], row["end_ms"], row["duration_ms"]
    return start is not None and end is not None and duration is not None and 0 <= start < end <= duration


def time_label(row):
    earliest, latest, precision = row["earliest"], row["latest"], row["precision"] or "unknown"
    relation = row["relation"]
    if precision in {"day", "recording day"} and earliest:
        text = earliest
    elif earliest and latest:
        last = (date.fromisoformat(latest[:10]) - timedelta(days=1)).isoformat()
        text = f"{earliest} to {last}" if last != earliest else earliest
    elif latest:
        text = f"before {latest[:10]}"
    elif earliest:
        text = f"after {earliest[:10]}"
    else:
        text = "date unknown"
    kind = {"now": "Contemporary", "recent": "Recent", "past": "Historical", "ongoing": "Ongoing at recording",
            "future": "Future", "unspecified": "Undated"}.get(relation, (relation or "").capitalize())
    return f"{kind} · {text} ({precision})"


def evidence(row):
    valid = timing_valid(row)
    basis = json.loads(row["confidence_basis"]) if row["confidence_basis"] else {}
    return {
        "claim_id": row["id"], "claim_key": row["claim_key"], "recording_id": row["recording_id"],
        "segment_id": row["segment_id"], "segment_end_id": row["segment_end_id"],
        "transcript_version": row["version"], "speaker": row["sender"], "thread": row["thread"],
        "subject": row["subject"], "kind": row["kind"], "category": row["category"],
        "predicate": row["predicate"], "object": row["object"], "activity": row["activity"],
        "modality": row["modality"], "stance": row["stance"], "importance": row["importance"],
        "description": row["description"], "location": row["location"],
        "quote": row["quote"], "quote_match": row["quote_match"],
        "date": row["stamp_local"], "zone": row["zone"], "timestamp_basis": row["stamp_basis"],
        "source_path": row["source_path"],
        "start_ms": row["start_ms"] if valid else None, "end_ms": row["end_ms"] if valid else None,
        "timing_status": "bounds checked" if valid else "untimed",
        "temporal_label": time_label(row),
        "event_time": {"relation": row["relation"], "earliest": row["earliest"], "latest_exclusive": row["latest"],
                       "precision": row["precision"], "expression": row["time_expression"], "basis": row["date_basis"]},
        "confidence": row["confidence"], "date_confidence": row["date_confidence"],
        "location_confidence": row["location_confidence"], "confidence_factors": basis,
        "method": row["method"], "model": row["model"], "revision": row["revision"],
        "corrected": row["correction_id"] is not None, "evidence_type": "model interpretation of a transcript quote"
        if row["method"] == "llm" else "rule match on transcript text",
    }


def topic_rows(db, plan, topics, *, recorded=True, methods=None):
    where, params = scope(plan, dates=recorded)
    params = [*params, *topics]
    extra = ""
    if methods:
        extra = f" AND m.method IN ({','.join('?' for _ in methods)})"
        params.extend(methods)
    return db.execute(f"""
        SELECT m.*,r.sender,r.thread,r.stamp_local,r.zone,r.duration_ms,s.text AS quote,s.ordinal,a.path AS source_path
        FROM active_topic_mention m JOIN recording r ON r.id=m.recording_id
        JOIN segment s ON s.id=m.first_segment
        LEFT JOIN asset a ON a.recording_id=r.id AND a.kind='video'
        WHERE {where} AND m.topic IN ({','.join('?' for _ in topics)}){extra} ORDER BY r.stamp_local,s.ordinal
    """, params).fetchall()


def mention_evidence(row):
    start, end, duration = row["start_ms"], row["end_ms"], row["duration_ms"]
    valid = start is not None and end is not None and duration is not None and 0 <= start < end <= duration
    return {"recording_id": row["recording_id"], "segment_id": row["first_segment"],
            "segment_end_id": row["last_segment"], "speaker": row["sender"],
            "thread": row["thread"], "date": row["stamp_local"], "zone": row["zone"], "topic": row["topic"],
            "topic_label": label(row["topic"]), "quote": row["quote"].strip(), "method": row["method"],
            "matched": row["evidence"] if row["method"] == "lexicon" else None,
            "start_ms": start if valid else None, "end_ms": end if valid else None,
            "source_path": row["source_path"], "confidence": row["confidence"],
            "evidence_type": "topic keyword in transcript" if row["method"] == "lexicon" else "model topic label for a transcript span"}


def scope_recordings(db, plan, *, recorded=True):
    where, params = scope(plan, dates=recorded)
    return db.execute(f"SELECT r.id,r.sender,r.thread,r.stamp_local,r.duration_ms FROM recording r WHERE {where}",
                      params).fetchall()


def sessions(db):
    """Conversation sessions: recordings in one thread separated by less than 12 hours."""
    rows = db.execute("SELECT id,thread,stamp_local FROM recording WHERE present=1 AND stamp_local IS NOT NULL "
                      "ORDER BY thread,stamp_local").fetchall()
    result, previous, number = {}, None, 0
    for row in rows:
        moment = datetime.fromisoformat(row["stamp_local"])
        if previous is None or previous[0] != row["thread"] or (moment - previous[1]).total_seconds() > 12 * 3600:
            number += 1
        result[row["id"]] = number
        previous = (row["thread"], moment)
    return result


def coverage_note(db, plan, *, recorded=True):
    where, params = scope(plan, dates=recorded)
    row = db.execute(f"""
        SELECT count(*) AS recordings,
          coalesce(sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='extraction'
             AND s.status='complete' AND s.input_key=r.active_version
             AND s.revision=(SELECT value FROM settings WHERE key='extraction_revision'))),0) AS llm_extracted,
          coalesce(sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='rules'
             AND s.status='complete' AND s.input_key=r.active_version
             AND s.revision=(SELECT value FROM settings WHERE key='rules_revision'))),0) AS rules_tagged
        FROM recording r WHERE {where}
    """, params).fetchone()
    row = dict(row)
    row["note"] = (f"Model extraction covers {row['llm_extracted']:,} of {row['recordings']:,} recordings in scope; "
                   f"keyword topics and activity rules cover {row['rules_tagged']:,}.")
    return row


def strength(rows, *, contradicted=False):
    """Provisional answer confidence from cited evidence: best claim, independent recordings, conflicts."""
    if not rows:
        return 0.0
    best = max(row["confidence"] for row in rows)
    recordings = len({row["recording_id"] for row in rows})
    factor = 0.8 if recordings == 1 else 0.9 if recordings == 2 else 1.0
    value = best * factor * (0.75 if contradicted else 1.0)
    return round(value, 2)


def result(answer, status, rows=(), *, evidence_items=None, confidence=None, basis="", **extra):
    items = evidence_items if evidence_items is not None else [evidence(row) for row in rows]
    return {"answer": answer, "status": status,
            "confidence": confidence if confidence is not None else strength(rows),
            "confidence_basis": basis or "Provisional score from the best cited claim and the number of independent "
                                         "recordings. Scores are not calibrated probabilities.",
            "evidence": items, **extra}


def window_of(plan):
    if plan.event_start or plan.event_end:
        return plan.event_start, plan.event_end
    return plan.start, plan.end


def window_text(start, end):
    if not start and not end:
        return "the archive"
    if start and end:
        last = (date.fromisoformat(end) - timedelta(days=1)).isoformat()
        if last == start:
            return start
        if start[5:] == "01-01" and last[5:] == "12-31":
            return start[:4] if start[:4] == last[:4] else f"{start[:4]}–{last[:4]}"
        if start[8:] == "01" and (date.fromisoformat(end) - date.fromisoformat(start)).days <= 31:
            return date.fromisoformat(start).strftime("%B %Y")
        return f"{start} to {last}"
    return f"after {start}" if start else f"before {end}"


# ---------------------------------------------------------------- employment

STATUS_PATTERNS = [
    ("applied", r"\bappl(?:y|ies|ied|ying)\b|\bapplication"),
    ("interview", r"\binterview"),
    ("offer", r"\boffer"),
    ("ended", r"\b(?:quit|left|leav\w+|resign\w*|fired|laid off|let go|lost \w+ job|stopp\w* working|no longer|"
              r"ended|retir\w*|last day|walked out|put in (?:his|her|my) notice|two weeks notice)"),
    ("started", r"\b(?:start\w*|began|begin\w*|hired|got (?:a|the|an|his|her|my)? ?(?:new )?job|landed|accepted|joined|"
                r"onboard\w*|first day)"),
    ("employed", r"\b(?:works?|working|worked|employ\w*|job|position|role|manag\w*|runs?|running|owns?|deal\w*|"
                 r"is (?:a|an)|was (?:a|an)|as (?:a|an))"),
]


def employment_status(row):
    if row["modality"] in PROSPECTIVE:
        return "prospective"
    if row["modality"] in {"negated"}:
        return "negated"
    if row["modality"] in {"reported", "quoted"}:
        return "reported"
    for text in (row["predicate"] or "", row["description"] or ""):  # The predicate decides; the sentence breaks ties.
        for status, pattern in STATUS_PATTERNS:
            if re.search(pattern, text.casefold()):
                if status == "employed" and (row["relation"] == "past" or row["modality"] == "habitual_past"):
                    return "former"
                return status
    return "other"


VAGUE_EMPLOYER = {"job", "his job", "her job", "my job", "the job", "a job", "new job", "a new job", "work", "his work",
                  "current job", "a current job", "the company", "a company", "job search", "jobs", "position",
                  "a position", "employer", "his employer", "career", "his career"}


ROLE_WORDS = re.compile(r"\b(?:agent|manager|management|property|maintenance|dealer|technician|electrician|driver|"
                        r"engineer|developer|clerk|assistant|cashier|operator|sharpen\w*|grind\w*|realtor|broker|"
                        r"mine|camp|casino|company|agency|shop|station|news|broadcast\w*|construction|startup|amazon|walmart|costco|target|starbucks|"
                        r"school|restaurant|store|warehouse|hotel|bar|hospital|base|business|firm|service|deliver\w*|"
                        r"inc|llc)\b", re.I)
VAGUE = re.compile(r"(?:(?:a|an|the|his|her|my|their|new|current|another|full[- ]time|part[- ]time|this|that)\s+)*"
                   r"(?:job|work|workplace|position|role|employer|company|office|gig|career)s?", re.I)
NOT_EMPLOYER = re.compile(r"\b(?:vehicle|car|truck|boss|coworkers?|application|interview|salary|pay|paycheck|"
                          r"hours?|shifts?|schedule|men|people)\b", re.I)


def employer_like(row):
    """Organization names, capitalized names, and roles count as employers; amounts and generic words do not."""
    text = (row["object"] or "").strip()
    if not text or re.match(r"^[\d$]", text) or VAGUE.fullmatch(text) or employer_key(text) == "unspecified employer":
        return False
    if NOT_EMPLOYER.search(text) and not text[:1].isupper():
        return False
    if row["object_type"] in {"person", "place"}:
        return False  # A boss's name or a region is context, not the employer.
    return row["object_type"] == "organization" or text[:1].isupper() or bool(ROLE_WORDS.search(text))


def employer_key(text):
    if (text or "").casefold().strip() in VAGUE_EMPLOYER:
        return "unspecified employer"
    text = (text or "").casefold()
    text = re.sub(r"^(?:at|for|with|as|the|a|an)\s+", "", text.strip())
    text = re.sub(r"[^\w\s&'-]", "", text)
    text = re.sub(r"\b(?:job|position|company|inc|llc)\b", "", text)
    return " ".join(text.split()) or "unspecified"


def employment(db, plan):
    subject = plan.subject
    if not subject:
        return None
    knowledge = plan.time_axis == "knowledge"
    rows = claims(db, plan, kinds=["employment"], subject=subject, recorded=True)
    if not rows:
        return result(f"No extracted employment statements about {subject} in scope.", "unknown",
                      coverage=coverage_note(db, plan),
                      limitations=["Employment comes from model extraction; unprocessed recordings may contain more."])
    classified = [(row, employment_status(row)) for row in rows]
    jobs = [(row, status) for row, status in classified if status in {"employed", "started", "ended", "former"}]
    prospective = [(row, status) for row, status in classified if status in {"prospective", "applied", "interview", "offer"}]
    other = [(row, status) for row, status in classified if status in {"negated", "reported", "other"}]
    start, end = window_of(plan)

    def overlaps(row, pad_days=0):
        lo = (date.fromisoformat(start) - timedelta(days=pad_days)).isoformat() if start else None
        hi = (date.fromisoformat(end) + timedelta(days=pad_days)).isoformat() if end else None
        e, l = row["earliest"], row["latest"]
        if e is None and l is None:
            return False
        if lo and l is not None and l <= lo:
            return False
        if hi and e is not None and e >= hi:
            return False
        return e is not None and l is not None or pad_days > 0

    groups = defaultdict(list)
    for row, status in jobs:
        key = employer_key(row["object"]) if employer_like(row) else "unspecified employer"
        groups[key].append((row, status))
    employers = []
    for key, items in groups.items():
        names = Counter(row["object"] for row, _ in items) if key != "unspecified employer" else Counter(
            {"Unnamed employer (see statements)": 1})
        observed = sorted(stamp_part(row["stamp_local"], 10) for row, _ in items)
        direct = [row for row, status in items if (not start and not end) or overlaps(row)]
        nearby = [row for row, status in items if (start or end) and not overlaps(row) and overlaps(row, 60)
                  and row["relation"] in {"ongoing", "now", "recent"}]
        ended = [row for row, status in items if status == "ended"]
        employers.append({
            "employer": names.most_common(1)[0][0], "key": key, "statements": len(items),
            "recordings": len({row["recording_id"] for row, _ in items}),
            "first_observed": observed[0], "last_observed": observed[-1],
            "statuses": dict(Counter(status for _, status in items)),
            "ended_on_or_before": min((row["latest"] for row in ended if row["latest"]), default=None),
            "in_window": len(direct), "near_window": len(nearby),
            "evidence": [evidence(row) for row, _ in items][:6],
            "_rows": direct or nearby,
        })
    employers.sort(key=lambda e: (e["key"] == "unspecified employer", -e["in_window"], -e["near_window"],
                                  e["first_observed"]))
    in_scope = [e for e in employers if e["in_window"] or e["near_window"]] if (start or end) else employers
    cited = [row for e in in_scope for row in e.pop("_rows")][:30]
    for e in employers:
        e.pop("_rows", None)
    excluded = [{"claim_id": row["id"], "reason": f"{status}: not counted as a held job",
                 "description": row["description"], "date": row["stamp_local"]} for row, status in prospective + other][:40]
    period = window_text(start, end)
    if plan.intent == "employment_lookup" and (start or end) and not knowledge:
        if not in_scope:
            text = (f"No dated employment statement about {subject} overlaps {period}. "
                    f"{len(employers)} employers or roles appear elsewhere in the extracted evidence.")
            status = "unknown"
        else:
            parts = []
            for e in in_scope[:4]:
                how = "dated evidence overlaps the period" if e["in_window"] else "ongoing statements within 60 days"
                ended = f"; an end is reported by {e['ended_on_or_before']}" if e["ended_on_or_before"] else ""
                parts.append(f"{e['employer']} ({how}; {e['statements']} statements in {e['recordings']} recordings, "
                             f"observed {e['first_observed']} to {e['last_observed']}{ended})")
            text = f"Evidence about {subject}'s work around {period}: " + "; ".join(parts) + "."
            status = "supported" if any(e["in_window"] for e in in_scope) else "partially supported"
    else:
        lead = (f"What the archive had recorded about {subject}'s work by {plan.known_by}: " if knowledge
                else f"Employers and roles in extracted statements about {subject} ({period}): ")
        parts = [f"{e['employer']} ({', '.join(f'{k} {v}' for k, v in e['statuses'].items())}; observed "
                 f"{e['first_observed']} to {e['last_observed']})" for e in in_scope[:10]]
        text = lead + ("; ".join(parts) if parts else "none") + "."
        if prospective:
            text += f" {len(prospective)} applications, interviews, offers, or plans are listed separately and not counted as jobs."
        status = "supported" if in_scope else "unknown"
        cited = [row for row, _ in jobs][:30]
    return result(text, status, cited, items=in_scope, unit="employers or roles named in employment statements",
                  prospective=[{**evidence(row), "status": status} for row, status in prospective][:20],
                  excluded=excluded, coverage=coverage_note(db, plan),
                  count_definition="Statements are grouped by the employer or role text after light normalization. "
                                   "Names that differ in wording are not merged automatically.",
                  limitations=["A job is reported only where someone mentioned it; start and end dates are bounds from "
                               "the cited statements, not a verified employment record."])


# ---------------------------------------------------------------- locations

def locations(db, plan):
    subject = plan.subject or active().owner or ""
    start, end = window_of(plan)
    rows = claims(db, plan, subject=subject, window=(start, end), recorded=False, modalities=["actual", "habitual"],
                  relations=["now", "recent", "ongoing", "past"],
                  extra="(c.kind='location' OR c.location IS NOT NULL OR (c.kind='event' AND c.object_type='place'))",
                  order=f"{EARLIEST},r.stamp_local")
    places = [row for row in rows if (row["object_type"] == "place" or row["location"])
              and (row["precision"] or "") not in {"before recording", "after recording", "unknown"}]
    if not places:
        # Without a stated place, report what the recordings from the period do establish: current activities.
        doing = claims(db, plan, subject=subject, kinds=["activity"], modalities=["actual"], relations=["now"],
                       window=(start, end), recorded=False, order="r.stamp_local")
        if doing:
            text = (f"No place was stated for {subject} in {window_text(start, end)} among extracted statements. "
                    f"Recordings from then establish activities only: " + "; ".join(
                        f"{stamp_part(row['stamp_local'], 10)} {row['description'].rstrip('.')}" for row in doing[:6]) + ".")
            return result(text, "partially supported", doing[:30], coverage=coverage_note(db, plan, recorded=False))
        return result(f"No dated location statements about {subject} in {window_text(start, end)}.", "unknown",
                      coverage=coverage_note(db, plan, recorded=False))
    dated = []
    for row in places:
        place = row["location"] or row["object"]
        dated.append({"when": row["earliest"], "until": row["latest"], "place": place, "precision": row["precision"],
                      "relation": row["relation"], "claim_id": row["id"]})
    by_place = Counter(item["place"] for item in dated)
    text = (f"{len(dated)} dated location statements about {subject} in {window_text(start, end)} across "
            f"{len({row['recording_id'] for row in places})} recordings. Most mentioned: "
            + ", ".join(f"{place} ({count})" for place, count in by_place.most_common(6))
            + ". Dates come from the recording day for present-tense statements and from spoken time words otherwise.")
    return result(text, "supported", places[:60], items=dated[:200], coverage=coverage_note(db, plan, recorded=False),
                  limitations=["Recording dates are filename timestamps that may be send times.",
                               "Places are as spoken; 'home' or 'town' are not resolved to addresses."])


# ---------------------------------------------------------------- activities and counts

def activity_count(db, plan):
    activity = plan.activity or "driving_to_work"
    subject = plan.subject
    related = {"driving_to_work": ("driving_to_work",), "driving_from_work": ("driving_from_work",),
               "driving": ("driving", "driving_to_work", "driving_from_work", "passenger")}.get(activity, (activity,))
    rows = claims(db, plan, kinds=["activity"], subject=subject,
                  extra="(c.category IN (%s) OR c.activity IN (%s))" % (",".join("?" * len(related)), ",".join("?" * len(related))),
                  extra_params=[*related, *related])
    near = claims(db, plan, kinds=["activity"], subject=subject,
                  extra="(c.category IN ('driving_from_work','passenger','driving','commuting_other') OR c.activity IN ('driving_from_work','passenger','driving','commuting_other'))") \
        if activity == "driving_to_work" else []
    confirmed, possible, excluded = {}, {}, []
    for row in rows:
        exact = (row["category"] == activity or row["activity"] == activity)
        if row["relation"] == "now" and row["modality"] == "actual" and exact and row["explicit"] != 0:
            confirmed.setdefault(row["recording_id"], []).append(row)
        elif row["modality"] == "possible" and row["method"] == "rules" and exact:
            possible.setdefault(row["recording_id"], []).append(row)
        elif row["relation"] in {"now", "recent"} and row["modality"] in {"actual", "possible"}:
            possible.setdefault(row["recording_id"], []).append(row)
        else:
            excluded.append({"claim_id": row["id"], "recording_id": row["recording_id"], "date": row["stamp_local"],
                             "quote": row["quote"], "reason": f"{row['modality']} / {row['relation']}: not a current "
                             f"first-person report of {activity.replace('_', ' ')}"})
    for row in near:
        if row["recording_id"] not in confirmed:
            excluded.append({"claim_id": row["id"], "recording_id": row["recording_id"], "date": row["stamp_local"],
                             "quote": row["quote"], "reason": f"different activity: {row['activity'] or row['category']}"})
    for rid in confirmed:
        possible.pop(rid, None)
    # Distinct commutes: confirmed recordings by one sender within three hours describe the same trip.
    trips = []
    for rid, items in sorted(confirmed.items(), key=lambda kv: kv[1][0]["stamp_local"] or ""):
        # An undated recording cannot be placed near another one, so it counts as its own trip.
        moment = datetime.fromisoformat(items[0]["stamp_local"]) if items[0]["stamp_local"] else None
        if moment and trips and trips[-1]["last"] and trips[-1]["sender"] == items[0]["sender"] and (moment - trips[-1]["last"]).total_seconds() <= 3 * 3600:
            trips[-1]["recordings"].append(rid)
            trips[-1]["last"] = moment
        else:
            trips.append({"sender": items[0]["sender"], "first": moment, "last": moment, "recordings": [rid]})
    topic_breakdown = {}
    if plan.topics:
        topics = list(plan.topics)
        if "history_general" in topics and "world_history" not in topics:
            topics.append("world_history")
        mentions = topic_rows(db, plan, topics)
        by_recording = defaultdict(list)
        for m in mentions:
            by_recording[m["recording_id"]].append(m)
        for topic in topics:
            with_topic = [rid for rid in confirmed if any(m["topic"] == topic for m in by_recording[rid])]
            overlap = []
            for rid in with_topic:
                for claim in confirmed[rid]:
                    for m in by_recording[rid]:
                        if m["topic"] == topic and timing_valid(claim) and m["start_ms"] is not None \
                                and abs(m["start_ms"] - claim["start_ms"]) <= 10 * 60_000:
                            overlap.append(rid)
            topic_breakdown[topic] = {
                "label": label(topic), "confirmed_recordings_with_topic": len(with_topic),
                "within_10_minutes_of_commute_statement": len(set(overlap)),
                "possible_recordings_with_topic": len([rid for rid in possible if any(m["topic"] == topic for m in by_recording[rid])]),
                "recording_ids": sorted(with_topic),
                "evidence": [mention_evidence(m) for rid in with_topic for m in by_recording[rid] if m["topic"] == topic][:12],
            }
    who = subject or "anyone"
    noun = {"driving_to_work": "commuting to work", "driving_from_work": "driving home from work"}.get(
        activity, activity.replace("_", " "))
    driving = sum(1 for items in confirmed.values() if any(
        "driv" in f"{row['predicate']} {row['description']} {row['quote']}".casefold() for row in items))
    one = len(confirmed) == 1
    text = (f"{len(confirmed)} {'recording contains' if one else 'recordings contain'} a present-tense first-person statement "
            f"of {who} {noun} (confirmed), forming about {len(trips)} distinct {'trip' if len(trips) == 1 else 'trips'}; "
            f"{len(possible)} more {'is a possible match' if len(possible) == 1 else 'are possible matches'}.")
    if activity == "driving_to_work" and confirmed:
        text += f" {driving} of {len(confirmed)} confirmed say driving explicitly; any others say 'on my way to work'."
    if topic_breakdown:
        parts = [f"{info['label']}: {info['confirmed_recordings_with_topic']} of the confirmed recordings"
                 for info in topic_breakdown.values()]
        text += " Topic co-occurrence in the same recording — " + "; ".join(parts) + "."
    cited = [items[0] for items in confirmed.values()] + [items[0] for items in possible.values()]
    cited.sort(key=lambda row: row["stamp_local"] or "")
    return result(text, "supported" if confirmed else "unknown", cited[:60],
                  confidence=0.8 if confirmed else 0.0,
                  unit="distinct recordings; trips cluster one sender's confirmed recordings within 3 hours",
                  confirmed=len(confirmed), possible=len(possible), distinct_trips=len(trips),
                  confirmed_driving_explicit=driving if activity == "driving_to_work" else None,
                  confirmed_recording_ids=sorted(confirmed), possible_recording_ids=sorted(possible),
                  topics=topic_breakdown, excluded=excluded[:60],
                  count_definition=("Confirmed: a first-person, present-tense report of the activity in the recording "
                                    "(rule match or model claim with modality actual and time 'now'). Possible: "
                                    "'on my way to work' without a travel mode, or a recent but not current report. "
                                    "Excluded: habitual, past, future, hypothetical, driving home, or passenger statements."),
                  coverage=coverage_note(db, plan),
                  limitations=["Rule matches cover all recordings but only explicit phrasings; model claims cover "
                               "processed recordings only.",
                               "A commute that was never mentioned cannot be counted."])


def topics_during_activity(db, plan):
    activity = plan.activity or "driving"
    related = ("driving", "driving_to_work", "driving_from_work") if activity == "driving" else (activity,)
    marks = ",".join("?" * len(related))
    rows = claims(db, plan, kinds=["activity"], modalities=["actual"], relations=["now"],
                  extra=f"(c.category IN ({marks}) OR c.activity IN ({marks}))", extra_params=[*related, *related])
    recordings = sorted({row["recording_id"] for row in rows})
    if not recordings:
        return result(f"No recordings with a current report of {activity.replace('_', ' ')} in scope.", "unknown",
                      coverage=coverage_note(db, plan))
    all_recordings = scope_recordings(db, plan)
    mentions = topic_rows(db, plan, list(TAXONOMY))
    by_topic, base = defaultdict(set), defaultdict(set)
    chosen = set(recordings)
    tautological = {"vehicles_driving"} if activity in {"driving", "driving_to_work", "driving_from_work"} else set()
    for m in mentions:
        if m["topic"] in tautological:
            continue  # The activity's own vocabulary is not a discussion subject.
        base[m["topic"]].add(m["recording_id"])
        if m["recording_id"] in chosen:
            by_topic[m["topic"]].add(m["recording_id"])
    total = max(1, len(all_recordings))
    ranking = []
    for topic, rids in by_topic.items():
        share = len(rids) / len(chosen)
        baseline = len(base[topic]) / total
        ranking.append({"topic": topic, "label": label(topic), "recordings": len(rids),
                        "share_of_activity_recordings": round(share, 3), "share_of_all_recordings": round(baseline, 3),
                        "lift": round(share / baseline, 2) if baseline else None})
    ranking.sort(key=lambda item: (-item["recordings"], item["topic"]))
    top = ranking[:8]
    text = (f"Across {len(chosen)} recordings with a current {activity.replace('_', ' ')} report, the most frequent "
            "topics are " + "; ".join(f"{t['label']} ({t['recordings']} recordings, {t['share_of_activity_recordings']:.0%} "
                                       f"vs {t['share_of_all_recordings']:.0%} of all recordings)" for t in top[:6]) + ".")
    return result(text, "supported", rows[:30], confidence=0.7, items=ranking,
                  unit="recordings with at least one topic mention",
                  count_definition="A recording counts once per topic if a keyword or model topic label occurs anywhere in it. "
                                   "Lift compares the topic's share among activity recordings with its share among all "
                                   "recordings in scope.",
                  coverage=coverage_note(db, plan),
                  limitations=["Topics are counted per recording, not per minute of the drive.",
                               "Model topic labels exist only for processed recordings; keyword topics cover all."])


# ---------------------------------------------------------------- topics over time

def monthly(db, plan, topic, *, methods=None):
    rows = topic_rows(db, plan, [topic], methods=methods)
    recs = scope_recordings(db, plan)
    totals = Counter(stamp_part(row["stamp_local"], 7) for row in recs if row["stamp_local"])
    hours = Counter()
    for row in recs:
        if row["stamp_local"]:
            hours[stamp_part(row["stamp_local"], 7)] += (row["duration_ms"] or 0) / 3_600_000
    hits, mentions = defaultdict(set), Counter()
    for row in rows:
        if not row["stamp_local"]:
            continue  # Undated recordings count toward totals but cannot be placed in a month.
        month = stamp_part(row["stamp_local"], 7)
        hits[month].add(row["recording_id"])
        mentions[month] += 1
    return rows, totals, hits, mentions, hours


def topic_frequency(db, plan):
    topic = plan.topic
    rows, totals, hits, mentions, hours = monthly(db, plan, topic)
    if not rows:
        return result(f"No mentions of {label(topic)} in scope.", "unknown", coverage=coverage_note(db, plan))
    session_of = sessions(db)
    spans = defaultdict(list)
    for row in rows:
        if row["start_ms"] is not None and row["end_ms"] is not None:
            spans[(stamp_part(row["stamp_local"], 4), row["recording_id"])].append((row["start_ms"], row["end_ms"]))
    minutes = Counter()
    for (year, _), intervals in spans.items():
        total, stop = 0, 0
        for start, end in sorted(intervals):
            if stop < end:
                total += end - max(start, stop)
                stop = end
        minutes[year] += total / 60000
    years = defaultdict(lambda: {"recordings_with_topic": 0, "recordings": 0, "mentions": 0, "sessions": set()})
    for month in totals:
        years[month[:4]]["recordings"] += totals[month]
    for month, rids in hits.items():
        y = years[month[:4]]
        y["recordings_with_topic"] += len(rids)
        y["mentions"] += mentions[month]
        y["sessions"].update(session_of.get(rid) for rid in rids)
    by_year = [{"year": year, **{k: v for k, v in data.items() if k != "sessions"}, "sessions": len(data["sessions"]),
                "tagged_minutes": round(minutes[year], 1),
                "share": round(data["recordings_with_topic"] / data["recordings"], 3) if data["recordings"] else None}
               for year, data in sorted(years.items())]
    months = [{"month": m, "recordings_with_topic": len(hits[m]), "recordings": totals[m], "mentions": mentions[m],
               "share": round(len(hits[m]) / totals[m], 3) if totals[m] else None,
               "per_10_hours": round(mentions[m] / hours[m] * 10, 2) if hours[m] else None} for m in sorted(totals)]
    eligible = [m for m in months if m["recordings"] >= 5]
    by_count = sorted(months, key=lambda m: (-m["recordings_with_topic"], m["month"]))[:3]
    by_share = sorted(eligible, key=lambda m: (-(m["share"] or 0), m["month"]))[:3]
    who = plan.speaker or "the speakers in scope"
    text = (f"{label(topic)} appears in {len({r['recording_id'] for r in rows})} recordings by {who}. Peak months by number "
            f"of recordings: " + ", ".join(f"{m['month']} ({m['recordings_with_topic']} of {m['recordings']})" for m in by_count) + ("" if by_count else "none dated")
            + ". Peak months by share of that month's recordings (months with at least 5 recordings): "
            + ", ".join(f"{m['month']} ({m['share']:.0%})" for m in by_share) + ". By year: "
            + ", ".join(f"{y['year']} {y['recordings_with_topic']}/{y['recordings']}" for y in by_year if y["recordings"]) + ".")
    seen, cited = set(), []
    for row in rows:
        if stamp_part(row["stamp_local"], 7) in {m["month"] for m in by_count} and row["recording_id"] not in seen:
            seen.add(row["recording_id"])
            cited.append(mention_evidence(row))
    return result(text, "supported", evidence_items=cited[:30], confidence=0.75, by_year=by_year, by_month=months,
                  count_definition="Recordings with at least one keyword or model topic mention; shares divide by all "
                                   "recordings in scope for that month or year. Mentions count tagged segments. Tagged "
                                   "minutes are the union of timed tagged spans, a lower bound on discussion time.",
                  coverage=coverage_note(db, plan),
                  limitations=["A keyword mention shows the subject came up, not that it was the main topic.",
                               "Months with few recordings have unstable shares."])


def topic_statements(db, plan):
    topic = plan.topic
    mentions = topic_rows(db, plan, [topic])
    rows = claims(db, plan, topic=topic, subject=plan.subject if plan.subject else None)
    if not mentions and not rows:
        return result(f"No mentions of {label(topic)} found in scope.", "unknown", coverage=coverage_note(db, plan))
    per_recording = defaultdict(list)
    for m in mentions:
        per_recording[m["recording_id"]].append(m)
    stance = Counter(row["stance"] for row in rows if row["kind"] == "belief")
    beliefs = [row for row in rows if row["kind"] in {"belief", "disagreement", "interest"}]
    text = (f"{label(topic)} comes up in {len(per_recording)} recordings by {plan.speaker or 'anyone'} in "
            f"{window_text(plan.start, plan.end)} ({len(mentions)} tagged passages).")
    if beliefs:
        text += (f" Extracted positions: {len(beliefs)} statements"
                 + (" (" + ", ".join(f"{k} {v}" for k, v in stance.items() if k) + ")" if stance else "")
                 + "; read each quote in context because questions, quotations, and arguments explored are not endorsements.")
    else:
        text += " No explicit position statement on this topic was extracted in this scope; the quotes below are mentions."
    items = [evidence(row) for row in beliefs[:20]]
    cued = 0
    for rid, ms in sorted(per_recording.items(), key=lambda kv: kv[1][0]["stamp_local"] or ""):
        # Prefer the passage where the speaker states a view ("I think", "I don't believe") over a passing mention.
        best = next((m for m in ms if OPINION_CUE.search(m["quote"])), ms[0])
        item = mention_evidence(best)
        if best is not ms[0] or OPINION_CUE.search(best["quote"]):
            item["opinion_cue"] = True
            item["evidence_type"] = "topic keyword with a first-person opinion cue (direction not classified)"
            cued += 1
        items.append(item)
    items.sort(key=lambda i: (not i.get("opinion_cue") and "claim_id" not in i, i.get("date") or ""))
    if cued:
        text += f" {cued} of the recordings contain a first-person opinion cue next to the topic; those quotes are listed first."
    return result(text, "supported" if beliefs else "partially supported", evidence_items=items[:60],
                  confidence=strength(beliefs) if beliefs else 0.5, coverage=coverage_note(db, plan),
                  mention_recordings=len(per_recording))


OPINION_CUE = re.compile(r"\b(?:i think|i believe|i don'?t think|i don'?t believe|i feel like|in my opinion|"
                         r"i agree|i disagree|i doubt|to me|my view|i would say|i'?d say|i'?m not sure)\b", re.I)
QUALIFIER = re.compile(r"\b(?:can'?t say|cannot say|can'?t prove|cannot prove|can'?t be sure|not (?:completely |totally )?sure|"
                       r"i don'?t know if|i'?m (?:on the fence|torn)|it'?s possible that|i could be wrong|agnostic)\b", re.I)
POSITIVE_WORDS = re.compile(r"\b(?:not|no|n't|doesn't|don't|isn't|aren't|illusion|lack|without|never|nonexist\w*)\b", re.I)


def position(row):
    """+1 affirms the topic's proposition, -1 denies it, 0 qualified or uncertain. Derived, not extracted."""
    sign = {"endorses": 1, "rejects": -1}.get(row["stance"], 0)
    if sign == 0:
        return 0
    negated = bool(POSITIVE_WORDS.search(f"{row['object']} {row['description']}"))
    return -sign if negated else sign


def spread_evidence(rows, judged, per_year=8, limit=48):
    """Every statement in a judged pair, then the strongest per year from distinct recordings, in date order,
    so a long history is not cut off after its first months."""
    paired = {r["source_id"] for r in judged} | {r["target_id"] for r in judged}
    chosen = [row for row in rows if row["id"] in paired]
    buckets = defaultdict(list)
    for row in sorted(rows, key=lambda r: -r["confidence"]):
        bucket = buckets[stamp_part(row["stamp_local"], 4)]
        if row["id"] not in paired and len(bucket) < per_year and row["recording_id"] not in {b["recording_id"] for b in bucket}:
            bucket.append(row)
    chosen += [row for bucket in buckets.values() for row in bucket]
    return sorted(chosen, key=lambda r: (r["stamp_local"] or "", r["start_ms"] or 0))[:limit]


def stance_evolution(db, plan):
    topic = plan.topic
    rows = claims(db, plan, kinds=["belief", "disagreement"], topic=topic, subject=plan.subject)
    mentions = topic_rows(db, plan, [topic])
    years = Counter(stamp_part(m["stamp_local"], 4) for m in {m["recording_id"]: m for m in mentions}.values())
    if not rows:
        return result(f"No extracted position statements about {label(topic)}; {len(mentions)} keyword mentions exist.",
                      "unknown" if not mentions else "partially supported",
                      evidence_items=[mention_evidence(m) for m in mentions[:20]], coverage=coverage_note(db, plan),
                      mentions_by_year=dict(sorted(years.items())))
    timeline = [{"date": stamp_part(row["stamp_local"], 10), "stance": row["stance"], "statement": row["description"],
                 "claim_id": row["id"], "speaker": row["sender"]} for row in rows]
    ids = [row["id"] for row in rows]
    marks = ",".join("?" * len(ids))
    judged = db.execute(f"""
        SELECT cr.classification,cr.detail,cr.source_id,cr.target_id,a.description AS first,b.description AS second,
               substr(ra.stamp_local,1,10) AS first_date,substr(rb.stamp_local,1,10) AS second_date
        FROM claim_relation cr JOIN claim a ON a.id=cr.source_id JOIN claim b ON b.id=cr.target_id
        JOIN recording ra ON ra.id=a.recording_id JOIN recording rb ON rb.id=b.recording_id
        WHERE cr.relation='stance_change' AND cr.source_id IN ({marks}) AND cr.target_id IN ({marks})
          AND cr.revision=(SELECT max(revision) FROM claim_relation WHERE revision LIKE 'reconcile-%')
        ORDER BY rb.stamp_local
    """, (*ids, *ids)).fetchall()
    changes = [{"from": {"date": r["first_date"], "statement": r["first"]},
                "to": {"date": r["second_date"], "statement": r["second"]}, "classification": r["classification"]}
               for r in judged]
    # Model claims can flatten a hedge into a plain position; transcript cues near topic mentions are listed too.
    qualifiers = []
    for m in mentions:
        before = db.execute("SELECT text FROM segment WHERE version=? AND ordinal BETWEEN ? AND ? ORDER BY ordinal",
                            (m["version"], m["ordinal"] - 1, m["ordinal"] + 1)).fetchall()
        window = " ".join(r["text"] for r in before)
        if QUALIFIER.search(window):
            item = mention_evidence(m)
            item["evidence_type"] = "transcript cue for a qualified or uncertain position (rule)"
            qualifiers.append(item)
    by_year = Counter(entry["date"].split("-")[0] for entry in timeline)
    stances = Counter(entry["stance"] for entry in timeline)
    text = (f"{len(rows)} position statements about {label(topic)} by {plan.subject or 'speakers in scope'} from "
            f"{timeline[0]['date']} to {timeline[-1]['date']} (by year: "
            + ", ".join(f"{y} {c}" for y, c in sorted(by_year.items())) + "; stance labels relative to each statement: "
            + ", ".join(f"{k} {v}" for k, v in stances.most_common() if k) + ").")
    kinds = Counter(change["classification"] for change in changes)
    if changes:
        text += (" Model-judged changes between statements on the same proposition: "
                 + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in kinds.most_common()) + "; the pairs are listed below.")
    else:
        text += (" No pair of statements on the same proposition was judged a change or contradiction; that is not "
                 "proof the view never changed, only that no conflicting pair was found.")
    if qualifiers:
        text += (f" {len(qualifiers)} passages near the topic contain hedging cues (\"can't say\", \"can't prove\", "
                 f"\"not sure\"), first on {qualifiers[0]['date'][:10]}; read them for qualifications the statements omit.")
    text += " Keyword mentions by year: " + ", ".join(f"{y} {c}" for y, c in sorted(years.items())) + "."
    return result(text, "supported" if len(rows) >= 2 else "partially supported",
                  evidence_items=[evidence(row) for row in spread_evidence(rows, judged)] + qualifiers[:15],
                  confidence=strength(rows),
                  timeline=timeline, changes=changes, mentions_by_year=dict(sorted(years.items())),
                  coverage=coverage_note(db, plan),
                  limitations=["Stance labels are relative to each statement's own wording, so they are not summed "
                               "into a single direction.", "Changes come from model-judged pairs of statements on the "
                               "same proposition (conversation-archive reconcile).",
                               "Arguments explored for discussion can read like positions."])


def disagreements(db, plan):
    rows = claims(db, plan, kinds=["disagreement"])
    session_of = sessions(db)
    groups = defaultdict(list)
    for row in rows:
        topic = row["category"] if row["category"] in TAXONOMY else (json.loads(row["topics"] or "[]") or ["unclassified"])[0]
        groups[topic].append(row)
    summary = []
    for topic, items in groups.items():
        summary.append({"topic": topic, "label": label(topic) if topic in TAXONOMY else "Unclassified",
                        "statements": len(items), "sessions": len({session_of.get(r["recording_id"]) for r in items}),
                        "speakers": dict(Counter(r["sender"] for r in items)),
                        "first": stamp_part(items[0]["stamp_local"], 10), "last": stamp_part(items[-1]["stamp_local"], 10)})
    summary.sort(key=lambda s: (-s["sessions"], -s["statements"]))
    repeated = [s for s in summary if s["sessions"] >= 2]
    if not rows:
        return result("No disagreement statements extracted in scope.", "unknown", coverage=coverage_note(db, plan))
    text = (f"{len(rows)} explicit disagreement statements in {len({session_of.get(r['recording_id']) for r in rows})} "
            f"conversation sessions. Subjects disputed in at least two separate sessions: "
            + ("; ".join(f"{s['label']} ({s['sessions']} sessions, {s['first']} to {s['last']})" for s in repeated[:10])
               or "none") + ".")
    return result(text, "supported" if repeated else "partially supported", rows[:50], items=summary,
                  count_definition="Sessions are exchanges in one conversation with gaps under 12 hours. A subject is "
                                   "'repeated' when disagreement statements about it occur in two or more sessions.",
                  coverage=coverage_note(db, plan),
                  limitations=["Only explicit disagreement is extracted; implicit differences of opinion are not."])


# ---------------------------------------------------------------- events

def similar_key(row):
    words = [w for w in re.findall(r"[a-z0-9']+", f"{row['predicate']} {row['object']}".casefold())
             if w not in {"a", "an", "the", "to", "at", "in", "of", "for", "his", "her", "my", "their"}]
    return row["subject"], " ".join(words[:6])


def grouped_events(rows):
    groups = {}
    for row in rows:
        key = similar_key(row)
        groups.setdefault(key, []).append(row)
    output = []
    for (subject, _), items in groups.items():
        first = items[0]
        output.append({"subject": subject, "description": first["description"], "kind": first["kind"],
                       "importance": first["importance"], "when": time_label(first),
                       "recordings": len({r["recording_id"] for r in items}), "claim_ids": [r["id"] for r in items][:8],
                       "first_mentioned": min(stamp_part(r["stamp_local"], 10) for r in items)})
    return output


def midpoint_within(row, start, end):
    """An approximate interval belongs to a period when most of it falls there, not when it merely touches it."""
    if not row["earliest"] or not row["latest"]:
        return False
    lo, hi = date.fromisoformat(row["earliest"][:10]), date.fromisoformat(row["latest"][:10])
    middle = (lo + (hi - lo) / 2).isoformat()
    return (not start or middle >= start) and (not end or middle < end)


def events_in_period(db, plan):
    start, end = window_of(plan)
    rows = claims(db, plan, kinds=EVENTFUL, subject=plan.subject, modalities=["actual"], importance=["high"],
                  window=(start, end), recorded=False, order=f"{EARLIEST},r.stamp_local")
    if start or not end:
        rows = [row for row in rows if (row["precision"] or "") not in {"before recording", "after recording",
                                                                        "holds at recording"}
                and midpoint_within(row, start, end)]
    else:
        # "Before YEAR": anything that certainly ended before then, even if its start is unknown.
        rows = claims(db, plan, kinds=EVENTFUL, subject=plan.subject, modalities=["actual", "habitual_past"],
                      importance=["high", "medium"], recorded=False, order=f"{LATEST},r.stamp_local",
                      extra=f"{LATEST} IS NOT NULL AND {LATEST}<=?", extra_params=[end])
    if not rows:
        return result(f"No high-significance dated events in {window_text(start, end)} among extracted claims.",
                      "unknown", coverage=coverage_note(db, plan, recorded=False))
    events = grouped_events(rows)
    events.sort(key=lambda e: (-e["recordings"], e["first_mentioned"]))
    people = Counter(e["subject"] for e in events)
    text = (f"{len(events)} distinct high-significance events dated within {window_text(start, end)} "
            f"({', '.join(f'{p} {c}' for p, c in people.most_common(5))}). Most corroborated: "
            + "; ".join(f"{e['subject']}: {e['description']} [{e['when']}; {e['recordings']} recordings]"
                        for e in events[:6]) + ".")
    return result(text, "supported", rows[:60], items=events,
                  count_definition="Significance is the model's label (high); similar statements by subject, predicate "
                                   "and object are grouped and counted by supporting recordings.",
                  coverage=coverage_note(db, plan, recorded=False),
                  limitations=["Significance labels are model judgments, not facts.",
                               "Events dated only by 'before the recording' are excluded from period lists."])


def undated_events(db, plan):
    rows = claims(db, plan, kinds=EVENTFUL, subject=plan.subject, modalities=["actual", "habitual_past"],
                  relations=["past"], importance=["high", "medium"],
                  extra="coalesce(json_extract(c.correction_payload,'$.precision'),t.precision) IN ('before recording','unknown')")
    if not rows:
        return result("No undated historical events among extracted claims.", "unknown", coverage=coverage_note(db, plan))
    events = grouped_events(rows)
    events.sort(key=lambda e: (e["importance"] != "high", -e["recordings"], e["first_mentioned"]))
    text = (f"{len(events)} historical events were described without a resolvable date (only 'before the recording'). "
            "Examples: " + "; ".join(f"{e['subject']}: {e['description']} (first mentioned {e['first_mentioned']})"
                                      for e in events[:8]) + ".")
    return result(text, "supported", rows[:60], items=events, coverage=coverage_note(db, plan),
                  limitations=["Age or life-stage expressions ('when I was 18') are kept verbatim and left undated."])


def retrospective_events(db, plan):
    rows = claims(db, plan, kinds=EVENTFUL, subject=plan.subject, modalities=["actual", "habitual_past"],
                  relations=["past"], importance=["high"])
    if not rows:
        return result("No high-significance retrospective events among extracted claims.", "unknown",
                      coverage=coverage_note(db, plan))
    events = grouped_events(rows)
    events.sort(key=lambda e: (-e["recordings"], e["first_mentioned"]))
    dated = sum(1 for row in rows if row["earliest"])
    text = (f"{len(events)} high-significance events were described in retrospect ({dated} of {len(rows)} statements "
            "carry a resolvable date). Most retold: " + "; ".join(
                f"{e['subject']}: {e['description']} [{e['when']}; {e['recordings']} recordings]" for e in events[:8]) + ".")
    return result(text, "supported", rows[:60], items=events, coverage=coverage_note(db, plan))


def statements_about_period(db, plan):
    rows = claims(db, plan, subject=None, window=(plan.event_start, plan.event_end), recorded=True,
                  relations=["past", "recent", "ongoing", "now"], order=f"r.stamp_local,c.start_ms")
    if plan.speaker:
        rows = [row for row in rows if row["sender"].split(" ")[0] == plan.speaker]
    if not rows:
        return result(f"No statements recorded in {window_text(plan.start, plan.end)} about events in "
                      f"{window_text(plan.event_start, plan.event_end)}.", "unknown", coverage=coverage_note(db, plan))
    text = (f"{len(rows)} statements recorded in {window_text(plan.start, plan.end)} describe events dated within "
            f"{window_text(plan.event_start, plan.event_end)}: " + "; ".join(
                f"{row['description']} [said {stamp_part(row['stamp_local'], 10)}; {time_label(row)}]" for row in rows[:6]) + ".")
    return result(text, "supported", rows[:60], coverage=coverage_note(db, plan),
                  count_definition="Recording date filters when it was said; the claim's event interval must overlap "
                                   "the event period and be bounded on both sides.")


GENERIC = {"become", "became", "get", "got", "start", "started", "first", "begin", "began", "happen", "happened",
           "interested", "interest", "go", "went", "do", "did", "make", "made", "take", "took", "move", "moved"}


def when_lookup(db, plan):
    terms = [t.strip('"') for t in plan.match.split(" OR ") if t]
    content = [t for t in terms if t not in GENERIC] or terms
    if not content:
        return None
    where, params = scope(plan, dates=plan.time_axis == "recording")
    ids = []
    # All content words, then the last two and the last one (usually the object, such as "license"): the
    # union finds an actual event phrased differently from plans and interests that repeat the question's words.
    for group in (content, content[-2:], content[-1:]):
        for row in db.execute(f"""
            SELECT c.id FROM claim_fts f JOIN claim c ON c.rowid=f.rowid
            JOIN extraction_run x ON x.revision=c.revision AND x.active=1 JOIN recording r ON r.id=c.recording_id
            WHERE claim_fts MATCH ? AND {where} ORDER BY bm25(claim_fts) LIMIT 60
        """, (" AND ".join(f'"{t}"' for t in group), *params)):
            if row[0] not in ids:
                ids.append(row[0])
    if not ids:
        return None
    marks = ",".join("?" * len(ids))
    plan_copy = plan
    rows = claims(db, plan_copy, subject=plan.subject, recorded=False, extra=f"c.id IN ({marks})", extra_params=ids,
                  order=f"c.modality<>'actual',c.kind NOT IN ('event','education','employment','relationship','location'),"
                        f"{EARLIEST} IS NULL,{EARLIEST},r.stamp_local")
    if not rows:
        return None

    def matched(row):
        text = f"{row['predicate']} {row['object']} {row['description']}".casefold()
        return sum(term in text for term in content)

    best = max(matched(row) for row in rows)
    rows = [row for row in rows if matched(row) == best]  # Only claims that match as much of the question as any.
    dated = [row for row in rows if row["earliest"] or row["latest"]]
    text = (f"{len(rows)} matching statements about {plan.subject or 'people in the archive'}. "
            + "; ".join(f"{row['description']} — {time_label(row)} (said {stamp_part(row['stamp_local'], 10)})" for row in (dated or rows)[:5]) + ".")
    return result(text, "supported" if dated else "partially supported", rows[:40], coverage=coverage_note(db, plan),
                  limitations=["Matches structured claims by words in the question; transcript search below can find more."])


CONTENT_STOP = {"ever", "really", "actually", "say", "said", "says", "think", "thought", "tell", "told", "mention",
                "mentioned", "about", "did", "does", "has", "have", "had", "was", "were", "is", "the", "that", "who",
                "believe", "believed", "claimed", "talked"}


def content_terms(plan):
    terms = [t.strip('"') for t in plan.match.split(" OR ") if t]
    return [t for t in terms if t not in CONTENT_STOP and t not in GENERIC] or terms


def claim_search(db, plan, terms, *, limit=120):
    """Claims matching all terms, then the last two terms (usually the object), via the claim index."""
    where, params = scope(plan, dates=plan.time_axis == "recording")
    for group in (terms, terms[-2:], terms[-1:]):
        if not group:
            continue
        ids = [row[0] for row in db.execute(f"""
            SELECT c.id FROM claim_fts f JOIN claim c ON c.rowid=f.rowid
            JOIN extraction_run x ON x.revision=c.revision AND x.active=1 JOIN recording r ON r.id=c.recording_id
            WHERE claim_fts MATCH ? AND {where} ORDER BY bm25(claim_fts) LIMIT ?
        """, (" AND ".join(f'"{t}"' for t in group), *params, limit))]
        if ids:
            return ids, group
    return [], []


def who_said(db, plan):
    terms = content_terms(plan)
    ids, used = claim_search(db, plan, terms)
    rows = claims(db, plan, recorded=True, extra=f"c.id IN ({','.join('?' * len(ids))})", extra_params=ids,
                  order="r.stamp_local") if ids else []
    if not rows:
        return None
    speakers = Counter(row["sender"] for row in rows)
    subjects = Counter(row["subject"] for row in rows)
    first = rows[0]
    text = (f"Statements matching '{' '.join(used)}' were said by " + ", ".join(f"{s} ({c})" for s, c in speakers.most_common())
            + f"; earliest {stamp_part(first['stamp_local'], 10)} by {first['sender']}: \"{first['quote'][:160]}\". "
            + "The people they are about: " + ", ".join(f"{s} ({c})" for s, c in subjects.most_common(4))
            + ". Speaker means who recorded the message; 'about' is whom the statement concerns.")
    return result(text, "supported", rows[:40], speakers=dict(speakers), about=dict(subjects),
                  coverage=coverage_note(db, plan))


def said_about_person(db, plan):
    person = plan.about
    known = db.execute("SELECT 1 FROM entity WHERE type='person' AND lower(name)=lower(?)", (person,)).fetchone() or \
        db.execute("SELECT 1 FROM active_claim WHERE subject=? OR subject LIKE ? LIMIT 1", (person, person + "'s %")).fetchone()
    if person not in active().names.values() and not known:
        return None  # Not a known person; transcript search handles it.
    speakers = plan.people or []
    terms = [t for t in content_terms(plan) if t.casefold() != person.casefold()]
    extra = "(c.subject=? OR c.subject LIKE ? OR c.object=? OR c.description LIKE ?)"
    params = [person, person + "'s %", person, f"%{person}%"]
    if speakers:
        extra += f" AND substr(r.sender,1,instr(r.sender || ' ',' ')-1) IN ({','.join('?' * len(speakers))})"
        params += speakers
    rows = claims(db, plan, recorded=True, extra=extra, extra_params=params, order="r.stamp_local")
    focus = [row for row in rows if any(t in f"{row['description']} {row['object']} {row['predicate']}".casefold()
                                        for t in terms)] if terms else []
    if not rows:
        return result(f"No extracted statements by {', '.join(speakers) or 'anyone'} about {person} in scope.",
                      "unknown", coverage=coverage_note(db, plan))
    by_speaker = Counter(row["sender"] for row in rows)
    kinds = Counter(row["kind"] for row in rows)
    shown = focus or rows
    text = (f"{len(rows)} statements about {person} by " + ", ".join(f"{s} ({c})" for s, c in by_speaker.most_common())
            + f", recorded {stamp_part(rows[0]['stamp_local'], 10)} to {stamp_part(rows[-1]['stamp_local'], 10)} ("
            + ", ".join(f"{k} {v}" for k, v in kinds.most_common(5)) + ").")
    if terms:
        text += (f" {len(focus)} of them mention {' '.join(terms)}." if focus else
                 f" None mention {' '.join(terms)}; all statements about {person} are listed.")
    text += " Each card shows who said it (speaker) separately from whom it concerns."
    return result(text, "supported", shown[:60], by_speaker=dict(by_speaker), coverage=coverage_note(db, plan))


RELATION_WORDS = {
    "work": ("work", "job", "employ", "hired", "shift"), "job": ("work", "job", "employ", "hired"),
    "live": ("live", "lived", "living", "moved", "move", "resid", "stay"), "move": ("moved", "move", "relocat", "live"),
    "married": ("marri", "wife", "husband", "wedding", "spouse", "elope"), "marry": ("marri", "wife", "husband", "wedding"),
    "date": ("dating", "dated", "girlfriend", "boyfriend", "partner"), "study": ("stud", "class", "school", "degree"),
    "attend": ("attend", "school", "college", "class", "graduat"), "visit": ("visit", "went", "trip", "travel"),
    "buy": ("bought", "buy", "purchas"), "sell": ("sold", "sell"), "quit": ("quit", "left", "resign"),
}


def verify(db, plan):
    """Yes/no questions: supporting, opposing, and prospective statements are reported separately.

    A statement counts only if it is about the person (as subject or object) and expresses the question's
    relation (work, live, married...) and object; mentioning the same words in another sense does not count."""
    person = plan.subject
    terms = [t for t in content_terms(plan) if (person or "").casefold() != t.casefold()]
    relation = next(((verb, words) for verb, words in RELATION_WORDS.items() if verb in terms), None)
    objects = [t for t in terms if not relation or t != relation[0]]
    ids, used = claim_search(db, plan, objects or terms)
    extra = f"c.id IN ({','.join('?' * len(ids))})"
    params = list(ids)
    if person:
        extra += " AND (c.subject=? OR c.object=?)"
        params += [person, person]
    rows = claims(db, plan, recorded=False, extra=extra, extra_params=params, order="r.stamp_local") if ids else []

    def matches(row):
        text = f"{row['predicate']} {row['object']} {row['description']}".casefold()
        if relation and not any(word in text for word in relation[1]):
            return False
        return all(term in text for term in objects) if objects else True

    rows = [row for row in rows if matches(row)]
    if relation:  # Strongest first: the relation stated in the predicate itself ("married", "works at").
        rows.sort(key=lambda row: not any(word in (row["predicate"] or "").casefold() for word in relation[1]))
    opinions = {"belief", "interest", "emotion", "goal", "disagreement"}  # Views about a thing are not the thing.
    support = [row for row in rows if row["modality"] in ASSERTED and row["kind"] not in opinions]
    against = [row for row in rows if row["modality"] == "negated" and row["kind"] not in opinions]
    prospective = [row for row in rows if row["modality"] in PROSPECTIVE or (row["kind"] == "goal")]
    asked = " ".join(terms)
    if support:
        status, text = "supported", (f"Yes, according to {len(support)} statements in {len({r['recording_id'] for r in support})} "
                                     f"recordings, e.g. {support[0]['description']} ({time_label(support[0])}).")
    elif against:
        status, text = "contradicted", (f"The evidence points the other way: {len(against)} statements deny it, e.g. "
                                        f"{against[0]['description']} (recorded {stamp_part(against[0]['stamp_local'], 10)}).")
    elif prospective:
        status, text = "unknown", (f"Only plans, possibilities, or questions were found ({len(prospective)}), e.g. "
                                   f"{prospective[0]['description']}. That is not evidence it happened.")
    else:
        return result(f"No extracted statement says {person or 'anyone'} {asked}. This is missing evidence, not evidence "
                      "against; transcript passages with these words are listed below for review.", "unknown",
                      coverage=coverage_note(db, plan, recorded=False))
    if support and against:
        text += f" {len(against)} other statements deny it; both are listed."
    return result(text, status, (support + against + prospective)[:40], supporting=len(support), opposing=len(against),
                  prospective=len(prospective), coverage=coverage_note(db, plan, recorded=False),
                  count_definition="Statements about the person (subject or object) that express the asked relation. "
                                   "Supporting: asserted. Opposing: negated. Prospective: planned, possible, "
                                   "hypothetical, desired, or asked.")


def conflicts(db, plan):
    where, params = scope(plan)
    rows = db.execute(f"""
        SELECT cr.*,a.description AS source_description,b.description AS target_description,
               a.recording_id AS source_recording,b.recording_id AS target_recording
        FROM claim_relation cr JOIN active_claim a ON a.id=cr.source_id JOIN active_claim b ON b.id=cr.target_id
        JOIN recording r ON r.id=b.recording_id
        WHERE cr.revision=(SELECT max(revision) FROM claim_relation WHERE revision LIKE 'reconcile-%')
          AND cr.relation IN ('stance_change','status_conflict','date_conflict') AND {where}
        ORDER BY cr.relation,cr.classification
    """, params).fetchall()
    if not rows:
        return result("No conflicting claims detected among extracted claims in scope. Run 'conversation-archive reconcile' after "
                      "extraction to refresh conflict detection. Absence of detected conflicts is not evidence of "
                      "agreement; only matching propositions are compared.", "unknown", coverage=coverage_note(db, plan))
    qualifications = [row for row in rows if row["classification"] == "qualification"]
    rows = [row for row in rows if row["classification"] != "qualification"]
    by_class = Counter(row["classification"] for row in rows)
    ids = list({row["source_id"] for row in rows} | {row["target_id"] for row in rows})[:120]
    marks = ",".join("?" * len(ids))
    cited = claims(db, plan, extra=f"c.id IN ({marks})", extra_params=ids, recorded=False)
    pairs = [{"relation": row["relation"], "classification": row["classification"], "source_id": row["source_id"],
              "target_id": row["target_id"], "source": row["source_description"], "target": row["target_description"],
              "detail": json.loads(row["detail"] or "{}")} for row in rows]
    text = (f"{len(rows)} pairs of claims conflict or change: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in by_class.most_common())
            + f". A further {len(qualifications)} later statements qualify an earlier one without contradicting it. "
            "Earlier and later statements are both kept; nothing is overwritten. Conflicts are judged only between "
            "statements on the same proposition by the same person.")
    return result(text, "supported", cited[:60], items=pairs[:200], coverage=coverage_note(db, plan),
                  count_definition="Pairs come from 'conversation-archive reconcile': opposite positions on the same proposition by "
                                   "one person, non-overlapping explicit dates for a matching event, or a statement and "
                                   "its negation. Repeated mentions within a recording are not counted as conflicts.")


def person_profile(db, plan):
    name = plan.subject
    rows = claims(db, plan, recorded=False, order="r.stamp_local",
                  extra="(c.subject=? OR c.subject LIKE ? OR c.object=? OR c.description LIKE ?)",
                  extra_params=[name, name + "'s %", name, f"%{name}%"])
    if not rows:
        return None
    relations = [row for row in rows if row["kind"] in {"relationship", "identity"}]
    about = Counter(row["kind"] for row in rows)
    first, last = stamp_part(rows[0]["stamp_local"], 10), stamp_part(rows[-1]["stamp_local"], 10)
    text = (f"{len(rows)} extracted statements mention {name}, recorded {first} to {last} "
            f"({', '.join(f'{k} {v}' for k, v in about.most_common(5))}). "
            + ("Relationship statements: " + "; ".join(row["description"].rstrip(".") for row in relations[:5]) + "."
               if relations else "No explicit relationship statement was extracted."))
    text += " Names are matched as written; a different person with the same name would be included."
    return result(text, "supported" if relations else "partially supported", (relations + rows)[:40],
                  coverage=coverage_note(db, plan, recorded=False))


def timeline_answer(db, plan):
    start, end = window_of(plan)
    rows = claims(db, plan, subject=plan.subject, kinds=EVENTFUL + ("activity",), window=(start, end), recorded=False,
                  modalities=list(ASSERTED), order=f"{EARLIEST},r.stamp_local", limit=400)
    if not rows:
        return None
    return result(f"{len(rows)} dated statements about {plan.subject or 'people in the archive'} in "
                  f"{window_text(start, end)}, ordered by event time.", "supported", rows[:120],
                  coverage=coverage_note(db, plan, recorded=False))


def interest(db, plan):
    from .longitudinal import interest_periods
    return interest_periods(db, plan)


def recurring(db, plan):
    from .longitudinal import recurring_interests
    return recurring_interests(db, plan)


HANDLERS = {
    "employment_lookup": employment, "employment_history": employment, "location_lookup": locations,
    "activity_count": activity_count, "topics_during_activity": topics_during_activity,
    "topic_frequency": topic_frequency, "topic_statements": topic_statements, "stance_evolution": stance_evolution,
    "disagreements": disagreements, "events_in_period": events_in_period, "undated_events": undated_events,
    "retrospective_events": retrospective_events, "statements_about_period": statements_about_period,
    "when_lookup": when_lookup, "conflicts": conflicts, "timeline": timeline_answer, "interest": interest,
    "recurring_interests": recurring, "person_profile": person_profile, "who_said": who_said,
    "said_about_person": said_about_person, "verify": verify,
}


def structured_answer(db, plan):
    handler = HANDLERS.get(plan.intent)
    return handler(db, plan) if handler else None
