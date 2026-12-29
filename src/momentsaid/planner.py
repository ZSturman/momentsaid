"""Deterministic natural-language query planning.

Questions are parsed with fixed patterns into a validated `Plan`. No model writes SQL; every intent maps
to parameterized queries in `answers.py`. The plan keeps notes that explain each decision so the
explanation view can show how a question was read.
"""
from calendar import month_name
from dataclasses import dataclass, field
from datetime import date, timedelta
import re

from .participants import active
from .topics import query_topics

MONTHS = {name.casefold(): index for index, name in enumerate(month_name) if name}
ACTIVITY_TERMS = [
    (r"commut\w*|driv\w* to work|on (?:my|his|the) way to work", "driving_to_work"),
    (r"driv\w* home", "driving_from_work"),
    (r"driv\w*|in the car", "driving"),
    (r"walk\w*", "walking"),
    (r"cook\w*", "cooking"),
    (r"at work", "at_work"),
]
INTENTS = [
    ("who_said", r"^\s*who (?:said|says|mentioned|claimed|told|thinks|thought|believes|believed|talked about)\b"),
    ("said_about_person", r"\bwhat (?:did|has|have|does) [a-z]+(?: and [a-z]+)? (?:say|said|tell|told|think|thought|"
                          r"discuss|discussed|talk|talked)\b.*\babout (?:[a-z]+'s )?[a-z]+"),
    ("conflicts", r"\b(?:conflict\w*|contradict\w*|inconsisten\w*)\b"),
    ("recurring_interests", r"\b(?:disappear\w*|went away|dropped off|faded)\b.*\b(?:return\w*|came back|reappear\w*|resurfac\w*)\b|\brecurring interests?\b"),
    ("topics_during_activity", r"\b(?:subjects?|topics?|what .* (?:discuss|talk)\w*)\b.*\b(?:while|when) (?:driving|commuting|walking|cooking|at work)\b"),
    ("activity_count", r"\bhow (?:many|often)\b.*\b(?:commut\w*|driv\w*|walk\w*|cook\w*|at work)\b"),
    ("undated_events", r"\b(?:without (?:a )?(?:precise|exact|specific|clear) dates?|undated|imprecise(?:ly)? dated|no (?:exact|precise) dates?)\b"),
    ("retrospective_events", r"\b(?:retrospective\w*|in hindsight|looking back|recollect\w*|recalled|remembered later)\b"),
    ("disagreements", r"\b(?:disagree\w*|argu(?:e|ed|ing|ment\w*)|debat\w*)\b"),
    ("stance_evolution", r"\b(?:opinions?|views?|beliefs?|positions?|stances?|thoughts?|thinking)\b.*\b(?:evolv\w*|chang\w*|develop\w*|shift\w*|over time)\b"),
    ("verify", r"^\s*(?:did|has|have|had|was|were|is|does|do) [a-z]+'?s? (?:ever |really |actually )?[a-z]+"),
    ("employment_history", r"\b(?:what|which) jobs?\b|\bjobs? (?:did|has|have)\b|\b(?:job|work|employment|career) history\b|\bwhere has \w+ worked\b"),
    ("employment_lookup", r"\bwhere (?:did|does|was) \w+ (?:work|working|employed)\b|\bwho did \w+ work for\b|\bwhat (?:was|is) \w+'s (?:job|employer)\b|\bemploy(?:ment|ed|er)\b"),
    ("location_lookup", r"\bwhere (?:was|were|is|did \w+ (?:live|stay|go)|has \w+ lived)\b|\b(?:location|whereabouts)\b"),
    ("events_in_period", r"\b(?:significant|major|important|big|key)?\s*(?:life )?events?\b|\bwhat happened\b"),
    ("topic_frequency", r"\b(?:when|which (?:months?|years?|periods?))\b.*\b(?:most|frequent\w*|often|peak)\b|\bhow often\b"),
    ("interest", r"\b(?:interest(?:ed)? in|fascinat\w*|obsess\w*)\b"),
    ("when_lookup", r"\bwhen (?:did|was|were) \w+ (?!discuss|talk|mention|say|said|think)\w+"),
    ("topic_statements", r"\bwhat (?:did|has|have|does) \w+ (?:say|said|think|thought|believe|feel|talk)\w* about\b|\bsay about\b"),
    ("timeline", r"\btimeline\b|\bchronolog\w*\b|\bwhat (?:was|were|is) \w+ (?:doing|up to)\b|\bwhat did \w+ do\b"),
    ("person_profile", r"^\s*who (?:is|was|are|were) [a-z]+"),
]


@dataclass
class Plan:
    intent: str
    question: str
    speaker: str | None
    thread: str | None
    start: str | None
    end: str | None
    time_axis: str
    match: str
    methods: list[str]
    topic: str | None = None
    activity: str | None = None
    unit: str | None = None
    subject: str | None = None
    event_start: str | None = None
    event_end: str | None = None
    known_by: str | None = None
    topics: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    about: str | None = None


WORD = re.compile(r"[^\W_]+", re.UNICODE)
STOP = set("""a about across an and are as at be between both but by can could did do does for from
    had has have how i in is it me my of on or our said say saying she so than that the their them then
    there these they this those to us was we were what when where which who why will with would
    think talk talked discuss discussed often much many time during
    most frequently frequent times recordings show showed something happened his hers its your yours ours theirs
    get got gets getting ever""".split())
STOP.remove("will")


def stop_words():
    """Words that say nothing about the subject of a question, including the participants' own names."""
    return STOP | {name.casefold() for name in active().names.values()}


def _window(text):
    """Return (start, end_exclusive, label) for the first date expression in text."""
    m = re.search(r"\b(\d{4}-\d\d-\d\d)\b", text)
    if m:
        d = date.fromisoformat(m[1])
        return d, d + timedelta(days=1), m[0]
    m = re.search(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b", text)
    if m:
        d = date(int(m[3]), MONTHS[m[1]], int(m[2]))
        return d, d + timedelta(days=1), m[0]
    m = re.search(r"\b(" + "|".join(MONTHS) + r")(?:\s+of)?\s+((?:19|20)\d{2})\b", text)
    if m:
        first = date(int(m[2]), MONTHS[m[1]], 1)
        nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
        return first, nxt, m[0]
    m = re.search(r"\b((?:19|20)\d{2})\s*(?:-|–|to|through|and|until)\s*((?:19|20)\d{2})\b", text)
    if m and int(m[1]) <= int(m[2]):
        return date(int(m[1]), 1, 1), date(int(m[2]) + 1, 1, 1), m[0]
    m = re.search(r"\b((?:19|20)\d{2})\b", text)
    if m:
        return date(int(m[1]), 1, 1), date(int(m[1]) + 1, 1, 1), m[0]
    return None


def parse_time(lowered, plan):
    """Assign date expressions to recording time, event time, or knowledge time by their cue words."""
    known = re.search(r"\b(?:by the end of|as of|known by|by)\s+((?:\w+\s+)?(?:\d{1,2},?\s+)?(?:19|20)\d{2}(?:-\d\d-\d\d)?)", lowered)
    if known:
        window = _window(known[1])
        if window:
            plan.known_by = window[1].isoformat()  # Everything recorded up to the end of the named period.
            plan.notes.append(f"'{known[0]}' limits evidence to recordings made before {plan.known_by} (knowledge time).")
            lowered = lowered.replace(known[0], " ")
    split = re.search(r"\b(?:say|said|talk\w*|mention\w*|discuss\w*|describe\w*)\b(.*?)\babout\b(.*?\b(?:happen\w*|occur\w*|took place)\b.*)", lowered)
    if split:
        recorded, event = _window(split[1]), _window(split[2])
        if recorded and event:
            plan.start, plan.end = recorded[0].isoformat(), recorded[1].isoformat()
            plan.event_start, plan.event_end = event[0].isoformat(), event[1].isoformat()
            plan.time_axis = "recording"
            plan.notes.append(f"'{recorded[2]}' filters recording dates; '{event[2]}' filters when the described event happened.")
            return
    bound = re.search(r"\b(before|prior to|after|since)\s+((?:19|20)\d{2})\b", lowered)
    if bound:
        year = int(bound[2])
        if bound[1] in {"before", "prior to"}:
            plan.end = date(year, 1, 1).isoformat()
        else:
            plan.start = date(year + (bound[1] == "after"), 1, 1).isoformat()
        plan.notes.append(f"'{bound[0]}' sets an open-ended window [{plan.start or '…'}, {plan.end or '…'}).")
        return
    window = _window(lowered)
    if window:
        plan.start, plan.end = window[0].isoformat(), window[1].isoformat()
        plan.notes.append(f"'{window[2]}' sets the date window [{plan.start}, {plan.end}).")


def make_plan(text, *, speaker=None, thread=None, start=None, end=None, exact=False, axis=None):
    text = (text or "").strip()
    lowered = text.casefold().replace("’", "'")
    plan = Plan("discovery", text, speaker, thread, None, None, "recording", "", [])
    people, named = active().aliases, []
    for token in WORD.findall(lowered):
        person = people.get(token)
        if person and person not in named:
            named.append(person)
    if not named and re.search(r"\b(?:did i|was i|am i|have i|my|me|i)\b", lowered) and text and active().owner:
        named.append(active().owner)
        plan.notes.append(f"First-person wording ('I', 'my') is read as {active().owner}, the archive owner.")
    plan.people = named
    if not exact:
        for intent, pattern in INTENTS:
            if re.search(pattern, lowered):
                plan.intent = intent
                break
        plan.topics = query_topics(lowered)
        if "world history" in lowered and "world_history" not in plan.topics:
            plan.topics.insert(0, "world_history")
        plan.topic = plan.topics[0] if plan.topics else None
        for pattern, activity in ACTIVITY_TERMS:
            if re.search(r"\b(?:" + pattern + r")\b", lowered):
                plan.activity = activity
                break
        if plan.intent == "activity_count" and plan.activity is None:
            plan.intent = "discovery"
        if plan.intent == "interest" and plan.topic is None:
            plan.intent = "when_lookup" if re.search(r"\bwhen\b", lowered) else "discovery"
        if plan.intent in {"topic_frequency", "topic_statements", "stance_evolution"} and plan.topic is None:
            plan.notes.append("No known topic was recognized, so transcript search is used.")
            plan.intent = "discovery"
        if plan.intent in {"activity_count", "topics_during_activity"}:
            # Words that name the activity itself ("commuting to work", "driving") are not discussion topics.
            plan.topics = [t for t in plan.topics if t not in {"vehicles_driving", "work_career"}]
            plan.topic = plan.topics[0] if plan.topics else None
        parse_time(lowered, plan)
        if plan.event_start and plan.intent in {"discovery", "topic_statements", "when_lookup"}:
            plan.intent = "statements_about_period"
    if start or end:
        plan.start = date.fromisoformat(start).isoformat() if start else plan.start
        plan.end = date.fromisoformat(end).isoformat() if end else plan.end
    if plan.start and plan.end and plan.end <= plan.start:
        raise ValueError("End date must follow start date")
    # Speaker filters whose recordings are searched; subject is whom the facts are about.
    if speaker is None and not exact and len(named) == 1:
        plan.speaker = named[0]
    plan.subject = named[0] if named else (speaker.split(" ")[0] if speaker and speaker != "All" else None)
    if plan.intent == "said_about_person":
        match = re.search(r"\bwhat (?:did|has|have|does) ([a-z]+)(?: and ([a-z]+))? .*\babout ([a-z]+)(?:'s)?", lowered)
        speakers = [people.get(name, name.capitalize()) for name in (match[1], match[2]) if name]
        target = match[3]
        original = re.search(r"\babout ([A-Za-z]+)", text)
        from .topics import QUERY_TERMS
        is_person = target in people or (original and original[1][:1].isupper() and target not in QUERY_TERMS
                                         and not query_topics(target))
        if not is_person:
            plan.intent = ("statements_about_period" if plan.event_start
                           else "topic_statements" if plan.topic else "discovery")
        else:
            plan.about = people.get(target, target.capitalize())
            plan.people = speakers
            plan.speaker = speakers[0] if len(speakers) == 1 else None
            plan.subject = plan.about
            plan.notes.append(f"Speakers: {', '.join(speakers)}; person discussed: {plan.about}.")
    if plan.intent == "person_profile":
        match = re.search(r"who (?:is|was|are|were) ([a-z]+)", lowered)
        plan.subject = people.get(match[1], match[1].capitalize())
        plan.speaker = speaker
    if plan.intent in {"employment_lookup", "employment_history", "location_lookup", "events_in_period",
                       "undated_events", "retrospective_events", "conflicts", "timeline"}:
        # Facts about a person can come from either participant's recordings.
        plan.speaker = speaker
        plan.time_axis = "event" if plan.intent not in {"conflicts"} else "recording"
    if plan.intent == "disagreements":
        plan.speaker = speaker
    if plan.known_by:
        plan.time_axis = "knowledge"
    if axis in {"recording", "event", "knowledge"}:
        plan.time_axis = axis
    quoted = re.findall(r'"([^"]+)"', text)
    ignored = stop_words()
    tokens = list(dict.fromkeys(token for token in WORD.findall(lowered)
                                if token not in ignored and not token.isdigit() and len(token) > 1
                                and token not in people))
    if quoted:
        plan.match = " AND ".join('"' + " ".join(WORD.findall(p)) + '"' for p in quoted if WORD.findall(p))
    elif exact and WORD.findall(text):
        plan.match = '"' + " ".join(WORD.findall(text)) + '"'
    elif tokens:
        plan.match = " OR ".join(f'"{token}"' for token in tokens[:22])
    if exact:
        plan.intent, plan.time_axis = "discovery", "recording"
        plan.methods = ["full_text"]
    else:
        plan.methods = ["full_text", "semantic"]
        if plan.intent != "discovery":
            plan.methods.insert(0, "structured")
    if plan.intent == "activity_count":
        plan.unit = "distinct recordings and estimated distinct commutes"
    return plan


def scope(plan, *, dates=True, alias="r"):
    """SQL conditions for recordings in scope. Values are always bound parameters."""
    r = alias
    where, params = [f"{r}.present=1"], []
    if plan.speaker and plan.speaker != "All":
        label = active().label_of(plan.speaker) or (plan.speaker if " " in plan.speaker else None)
        if label:
            where.append(f"{r}.sender=?")
            params.append(label)
        else:
            where.append(f"substr({r}.sender,1,instr({r}.sender || ' ',' ')-1)=?")
            params.append(plan.speaker)
    if plan.thread and plan.thread != "All":
        where.append(f"{r}.thread=?")
        params.append(plan.thread)
    if dates and plan.time_axis == "recording":
        if plan.start:
            where.append(f"{r}.stamp_local>=?")
            params.append(plan.start)
        if plan.end:
            where.append(f"{r}.stamp_local<?")
            params.append(plan.end)
    if plan.time_axis == "knowledge" and plan.known_by:
        where.append(f"{r}.stamp_local<?")
        params.append(plan.known_by)
    where.append(f"""NOT EXISTS (SELECT 1 FROM exclusion x WHERE (x.kind='recording' AND x.value={r}.id)
        OR (x.kind='speaker' AND x.value={r}.sender)
        OR (x.kind='person' AND x.value=substr({r}.sender,1,instr({r}.sender || ' ',' ')-1)))""")
    return " AND ".join(where), params
