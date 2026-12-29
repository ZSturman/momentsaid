"""Longitudinal patterns: interest periods, interests that lapse and return, and life phases.

Two period detectors are kept so they can be compared on reviewed examples:
  gap   — consecutive topic recordings closer than a maximum gap form one period (the original pilot method).
  rate  — months where the topic's share of the speaker's recordings is at least twice the speaker's overall
          share, merged across single quiet months. This accounts for uneven recording density.
A period needs at least three distinct conversation sessions. Gaps between periods count as a lapse only if
the speaker kept recording during the gap, so missing coverage is not mistaken for lost interest.
"""
from collections import Counter, defaultdict
from datetime import date

from .answers import (claims, coverage_note, evidence, label, mention_evidence, result, scope_recordings,
                      sessions, topic_rows)
from .db import stamp_part
from .participants import senders
from .topics import PATTERNS, TAXONOMY

MIN_SESSIONS = 3


def month_index(month):
    year, m = map(int, month.split("-"))
    return year * 12 + m - 1


def month_name(index):
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def series(db, plan, topic):
    rows = topic_rows(db, plan, [topic])
    recs = scope_recordings(db, plan)
    totals = Counter(stamp_part(r["stamp_local"], 7) for r in recs if r["stamp_local"])
    hits = defaultdict(set)
    for row in rows:
        if row["stamp_local"]:
            hits[stamp_part(row["stamp_local"], 7)].add(row["recording_id"])
    return rows, totals, hits


def gap_periods(rows, session_of, *, max_gap_days=28):
    dated = sorted({(stamp_part(row["stamp_local"], 10), row["recording_id"]) for row in rows if row["stamp_local"]})
    periods, current = [], []
    for day, rid in dated:
        if current and (date.fromisoformat(day) - date.fromisoformat(current[-1][0])).days > max_gap_days:
            periods.append(current)
            current = []
        current.append((day, rid))
    if current:
        periods.append(current)
    output = []
    for items in periods:
        sess = {session_of.get(rid) for _, rid in items}
        if len(sess) >= MIN_SESSIONS:
            output.append({"start": items[0][0], "end": items[-1][0], "recordings": len({rid for _, rid in items}),
                           "sessions": len(sess), "recording_ids": [rid for _, rid in items]})
    return output


def rate_periods(rows, totals, hits, session_of):
    all_recordings = sum(totals.values())
    topic_recordings = sum(len(v) for v in hits.values())
    if not all_recordings or not topic_recordings:
        return []
    baseline = topic_recordings / all_recordings
    active = sorted(month_index(m) for m in hits
                    if len(hits[m]) >= 2 and totals[m] and len(hits[m]) / totals[m] >= 2 * baseline)
    groups, current = [], []
    for index in active:
        if current and index - current[-1] > 2:
            groups.append(current)
            current = []
        current.append(index)
    if current:
        groups.append(current)
    output = []
    for group in groups:
        months = [month_name(i) for i in range(group[0], group[-1] + 1)]
        rids = {rid for m in months for rid in hits.get(m, ())}
        sess = {session_of.get(rid) for rid in rids}
        if len(sess) >= MIN_SESSIONS:
            output.append({"start": months[0], "end": months[-1], "recordings": len(rids), "sessions": len(sess),
                           "recordings_in_period": sum(totals[m] for m in months),
                           "share": round(len(rids) / max(1, sum(totals[m] for m in months)), 3),
                           "recording_ids": sorted(rids)})
    return output


def interest_periods(db, plan):
    topic = plan.topic
    rows, totals, hits = series(db, plan, topic)
    if not rows:
        return result(f"No mentions of {label(topic)} in scope.", "unknown", coverage=coverage_note(db, plan))
    session_of = sessions(db)
    by_gap = gap_periods(rows, session_of)
    by_rate = rate_periods(rows, totals, hits, session_of)
    interest_rows = claims(db, plan, kinds=["interest"], topic=topic, subject=plan.subject)
    first = stamp_part(rows[0]["stamp_local"], 10)
    text = (f"First recorded mention of {label(topic)} in scope: {first}. Rate method (share of the speaker's "
            f"recordings at least twice their overall share, at least {MIN_SESSIONS} sessions): "
            + ("; ".join(f"{p['start']} to {p['end']} ({p['recordings']} of {p['recordings_in_period']} recordings, "
                         f"{p['sessions']} sessions)" for p in by_rate) or "no sustained period")
            + ". Gap method (mentions no more than 28 days apart): "
            + ("; ".join(f"{p['start']} to {p['end']} ({p['recordings']} recordings)" for p in by_gap) or "no period") + ".")
    if interest_rows:
        text += f" {len(interest_rows)} explicit expressions of interest were extracted."
    cited = [mention_evidence(row) for row in rows[:1]] + [evidence(r) for r in interest_rows[:15]]
    best = by_rate or by_gap
    if best:
        keep = set(best[0]["recording_ids"][:12])
        cited += [mention_evidence(row) for row in rows if row["recording_id"] in keep][:20]
    return result(text, "supported" if best else "partially supported", evidence_items=cited, confidence=0.7 if best else 0.4,
                  kind="inferred recurring interest" if best else "mentions without a sustained period",
                  periods_rate=by_rate, periods_gap=by_gap, first_mention=first,
                  method="Rate periods normalize for recording density; gap periods are listed for comparison.",
                  coverage=coverage_note(db, plan),
                  limitations=["The archive starts in late 2020; earlier interest cannot be observed.",
                               "Mentions show the subject came up, not how strongly it was held."])


def recurring_interests(db, plan, *, min_gap_months=4, min_gap_recordings=10):
    """Per speaker: a sustained period, a lapse while that speaker kept recording, then another period."""
    from dataclasses import replace
    session_of = sessions(db)
    found = []
    candidate_topics = [t for t in TAXONOMY if t in PATTERNS and t not in {"vehicles_driving", "weather",
                                                                             "holidays_celebrations", "history_general"}]
    speakers = [plan.speaker] if plan.speaker else senders(db)
    for speaker in speakers:
        speaker_plan = replace(plan, speaker=speaker)
        for topic in candidate_topics:
            rows, totals, hits = series(db, speaker_plan, topic)
            if len({session_of.get(r["recording_id"]) for r in rows}) < 2 * MIN_SESSIONS:
                continue
            # A lapse needs a sustained first period: two or more months, or five or more sessions.
            periods = [p for p in rate_periods(rows, totals, hits, session_of)
                       if p["start"] != p["end"] or p["sessions"] >= 5]
            for before, after in zip(periods, periods[1:]):
                gap = [month_name(i) for i in range(month_index(before["end"]) + 1, month_index(after["start"]))]
                recorded = sum(totals[m] for m in gap)
                mentioned = sum(len(hits.get(m, ())) for m in gap)
                if len(gap) >= min_gap_months and recorded >= min_gap_recordings and mentioned <= max(1, recorded * 0.02):
                    found.append({"speaker": speaker, "topic": topic, "label": label(topic),
                                  "first_period": [before["start"], before["end"]],
                                  "returned": [after["start"], after["end"]], "gap_months": len(gap),
                                  "recordings_during_gap": recorded, "topic_recordings_during_gap": mentioned,
                                  "first_period_recordings": before["recordings"],
                                  "return_recordings": after["recordings"],
                                  "recording_ids": before["recording_ids"][:5] + after["recording_ids"][:5]})
    found.sort(key=lambda f: (-f["gap_months"], f["topic"]))
    if not found:
        return result("No topic shows a sustained period, a lapse of at least four recorded months, and a return.",
                      "unknown", coverage=coverage_note(db, plan))
    ids = [rid for f in found[:8] for rid in f["recording_ids"][:2]]
    mentions = [row for f in found[:8] for row in topic_rows(db, plan, [f["topic"]]) if row["recording_id"] in ids]
    seen, cited = set(), []
    for row in mentions:
        if (row["recording_id"], row["topic"]) not in seen:
            seen.add((row["recording_id"], row["topic"]))
            cited.append(mention_evidence(row))
    text = (f"{len(found)} topic lapses and returns: " + "; ".join(
        f"{f['speaker']} · {f['label']} (active {f['first_period'][0]}–{f['first_period'][1]}, quiet for {f['gap_months']} months "
        f"despite {f['recordings_during_gap']} of their recordings, back {f['returned'][0]}–{f['returned'][1]})" for f in found[:8]) + ".")
    return result(text, "supported", evidence_items=cited[:40], confidence=0.6, items=found,
                  count_definition=(f"Periods use the rate method with at least {MIN_SESSIONS} sessions. A lapse needs "
                                    f"{min_gap_months}+ months with {min_gap_recordings}+ recordings by the speakers in "
                                    "scope and almost no topic mentions."),
                  coverage=coverage_note(db, plan),
                  limitations=["Uses keyword topics, which cover the whole archive but only specific vocabulary."])


def life_phases(db, plan, subject):
    rows = claims(db, plan, subject=subject, kinds=["employment", "location", "event", "relationship", "education"],
                  modalities=["actual"], relations=["now", "ongoing", "recent"], importance=["high", "medium"],
                  recorded=False, order="r.stamp_local")
    months = defaultdict(lambda: {"employment": Counter(), "place": Counter(), "events": []})
    for row in rows:
        if not row["stamp_local"]:
            continue
        month = stamp_part(row["stamp_local"], 7)
        if row["kind"] == "employment":
            months[month]["employment"][row["object"]] += 1
        elif row["kind"] == "location" and row["predicate"] and any(w in row["predicate"].casefold() for w in ("live", "moved", "stay", "based")):
            months[month]["place"][row["location"] or row["object"]] += 1
        elif row["importance"] == "high":
            months[month]["events"].append(row["description"])
    phases, current = [], None
    for month in sorted(months):
        data = months[month]
        work = data["employment"].most_common(1)[0][0] if data["employment"] else None
        place = data["place"].most_common(1)[0][0] if data["place"] else None
        signature = (place, work)
        if current and (place in (None, current["place"]) and work in (None, current["work"])):
            current["end"] = month
            current["place"] = current["place"] or place
            current["work"] = current["work"] or work
            current["events"].extend(data["events"][:2])
        else:
            if current:
                phases.append(current)
            current = {"start": month, "end": month, "place": place, "work": work, "events": data["events"][:2]}
    if current:
        phases.append(current)
    return [p for p in phases if p["place"] or p["work"]]
