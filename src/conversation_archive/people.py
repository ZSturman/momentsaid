"""Person profiles: everything the archive holds about one person, with counts that say what they count.

A profile combines the recordings a person sent, the conversation with the archive owner, facts the model
extracted about them (by anyone), their topics and themes, the people and places they mention, and dated life
phases. An export can hold only the owner's side of a conversation; that partner's profile is then built from
what the owner said to and about them.
"""
from collections import Counter
import json

from .answers import evidence as full_evidence, claims as claim_rows
from .participants import active
from .planner import make_plan
from .themes import TYPES
from .topics import TAXONOMY

PROFILE_KINDS = ["employment", "location", "education", "relationship", "health", "event", "project", "goal",
                 "decision", "interest", "belief", "identity", "emotion"]
LEAN = ("claim_id", "claim_key", "recording_id", "segment_id", "segment_end_id", "speaker", "thread", "subject", "kind",
        "predicate", "object", "modality", "importance", "description", "location", "quote", "date", "zone", "start_ms",
        "end_ms", "temporal_label", "event_time", "confidence", "method")
WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


def evidence(row):
    """Evidence cards without the scoring breakdown, which profiles do not show."""
    item = full_evidence(row)
    return {key: item[key] for key in LEAN}


def people_index(db):
    """Participants first, then other people most often named in facts."""
    participants = []
    for sender, first in active().names.items():
        sent = db.execute("SELECT count(*) FROM eligible_recording WHERE sender=?", (sender,)).fetchone()[0]
        thread = db.execute("SELECT count(*) FROM eligible_recording WHERE thread=?", (sender,)).fetchone()[0]
        about = db.execute("SELECT count(*) FROM active_claim WHERE subject=?", (first,)).fetchone()[0]
        participants.append({"name": first, "sender": sender, "sent": sent, "conversation": thread, "facts_about": about})
    others = [dict(row) for row in db.execute("""
        SELECT e.name,count(DISTINCT ce.claim_id) AS facts,count(DISTINCT c.recording_id) AS recordings
        FROM entity e JOIN claim_entity ce ON ce.entity_id=e.id JOIN active_claim c ON c.id=ce.claim_id
        WHERE e.type='person' AND e.name NOT IN (SELECT value FROM json_each(?))
        GROUP BY e.id HAVING recordings>=3 ORDER BY recordings DESC LIMIT 150
    """, (json.dumps(list(active().names.values())),))]
    return {"participants": participants, "others": others,
            "count_definition": "sent = recordings by the person; conversation = recordings in their thread with "
                                f"{active().owner or 'the archive owner'}; facts = active claims naming the person"}


def person_profile(db, name):
    sender = next((s for s, first in active().names.items() if first.casefold() == name.casefold()), None)
    name = active().names.get(sender, name)
    plan, people = make_plan(""), active()
    owner, owner_label = people.owner, people.owner_label
    # Partners whose own recordings the archive does not hold are described by the owner's side.
    silent = bool(sender) and not sends(db, sender)
    profile = {"name": name, "sender": sender, "participant": bool(sender)}
    if sender:
        thread = sender if sender != owner_label else None
        profile["stats"] = sender_stats(db, sender)
        profile["conversation"] = conversation_stats(db, thread) if thread else conversations_overview(db)
        if not profile["stats"]["recordings"] and thread:
            # No recordings of their own: describe the side of the conversation the archive does hold.
            profile["stats"] = sender_stats(db, owner_label, thread=thread)
            profile["stats"]["basis"] = f"{owner}'s recordings to {name}"
            profile["coverage_note"] = (f"The archive has none of {name}'s own recordings, only {owner}'s side of the "
                                        f"conversation. Everything here comes from what {owner} said to and about {name}.")
    profile["facts"] = {}
    for kind in PROFILE_KINDS:
        rows = claim_rows(db, plan, kinds=[kind], subject=name, subject_prefix=False,
                          order=f"CASE c.importance WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,r.stamp_local",
                          limit=400)
        if rows:
            items = [evidence(row) for row in rows]
            profile["facts"][kind] = {"count": len(items), "high": sum(1 for row in rows if row["importance"] == "high"),
                                      "items": sorted(items[:60], key=lambda e: e["date"] or "")}
    profile["about_family"] = [evidence(row) for row in claim_rows(
        db, plan, subject=name, subject_prefix=True, importance=["high"], extra="c.subject<>?", extra_params=[name],
        order="r.stamp_local", limit=80)]
    from .longitudinal import life_phases
    profile["phases"] = clean_phases(life_phases(db, plan, name))
    profile["topics"] = topic_profile(db, sender) if sender else []
    profile["themes"] = theme_profile(db, name, sender)
    profile["animals"] = animal_profile(db, sender, name, silent)
    profile["subjects"] = subject_profile(db, sender) if sender else []
    profile["people"] = mentioned(db, name, sender, "person", silent)
    profile["places"] = mentioned(db, name, sender, "place", silent)
    profile["said_by_others"] = [evidence(row) for row in claim_rows(
        db, plan, subject=name, importance=["high", "medium"],
        extra="r.sender<>?" if sender else None, extra_params=[sender] if sender else (),
        order="r.stamp_local DESC", limit=40)]
    profile["count_definitions"] = {
        "facts": "Active claims whose subject is the person, from any speaker. Model interpretations of quoted lines.",
        "topics": "Share of the person's recordings with each topic (keyword or model topic)",
        "themes": "Model-extracted items owned by the person, or naming them",
        "animals": "Lexicon mentions in recordings the person sent (or, when the archive has none of those, recordings sent to them)",
    }
    return profile


GENERIC_WORK = {"job", "a job", "jobs", "new job", "a new job", "work", "the job", "her job", "his job", "my job",
                "their job", "extra money", "money", "part-time job", "full-time job", "second job", "employment"}


def clean_phases(phases):
    """Drop employer text that names no employer ("a job", "new job"), then phases with nothing left."""
    output = []
    for phase in phases:
        work = phase["work"] if phase["work"] and phase["work"].casefold().strip() not in GENERIC_WORK else None
        if work or phase["place"]:
            output.append({**phase, "work": work})
    return output


def sends(db, sender):
    return db.execute("SELECT 1 FROM recording WHERE sender=? LIMIT 1", (sender,)).fetchone() is not None


def sender_stats(db, sender, thread=None):
    scope = "sender=? AND (? IS NULL OR thread=?)"
    args = (sender, thread, thread)
    row = db.execute(f"""SELECT count(*) AS recordings,round(sum(coalesce(duration_ms,0))/3600000.0,1) AS hours,
        min(stamp_local) AS first,max(stamp_local) AS last,max(duration_ms) AS longest_ms
        FROM eligible_recording WHERE {scope}""", args).fetchone()
    stats = dict(row)
    stats["by_year"] = [dict(r) for r in db.execute(f"""SELECT substr(stamp_local,1,4) AS year,count(*) AS recordings,
        round(sum(coalesce(duration_ms,0))/3600000.0,1) AS hours FROM eligible_recording WHERE {scope} GROUP BY year""",
                                                     args)]
    stats["by_hour"] = [dict(r) for r in db.execute(f"""SELECT CAST(strftime('%H',stamp_local) AS INTEGER) AS hour,
        count(*) AS recordings FROM eligible_recording WHERE {scope} GROUP BY hour ORDER BY hour""", args)]
    stats["by_weekday"] = [{"day": WEEKDAYS[int(r["d"])], "recordings": r["n"]} for r in db.execute(
        f"SELECT strftime('%w',stamp_local) AS d,count(*) AS n FROM eligible_recording WHERE {scope} GROUP BY d ORDER BY d",
        args)]
    longest = db.execute(f"""SELECT id,stamp_local,duration_ms,thread FROM eligible_recording WHERE {scope}
        ORDER BY duration_ms DESC LIMIT 5""", args).fetchall()
    stats["longest"] = [dict(r) for r in longest]
    return stats


def conversation_stats(db, thread):
    months = [dict(r) for r in db.execute("""SELECT substr(stamp_local,1,7) AS month,
        sum(sender=:owner) AS from_owner,sum(sender<>:owner) AS to_owner,
        round(sum(coalesce(duration_ms,0))/60000.0) AS minutes
        FROM eligible_recording WHERE thread=:thread GROUP BY month ORDER BY month""", {"owner": active().owner_label, "thread": thread})]
    days = [r[0] for r in db.execute("SELECT DISTINCT date(stamp_local) FROM eligible_recording WHERE thread=? ORDER BY 1",
                                     (thread,))]
    gaps = []
    from datetime import date
    for a, b in zip(days, days[1:]):
        gap = (date.fromisoformat(b) - date.fromisoformat(a)).days
        if gap >= 30:
            gaps.append({"from": a, "to": b, "days": gap})
    replies = db.execute("""SELECT count(*) FROM reply_candidate c JOIN recording r ON r.id=c.later_id
        WHERE r.thread=? AND c.support='strong'""", (thread,)).fetchone()[0]
    busiest = sorted(months, key=lambda m: -(m["from_owner"] + m["to_owner"]))[:5]
    return {"thread": thread, "months": months, "active_days": len(days), "first": days[0] if days else None,
            "last": days[-1] if days else None, "long_gaps": sorted(gaps, key=lambda g: -g["days"])[:8],
            "busiest_months": busiest, "strong_reply_links": replies}


def conversations_overview(db):
    return {"threads": [dict(r) for r in db.execute("""SELECT thread,count(*) AS recordings,
        sum(sender=?) AS from_owner,min(stamp_local) AS first,max(stamp_local) AS last
        FROM eligible_recording GROUP BY thread ORDER BY recordings DESC""", (active().owner_label,))]}


def topic_profile(db, sender):
    total = db.execute("SELECT count(*) FROM eligible_recording WHERE sender=?", (sender,)).fetchone()[0] or 1
    others = db.execute("SELECT count(*) FROM eligible_recording WHERE sender<>?", (sender,)).fetchone()[0] or 1
    rows = db.execute("""
        SELECT m.topic,count(DISTINCT CASE WHEN r.sender=? THEN r.id END) AS own,
            count(DISTINCT CASE WHEN r.sender<>? THEN r.id END) AS other
        FROM active_topic_mention m JOIN eligible_recording r ON r.id=m.recording_id GROUP BY m.topic
    """, (sender, sender)).fetchall()
    output = []
    for row in rows:
        if not row["own"]:
            continue
        share, other_share = row["own"] / total, row["other"] / others
        output.append({"topic": row["topic"], "label": TAXONOMY.get(row["topic"], (row["topic"],))[0],
                       "recordings": row["own"], "share": round(share, 4),
                       "lift": round(share / other_share, 2) if other_share else None})
    return sorted(output, key=lambda t: -t["recordings"])[:30]


def theme_profile(db, name, sender):
    rows = db.execute("""
        SELECT i.type,count(*) AS items,count(DISTINCT g.group_key) AS groups FROM active_theme_item i
        LEFT JOIN theme_group_member g ON g.item_key=i.item_key
        WHERE i.owner=? OR EXISTS (SELECT 1 FROM json_each(i.people) p WHERE p.value=?) GROUP BY i.type
    """, (name, name)).fetchall()
    top = db.execute("""
        SELECT tg.key,tg.title,tg.type,tg.items,tg.recordings,tg.first_at,tg.last_at FROM theme_group tg
        WHERE tg.key IN (SELECT g.group_key FROM active_theme_item i JOIN theme_group_member g ON g.item_key=i.item_key
            WHERE i.owner=?)
        ORDER BY tg.items DESC,tg.recordings DESC LIMIT 40
    """, (name,)).fetchall()
    return {"by_type": [{**dict(r), "label": TYPES.get(r["type"], (r["type"],))[0]} for r in rows],
            "top_groups": [{**dict(r), "label": TYPES.get(r["type"], (r["type"],))[0]} for r in top]}


def animal_profile(db, sender, name, silent=False):
    condition, value = ("r.sender=?", sender) if sender and not silent else (
        ("r.thread=?", sender) if sender else ("1=0", None))
    rows = db.execute(f"""
        SELECT m.value,m.family,count(*) AS mentions,count(DISTINCT m.recording_id) AS recordings,
            min(r.stamp_local) AS first,max(r.stamp_local) AS last
        FROM active_subject_mention m JOIN eligible_recording r ON r.id=m.recording_id
        WHERE m.facet='animal' AND {condition} GROUP BY m.value ORDER BY recordings DESC LIMIT 60
    """, (value,) if value is not None else ()).fetchall()
    stories = db.execute("""SELECT i.title,i.animal,i.recording_id,i.start_ms,i.stamp_local FROM active_theme_item i
        WHERE i.type='animal' AND (i.owner=? OR EXISTS (SELECT 1 FROM json_each(i.people) p WHERE p.value=?))
        ORDER BY i.stamp_local""", (name, name)).fetchall()
    return {"species": [dict(r) for r in rows], "stories": [dict(r) for r in stories]}


def subject_profile(db, sender):
    from .lexicon import SUBJECTS
    rows = db.execute("""SELECT m.value,count(DISTINCT m.recording_id) AS recordings FROM active_subject_mention m
        JOIN eligible_recording r ON r.id=m.recording_id WHERE m.facet='subject' AND r.sender=?
        GROUP BY m.value ORDER BY recordings DESC LIMIT 40""", (sender,)).fetchall()
    return [{"value": r["value"], "label": SUBJECTS.get(r["value"], (r["value"], ""))[0],
             "area": SUBJECTS.get(r["value"], ("", ""))[1], "recordings": r["recordings"]} for r in rows]


def mentioned(db, name, sender, kind, silent=False):
    """People or places named in facts the person stated (or, without own recordings, facts about them)."""
    condition, args = ("r.sender=?", [sender]) if sender and not silent else ("c.subject=?", [name])
    rows = db.execute(f"""
        SELECT e.name,count(DISTINCT c.recording_id) AS recordings,min(r.stamp_local) AS first,max(r.stamp_local) AS last
        FROM entity e JOIN claim_entity ce ON ce.entity_id=e.id JOIN active_claim c ON c.id=ce.claim_id
        JOIN eligible_recording r ON r.id=c.recording_id
        WHERE e.type=? AND {condition} AND e.name NOT IN (?) GROUP BY e.id ORDER BY recordings DESC LIMIT 40
    """, [kind, *args, name]).fetchall()
    return [dict(r) for r in rows]
