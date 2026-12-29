"""Evidence-linked structured extraction with a local language model.

Each transcript is split into chunks of numbered lines. A local model served by LM Studio on the loopback
interface returns facts in a fixed JSON schema. Every fact must quote the transcript; the quote is located
in the stored segments and the stored quote is always transcript text, never model text. Event times are
normalized by `temporal.resolve` from the time words the model copied, so model-invented dates are not
stored. Raw responses are cached per chunk, which makes runs resumable and allows re-derivation under a
new revision without calling the model again.
"""
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re
import time
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .db import mark
from .participants import active
from .temporal import resolve
from .topics import TAXONOMY, TOPIC_IDS, ensure_taxonomy, topics_in

BASE = "http://127.0.0.1:1234/v1"
DEFAULT_MODEL = "google/gemma-4-12b-qat"
PROMPT_VERSION = "facts-v1"
CHUNK_CHARS = 3200
# Participants and their spelling variants come from `participants.py`. A variant resolves to a participant only when that participant is the speaker or the addressee
# of the recording. Elsewhere the transcript spelling is kept, because another person can share a name.
NO_SUBJECT = {"", "none", "unknown", "n/a", "someone", "somebody", "people", "everyone", "nobody", "they", "it"}
TIME_WORDS = re.compile(r"\b(?:\d{4}|\d+|yesterday|today|tonight|tomorrow|ago|last|next|this|since|until|when|"
                        r"morning|afternoon|evening|night|week\w*|month\w*|year\w*|day\w*|summer|winter|spring|"
                        r"fall|autumn|january|february|march|april|may|june|july|august|september|october|"
                        r"november|december|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                        r"recently|lately|earlier|later|soon|before|after|during|age|old|young|kid|"
                        r"high school|college|childhood|grade)\b", re.I)
FIRST_PERSON_VIEW = re.compile(r"\b(?:i think|i believe|i don'?t think|i don'?t believe|i feel like|in my opinion|"
                               r"i'?m (?:convinced|sure|not sure)|i agree|i disagree|i doubt|to me|my view|"
                               r"i would say|i'?d say|i'?m (?:a|an) \w+ist)\b", re.I)

KINDS = ["activity", "event", "location", "employment", "education", "relationship", "belief", "interest",
         "project", "goal", "decision", "emotion", "health", "identity", "disagreement"]
MODALITIES = ["actual", "negated", "habitual", "habitual_past", "planned", "possible", "hypothetical",
              "desired", "question", "reported", "quoted"]
RELATIONS = ["now", "recent", "past", "ongoing", "future", "unspecified"]
ACTIVITIES = ["driving_to_work", "driving_from_work", "driving", "passenger", "commuting_other", "walking",
              "at_work", "working", "cooking", "eating", "shopping", "exercising", "outdoors", "traveling",
              "at_home", "relaxing", "childcare", "pet_care", "studying", "making_things", "gaming",
              "watching_media", "socializing", "other", "none"]
OBJECT_TYPES = ["person", "place", "organization", "topic", "activity", "thing", "none"]
STANCES = ["endorses", "rejects", "uncertain", "qualifies", "none"]

def system_prompt():
    """The owner's name appears once, as an example. It is part of the prompt hash that identifies cached chunks."""
    return SYSTEM_TEMPLATE.replace("<OWNER>", active().owner or "Alex")


# "Marco Polo" is part of the prompt, and the prompt's hash identifies cached model responses. Rewording it means
# reading every archive again, so a new wording needs a new model revision.
SYSTEM_TEMPLATE = f"""You extract evidence-linked facts from one excerpt of an automatically transcribed Marco Polo video message. Marco Polo messages are one-way video messages between friends. The request gives the speaker, the person addressed, and the recording date.

Return minified JSON on a single line, with no line breaks or indentation, containing:
facts: the most informative facts about people's lives, at most 12. Skip greetings, filler, and statements without lasting information.
topics: up to 6 subjects discussed in the excerpt, each with a topic id from the topic list and its line range.

Fact fields:
k: kind. activity (something someone is doing or does), event (a discrete happening: a move, purchase, trip, accident, death), location (where someone is, was, or lives), employment (jobs, employers, roles, applications, interviews, offers, quitting, firing), education (schools, classes, degrees, self-study), relationship (family, partners, friends, roommates, and changes to them), belief (an opinion or position on a subject), interest (an enjoyed subject, hobby, or fascination), project (something being built, written, made, or organized), goal (an aim or plan), decision (a choice made), emotion (an explicitly stated feeling), health (illness, injury, medical care), identity (age, origin, background), disagreement (the speaker disagrees with the person addressed or someone else).
s: who the fact is about. Use the speaker's first name for I/me/my and the addressee's first name for you/your unless the text shows otherwise. Use names when given, otherwise a description such as "<OWNER>'s mother".
p: a short verb phrase, such as "is driving to", "works at", "applied for", "lives in", "moved to", "believes", "is interested in", "feels".
o: the main argument: place, employer, role, person, subject, or activity.
ot: object type: {" | ".join(OBJECT_TYPES)}.
a: for k=activity only, the activity class; otherwise none. Classes: {", ".join(ACTIVITIES)}.
d: one neutral third-person sentence stating the fact no more strongly than the speaker did.
m: modality. actual (stated as true), negated (stated as not true), habitual (regularly happens now), habitual_past (used to happen), planned (intended or scheduled), possible (might happen or is being considered), hypothetical (conditional or imagined), desired (wished or wanted), question (asked, not asserted), reported (the speaker relays someone else's statement), quoted (the speaker reads or quotes media, a book, or a character).
t: time relation to the recording. now (happening while recording), recent (earlier today up to a few weeks ago), past (an older recollection), ongoing (a state true around the recording, such as a current job or home), future, unspecified.
te: the exact words that indicate the time, such as "yesterday", "in 2019", "when I was 18", "last summer"; otherwise "".
loc: the place where the fact happened or holds if the text names it; otherwise "".
st: for k=belief only: endorses, rejects, uncertain, or qualifies; otherwise none.
imp: significance in the person's life: low, medium, or high. Moves, jobs, relationships, deaths, health crises, and major decisions are high.
q: an exact quote copied from the transcript lines, 5 to 30 words. Copy the words exactly, including transcription errors.
l: the line number where the quote starts.
x: true if directly stated; false if inferred from context.

Rules:
- "I am driving to work" is k=activity, a=driving_to_work, m=actual, t=now. "I used to drive to work" is m=habitual_past, t=past. "I might drive to work tomorrow" is m=possible, t=future. Keep them distinct.
- An application, interview, offer, or plan is not a job. Use a matching predicate such as "applied for", "interviewed for", "was offered", or "plans to work at" with the matching modality.
- Questions, quotations, jokes, hypotheticals, and arguments the speaker explores without endorsing are not the speaker's beliefs. Use the matching modality, or st=uncertain.
- Never give an older event the recording date. Use t=past and copy the time words into te.
- Statements about other people are about them, not the speaker: set s to that person.
- Facts must concern real people in the speakers' lives: the speaker, the addressee, family, friends, partners, coworkers, and pets. Do not record the content of books, shows, news, lectures, or illustrative examples as facts about anyone; record the speaker's stated opinion about that content as a belief instead.
- Use k=location only for where someone is, was, or lives. Possessions are identity or event facts.
- Do not invent facts, names, places, or dates that are not in the text.

Topic list: {", ".join(TOPIC_IDS)}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {"type": "array", "maxItems": 12, "items": {
            "type": "object",
            "properties": {
                "k": {"type": "string", "enum": KINDS},
                "s": {"type": "string"},
                "p": {"type": "string"},
                "o": {"type": "string"},
                "ot": {"type": "string", "enum": OBJECT_TYPES},
                "a": {"type": "string", "enum": ACTIVITIES},
                "d": {"type": "string"},
                "m": {"type": "string", "enum": MODALITIES},
                "t": {"type": "string", "enum": RELATIONS},
                "te": {"type": "string"},
                "loc": {"type": "string"},
                "st": {"type": "string", "enum": STANCES},
                "imp": {"type": "string", "enum": ["low", "medium", "high"]},
                "q": {"type": "string"},
                "l": {"type": "integer"},
                "x": {"type": "boolean"},
            },
            "required": ["k", "s", "p", "o", "ot", "a", "d", "m", "t", "te", "loc", "st", "imp", "q", "l", "x"],
            "additionalProperties": False,
        }},
        "topics": {"type": "array", "maxItems": 6, "items": {
            "type": "object",
            "properties": {"t": {"type": "string", "enum": TOPIC_IDS}, "l": {"type": "integer"},
                           "le": {"type": "integer"}},
            "required": ["t", "l", "le"], "additionalProperties": False,
        }},
    },
    "required": ["facts", "topics"],
    "additionalProperties": False,
}
# Validation rule sets applied to cached model output. Bump LATEST_VALIDATOR when convert() gains rules.
LATEST_VALIDATOR = "v1.1"


def prompt_sha():
    return sha256((system_prompt() + json.dumps(SCHEMA, sort_keys=True)).encode()).hexdigest()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def revision_name(model):
    slug = re.sub(r"[^a-z0-9.]+", "-", model.casefold()).strip("-")
    return f"llm-{PROMPT_VERSION}-{slug}"


def first_name(sender):
    return active().names.get(sender, sender.split(" ")[0] if sender else "the speaker")


def partner_of(row):
    thread_person = active().names.get(row["thread"]) or (
        row["thread"].split(" ")[0] if row["thread"] and row["thread"] != "Unassigned" else None)
    speaker = first_name(row["sender"])
    if thread_person and thread_person != speaker:
        return thread_person
    if thread_person == speaker:
        return active().owner or "the recipient"
    return "the recipient"


def normalize(text):
    text = text.casefold().replace("’", "'").replace("‘", "'")
    return " ".join(re.findall(r"[\w']+", text))


def recording_lines(db, version):
    return db.execute("""
        SELECT id,ordinal,start_ms,end_ms,text FROM segment WHERE version=? AND trim(text)<>'' ORDER BY ordinal
    """, (version,)).fetchall()


def chunk_lines(lines, limit=CHUNK_CHARS):
    """Yield lists of segments. Consecutive identical lines are shown once to the model."""
    chunk, size, previous = [], 0, None
    for line in lines:
        text = line["text"].strip()
        if text == previous:
            continue
        previous = text
        if chunk and size + len(text) > limit:
            yield chunk
            chunk, size = [], 0
        chunk.append(line)
        size += len(text) + 8
    if chunk:
        yield chunk


def request_text(row, lines):
    stamp = datetime.fromisoformat(row["stamp_local"]) if row["stamp_local"] else None
    when = f"{stamp:%A %Y-%m-%d %H:%M} {row['zone'] or ''}".strip() if stamp else "unknown"
    body = "\n".join(f"[{line['ordinal']}] {line['text'].strip()}" for line in lines)
    return (f"Speaker: {first_name(row['sender'])}\nAddressed to: {partner_of(row)}\n"
            f"Recorded: {when} (export filename time)\nTranscript lines:\n{body}")


def call_model(model, text, *, timeout=600, max_tokens=2600):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    body = {"model": model, "temperature": 0, "max_tokens": max_tokens, "reasoning_effort": "none",
            "response_format": {"type": "json_schema", "json_schema": {"name": "facts", "strict": True, "schema": SCHEMA}},
            "messages": [{"role": "system", "content": system_prompt()}, {"role": "user", "content": text}]}
    request = Request(BASE + "/chat/completions", data=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
    begin = time.perf_counter()
    with opener.open(request, timeout=timeout) as handle:
        payload = json.load(handle)
    choice = payload["choices"][0]
    usage = payload.get("usage") or {}
    return {"content": choice["message"]["content"], "finish": choice.get("finish_reason"),
            "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
            "elapsed_ms": round((time.perf_counter() - begin) * 1000)}


def call_with_retry(model, text, max_tokens, retry_tokens):
    """Call the model; if the response is cut off at the token limit, retry once with a larger limit."""
    result = call_model(model, text, max_tokens=max_tokens)
    if result["finish"] == "length" and retry_tokens and retry_tokens > max_tokens:
        result = call_model(model, text, max_tokens=retry_tokens)
        result["truncation_retry"] = retry_tokens
    result["max_tokens"] = result.get("truncation_retry") or max_tokens
    return result


def unreachable(error):
    """Connection failures mean LM Studio is down; they should stop a run rather than fail every chunk."""
    reason = getattr(error, "reason", error)
    return isinstance(reason, (ConnectionRefusedError, ConnectionResetError, TimeoutError)) or isinstance(
        error, (ConnectionRefusedError, ConnectionResetError))


def locate_quote(quote, lines, hint):
    """Find a model quote in the chunk. Return (first_index, last_index, transcript_quote, match) or None."""
    wanted = normalize(quote)
    if len(wanted.split()) < 3:
        return None
    joined, owners = "", []
    for index, line in enumerate(lines):
        piece = normalize(line["text"])
        if joined:
            joined += " "
            owners.append(index)
        start = len(joined)
        joined += piece
        owners.extend([index] * (len(joined) - start))
    found = [m.start() for m in re.finditer(re.escape(wanted), joined)]
    if found:
        # Repeated phrases anchor to the occurrence nearest the line the model cited.
        position = min(found, key=lambda at: abs(owners[at] - hint) if hint is not None else at)
        first, last = owners[position], owners[min(len(owners) - 1, position + len(wanted) - 1)]
        original = " ".join(line["text"].strip() for line in lines[first:last + 1])
        exact = " ".join(quote.split())
        if exact and exact in " ".join(original.split()):
            return first, last, exact, "exact"
        return first, last, original, "normalized"
    # Fuzzy match over word windows, to tolerate small copy differences in punctuation or a dropped word.
    words, word_owner = [], []
    for index, line in enumerate(lines):
        for word in normalize(line["text"]).split():
            words.append(word)
            word_owner.append(index)
    target = wanted.split()
    width = len(target)
    best, best_at = 0.0, None
    for begin in range(0, max(1, len(words) - width + 1)):
        window = words[begin:begin + width]
        ratio = SequenceMatcher(None, target, window, autojunk=False).ratio()
        if ratio > best:
            best, best_at = ratio, begin
    if best >= 0.85 and best_at is not None:
        first, last = word_owner[best_at], word_owner[min(len(word_owner) - 1, best_at + width - 1)]
        original = " ".join(line["text"].strip() for line in lines[first:last + 1])
        return first, last, original, "fuzzy"
    return None


def resolve_person(name, speaker, partner):
    cleaned = name.strip().strip(".").strip()
    lowered = cleaned.casefold()
    if lowered in {"i", "me", "myself", "speaker", "the speaker", "narrator"}:
        return speaker, True
    if lowered in {"you", "addressee", "the addressee", "recipient"}:
        return partner, True
    aliases = active().aliases
    if aliases.get(lowered) in {speaker, partner}:
        return aliases[lowered], True
    if lowered in {"he", "she", "they", "him", "her", "them", "it", "someone", "somebody", ""}:
        return cleaned or "unknown", False
    # Possessive forms such as "Alex's mom" keep the resolved owner name.
    match = re.match(r"^(\w+)'s\b(.*)$", cleaned)
    if match and aliases.get(match[1].casefold()) in {speaker, partner}:
        return aliases[match[1].casefold()] + "'s" + match[2], True
    if match and match[1].casefold() in {"my"}:
        return speaker + "'s" + match[2], True
    if lowered.startswith("my "):
        return speaker + "'s " + cleaned[3:], True
    if lowered.startswith("your "):
        return partner + "'s " + cleaned[5:], True
    return cleaned, True


def category_for(fact, quote, overlapping_topics):
    if fact["k"] == "activity" and fact["a"] not in {"none", "other"}:
        return fact["a"]
    if fact["k"] in {"belief", "interest", "disagreement"}:
        candidates = topics_in(" ".join([fact["o"], fact["d"], quote]))
        if candidates:
            return candidates[0]
        if overlapping_topics:
            return overlapping_topics[0]
    return fact["k"]


def score(fact, match, lines, first, last, row, subject_resolved):
    """Evidence-based confidence in the statement itself, with each factor recorded."""
    factors = {"explicit": bool(fact["x"]), "quote_match": match, "subject_resolved": subject_resolved,
               "language": row["language"]}
    value = 0.85 if fact["x"] else 0.6
    value -= {"exact": 0.0, "normalized": 0.03, "fuzzy": 0.12}[match]
    cited = lines[first:last + 1]
    repeated = any(a["text"].strip() == b["text"].strip() for a, b in zip(cited, cited[1:]))
    factors["repeated_text_in_quote"] = repeated
    if repeated:
        value -= 0.15
    if not subject_resolved:
        value -= 0.15
    if fact["k"] in {"belief", "disagreement"}:
        marked = bool(FIRST_PERSON_VIEW.search(" ".join(line["text"] for line in cited)))
        factors["first_person_view_marker"] = marked
        if not marked:
            value -= 0.1
    if row["language"] and row["language"] != "en":
        value -= 0.2
    flags = json.loads(row["flags"] or "[]")
    factors["transcript_flags"] = flags
    if "repeated_segments" in flags:
        value -= 0.03
    return round(min(0.95, max(0.05, value)), 2), factors


def location_confidence(location, quote, chunk_text):
    if not location:
        return None
    wanted = normalize(location)
    if not wanted:
        return None
    if wanted in normalize(quote):
        return 0.85
    if wanted in normalize(chunk_text):
        return 0.6
    return 0.25


GENERIC_NAME_WORDS = {"University", "College", "School", "Academy", "Company", "Inc", "City", "State", "County", "Park",
                      "Center", "Museum", "Lake", "River", "Mountain", "Mountains", "Island", "Street", "Road", "Store",
                      "Church", "Hospital", "Airport", "Library", "Department", "Office", "The"}
SECOND_PERSON = re.compile(r"\b(?:you|your|yours|you're|you've|you'll|you'd|yourself|ya)\b", re.I)


def name_in_text(name, text):
    name = name.casefold()
    if name in text:
        return True
    return any(SequenceMatcher(None, name, word).ratio() >= 0.8 for word in set(re.findall(r"[a-z']{3,}", text))
               if word[:1] == name[:1])


def review_v11(fact, subject, partner, obj, lines, first, last, chunk_text, time_info, row, factors, confidence):
    """Validator v1.1 checks, from the November 2026 review of 21,537 claims.

    - Claims about the addressee were the least accurate group (11 of 15 correct). Two errors were the
      speaker's own first-person statements; neither referred to the addressee at all.
    - Object names absent from the transcript were usually spelling fixes, once an invented movie title.
    - Present states with a past start ("got into it a few years ago") kept only the start as event time.
    Flags lower confidence and are recorded in the factors; nothing is deleted or reassigned."""
    context = " ".join(line["text"] for line in lines[max(0, first - 1):last + 2])
    if subject == partner and not SECOND_PERSON.search(context) and partner.casefold() not in context.casefold():
        factors["addressee_not_referenced"] = True
        confidence -= 0.3
    unknown = [word for word in re.findall(r"\b[A-Z][a-z]{2,}\b", obj or "")
               if word not in active().names.values() and word not in GENERIC_NAME_WORDS
               and not name_in_text(word, chunk_text.casefold())]
    if unknown:
        factors["object_name_not_in_transcript"] = unknown
        confidence -= 0.2
    recorded = (row["stamp_local"] or "")[:10]
    if fact["t"] in {"now", "ongoing"} and time_info["latest"] and recorded and time_info["latest"] <= recorded:
        # A present state with a past start: it holds from then until the recording.
        end = (datetime.fromisoformat(recorded) + timedelta(days=1)).date().isoformat()
        time_info = {**time_info, "latest": end, "precision": "since " + time_info["precision"]}
        factors["state_since_expression"] = True
    return round(min(0.95, max(0.05, confidence)), 2), time_info


def convert(response, row, lines, chunk_id, revision, model, validator="v1"):
    """Validate a model response. Return (claims, topics, rejections).

    `validator` selects the rule set. Extraction always writes with "v1" so cached responses stay comparable;
    later rule sets are applied by `revalidate`, which re-derives claims into a separate revision."""
    rejected = Counter()
    try:
        data = json.loads(response)
        facts, topic_spans = data["facts"], data["topics"]
    except (ValueError, KeyError, TypeError):
        return [], [], Counter({"invalid_json": 1})
    speaker, partner = first_name(row["sender"]), partner_of(row)
    by_ordinal = {line["ordinal"]: index for index, line in enumerate(lines)}
    ordinals = [line["ordinal"] for line in lines]
    chunk_text = " ".join(line["text"] for line in lines)
    topics = []
    for item in topic_spans:
        if item["t"] not in TAXONOMY or item["t"] == "other":
            continue
        low = min(ordinals, key=lambda o: abs(o - item["l"]))
        high = min(ordinals, key=lambda o: abs(o - max(item["le"], item["l"])))
        topics.append((item["t"], by_ordinal[low], by_ordinal[high]))
    claims, keys = [], set()
    for index, fact in enumerate(facts):
        hint = by_ordinal.get(fact["l"])
        located = locate_quote(fact["q"], lines, hint)
        if not located:
            rejected["quote_not_found"] += 1
            continue
        first, last, quote, match = located
        if not fact["p"].strip() or not fact["d"].strip():
            rejected["empty_fields"] += 1
            continue
        if fact["s"].strip().casefold() in NO_SUBJECT:
            rejected["no_person_subject"] += 1
            continue
        subject, resolved = resolve_person(fact["s"], speaker, partner)
        obj = fact["o"].strip()
        if fact["ot"] == "person":
            obj = resolve_person(obj, speaker, partner)[0]
        expression = fact["te"].strip()
        if expression and (normalize(expression) not in normalize(chunk_text) or not TIME_WORDS.search(expression)):
            expression = ""  # Time words must come from the transcript and refer to time.
        time_info = resolve(fact["t"], expression, row["stamp_local"])
        if fact["t"] == "past" and not expression:
            time_info["basis"] = "bounded"
        overlapping = [topic for topic, low, high in topics if low <= first <= high]
        category = category_for(fact, quote, overlapping)
        confidence, factors = score(fact, match, lines, first, last, row, resolved)
        if validator != "v1":
            confidence, time_info = review_v11(fact, subject, partner, obj, lines, first, last, chunk_text,
                                               time_info, row, factors, confidence)
        factors["model_time_relation"] = fact["t"]
        factors["model_time_words"] = fact["te"]
        key = sha256(json.dumps([row["active_version"], lines[first]["id"], fact["k"], normalize(subject),
                                 normalize(fact["p"]), normalize(obj)]).encode()).hexdigest()[:24]
        if key in keys:
            rejected["duplicate_in_chunk"] += 1
            continue
        keys.add(key)
        start, end = lines[first]["start_ms"], lines[last]["end_ms"]
        duration = row["duration_ms"]
        timed = start is not None and end is not None and 0 <= start < end and (duration is None or end <= duration)
        location = fact["loc"].strip()
        if fact["k"] == "location" and not location:
            location = obj
        claims.append({
            "id": sha256(f"{revision}:{chunk_id}:{key}".encode()).hexdigest()[:24], "claim_key": key,
            "segment_id": lines[first]["id"], "segment_end_id": lines[last]["id"],
            "kind": fact["k"], "category": category, "subject": subject, "predicate": fact["p"].strip(),
            "object": obj, "object_type": fact["ot"], "activity": fact["a"] if fact["k"] == "activity" else None,
            "modality": fact["m"], "stance": fact["st"] if fact["k"] == "belief" else None,
            "importance": fact["imp"], "explicit": int(bool(fact["x"])), "description": fact["d"].strip(),
            "location": location or None, "quote": quote, "quote_match": match,
            "start_ms": start if timed else None, "end_ms": end if timed else None,
            "time": time_info, "relation": fact["t"], "confidence": confidence,
            "date_confidence": time_info["confidence"],
            "location_confidence": location_confidence(location, quote, chunk_text),
            "confidence_basis": json.dumps(factors), "topics": json.dumps(overlapping),
        })
    return claims, topics, rejected


def store_chunk(db, row, lines, chunk_id, revision, model, digest, result, claims, topics, rejected, error=None):
    db.execute("DELETE FROM topic_mention WHERE revision=? AND evidence=?", (revision, chunk_id))
    for claim in claims:
        t = claim["time"]
        time_id = db.execute("""
            INSERT INTO temporal_extent(relation,earliest,latest,precision,expression,basis) VALUES (?,?,?,?,?,?)
        """, (claim["relation"], t["earliest"], t["latest"], t["precision"], t["expression"], t["basis"])).lastrowid
        db.execute("""
            INSERT OR IGNORE INTO claim(id,claim_key,chunk_id,recording_id,version,segment_id,segment_end_id,revision,
                kind,category,subject,predicate,object,object_type,activity,modality,stance,importance,explicit,
                description,location,speaker,quote,quote_match,method,model,start_ms,end_ms,event_time,observed_at,
                confidence,date_confidence,location_confidence,confidence_basis,topics)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (claim["id"], claim["claim_key"], chunk_id, row["id"], row["active_version"], claim["segment_id"],
              claim["segment_end_id"], revision, claim["kind"], claim["category"], claim["subject"],
              claim["predicate"], claim["object"], claim["object_type"], claim["activity"], claim["modality"],
              claim["stance"], claim["importance"], claim["explicit"], claim["description"], claim["location"],
              row["sender"], claim["quote"], claim["quote_match"], "llm", model, claim["start_ms"], claim["end_ms"],
              time_id, row["stamp_local"], claim["confidence"], claim["date_confidence"],
              claim["location_confidence"], claim["confidence_basis"], claim["topics"]))
    duration = row["duration_ms"]
    for topic, low, high in topics:
        start, end = lines[low]["start_ms"], lines[high]["end_ms"]
        timed = start is not None and end is not None and 0 <= start < end and (duration is None or end <= duration)
        db.execute("""
            INSERT OR IGNORE INTO topic_mention(recording_id,version,topic,first_segment,last_segment,start_ms,end_ms,
                method,revision,evidence,confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (row["id"], row["active_version"], topic, lines[low]["id"], lines[high]["id"],
              start if timed else None, end if timed else None, "llm", revision, chunk_id, 0.7))
    db.execute("""
        INSERT INTO extraction_chunk(id,recording_id,version,revision,first_ordinal,last_ordinal,input_sha256,status,
            response,error,proposed,kept,rejected,prompt_tokens,completion_tokens,elapsed_ms)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET status=excluded.status,response=excluded.response,error=excluded.error,
            proposed=excluded.proposed,kept=excluded.kept,rejected=excluded.rejected,
            prompt_tokens=excluded.prompt_tokens,completion_tokens=excluded.completion_tokens,
            elapsed_ms=excluded.elapsed_ms,updated=CURRENT_TIMESTAMP
    """, (chunk_id, row["id"], row["active_version"], revision, lines[0]["ordinal"], lines[-1]["ordinal"], digest,
          "failed" if error else "complete", result.get("content") if result else None, error,
          sum(rejected.values()) + len(claims) if not error else None, len(claims), json.dumps(rejected),
          result.get("prompt_tokens") if result else None, result.get("completion_tokens") if result else None,
          result.get("elapsed_ms") if result else None))


def successor(db, revision):
    """The active revision re-derived from `revision`, if any (its claims supersede the source's)."""
    row = db.execute("""SELECT revision FROM extraction_run WHERE active=1
                        AND json_extract(config,'$.rederived_from')=?""", (revision,)).fetchone()
    return row["revision"] if row else None


def ensure_run(db, model, revision):
    ensure_taxonomy(db)
    db.execute("""
        INSERT INTO extraction_run(revision,method,model,prompt_sha256,config,active) VALUES (?,?,?,?,?,1)
        ON CONFLICT(revision) DO NOTHING
    """, (revision, "llm", model, prompt_sha(), json.dumps({"prompt_version": PROMPT_VERSION, "chunk_chars": CHUNK_CHARS,
                                                          "temperature": 0, "endpoint": BASE, "validator": "v1"})))
    if successor(db, revision):
        return  # New chunks are cached here and become visible through `revalidate`.
    db.execute("UPDATE extraction_run SET active=1 WHERE revision=?", (revision,))
    db.execute("""
        INSERT INTO settings VALUES('extraction_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value
    """, (revision,))


def spread(rows):
    """Order recordings so partial runs cover every month: each month's first recording, then each second..."""
    months = {}
    for row in rows:
        months.setdefault((row["stamp_local"] or "")[:7], []).append(row)
    ordered = []
    for rank in range(max((len(group) for group in months.values()), default=0)):
        ordered.extend(group[rank] for _, group in sorted(months.items()) if rank < len(group))
    return ordered


def select_recordings(db, revision, *, thread=None, sender=None, ids=None, start=None, end=None, limit=None,
                      order="chronological"):
    where, params = ["r.active_version IS NOT NULL"], [revision]
    if thread:
        where.append("r.thread=?")
        params.append(thread)
    if sender:
        where.append("r.sender=?")
        params.append(sender)
    if start:
        where.append("r.stamp_local>=?")
        params.append(start)
    if end:
        where.append("r.stamp_local<?")
        params.append(end)
    rows = db.execute(f"""
        SELECT r.*,t.language FROM eligible_recording r JOIN transcript t ON t.id=r.active_version
        WHERE {' AND '.join(where)} AND NOT EXISTS (
            SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='extraction' AND s.revision=?
            AND s.input_key=r.active_version AND s.status='complete')
        ORDER BY r.stamp_local,r.id
    """, (*params[1:], params[0])).fetchall()
    if ids is not None:
        wanted = set(ids)
        rows = [row for row in rows if row["id"] in wanted]
    if order == "spread":
        rows = spread(rows)
    return rows[:limit] if limit else rows


def run(db, announce, *, model=DEFAULT_MODEL, workers=8, thread=None, sender=None, ids=None, start=None,
        end=None, limit=None, deadline=None, order="spread", max_tokens=2600, retry_tokens=8192, abort_after=16):
    revision = revision_name(model)
    with db:
        ensure_run(db, model, revision)
    recordings = select_recordings(db, revision, thread=thread, sender=sender, ids=ids, start=start, end=end,
                                   limit=limit, order=order)
    done_chunks = {row["id"] for row in db.execute(
        "SELECT id FROM extraction_chunk WHERE revision=? AND status='complete'", (revision,))}
    totals = Counter()
    begin = time.time()

    prompt = prompt_sha()

    def tasks():
        for row in recordings:
            lines = recording_lines(db, row["active_version"])
            pieces = list(chunk_lines(lines))
            yield row, None, len(pieces)
            for piece in pieces:
                text = request_text(row, piece)
                digest = sha256((prompt + text).encode()).hexdigest()
                chunk_id = sha256(f"{revision}:{row['active_version']}:{piece[0]['ordinal']}:{digest}".encode()).hexdigest()[:24]
                yield row, (piece, text, digest, chunk_id), None

    pending = {}
    remaining = {}
    failures = Counter()

    def finish_recording(row):
        status = "failed" if failures[row["id"]] else "complete"
        detail = db.execute("""
            SELECT count(*) AS chunks,sum(status='failed') AS failed,coalesce(sum(kept),0) AS claims
            FROM extraction_chunk WHERE revision=? AND recording_id=? AND version=?
        """, (revision, row["id"], row["active_version"])).fetchone()
        mark(db, row["id"], "extraction", revision, row["active_version"], status, json.dumps(dict(detail)))
        totals["recordings_" + status] += 1

    def complete(future):
        row, piece, text, digest, chunk_id = pending.pop(future)
        try:
            result = future.result()
            if result["finish"] == "length":
                raise ValueError(f"response truncated at the token limit ({result['max_tokens']} tokens)")
            claims, topics, rejected = convert(result["content"], row, piece, chunk_id, revision, model)
            if rejected.get("invalid_json"):
                raise ValueError("invalid JSON from model")
            with db:
                store_chunk(db, row, piece, chunk_id, revision, model, digest, result, claims, topics, rejected)
            totals["chunks"] += 1
            totals["claims"] += len(claims)
            totals["topic_spans"] += len(topics)
            totals["completion_tokens"] += result.get("completion_tokens") or 0
            for reason, count in rejected.items():
                totals["rejected_" + reason] += count
            if result.get("truncation_retry"):
                totals["truncation_retries_recovered"] += 1
            streak[0] = 0
        except Exception as error:  # A failed chunk is recorded and retried on the next run.
            streak[0] = streak[0] + 1 if unreachable(error) else 0
            with db:
                store_chunk(db, row, piece, chunk_id, revision, model, digest, None, [], [], Counter(),
                            error=f"{type(error).__name__}: {error}"[:500])
            failures[row["id"]] += 1
            totals["chunk_failures"] += 1
        remaining[row["id"]] -= 1
        if remaining[row["id"]] == 0:
            with db:
                finish_recording(row)

    streak = [0]  # Consecutive connection failures.
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for row, item, count in tasks():
            if deadline and time.time() > deadline:
                break
            if streak[0] >= abort_after:
                break
            if item is None:
                remaining[row["id"]] = count
                if count == 0:
                    with db:
                        finish_recording(row)
                continue
            piece, text, digest, chunk_id = item
            if chunk_id in done_chunks:
                remaining[row["id"]] -= 1
                if remaining[row["id"]] == 0:
                    with db:
                        finish_recording(row)
                continue
            while len(pending) >= workers * 2:
                finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    complete(future)
            pending[pool.submit(call_with_retry, model, text, max_tokens, retry_tokens)] = (
                row, piece, text, digest, chunk_id)
            if totals["chunks"] and totals["chunks"] % 25 == 0 and totals["announced"] != totals["chunks"]:
                totals["announced"] = totals["chunks"]
                rate = totals["chunks"] / max(1, time.time() - begin)
                announce(f"{totals['chunks']:,} chunks, {totals['claims']:,} claims, "
                         f"{totals['recordings_complete']:,} recordings complete, {rate*60:.1f} chunks/min")
        while pending:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                complete(future)
    totals.pop("announced", None)
    summary = {"revision": revision, "model": model, "selected_recordings": len(recordings),
               "elapsed_s": round(time.time() - begin), **totals}
    if streak[0] >= abort_after:
        # A nonzero exit lets a supervisor (launchd) retry later; completed chunks are kept.
        raise ConnectionError(f"LM Studio unreachable after {streak[0]} consecutive failures; stopped. {json.dumps(summary)}")
    return summary


def progress(db):
    revision = db.execute("SELECT value FROM settings WHERE key='extraction_revision'").fetchone()
    if not revision:
        return {"revision": None, "note": "Model extraction has not run"}
    revision = revision[0]
    config = db.execute("SELECT config FROM extraction_run WHERE revision=?", (revision,)).fetchone()
    source = json.loads(config[0] or "{}").get("rederived_from") if config else None
    claims_revision, revision = revision, source or revision  # Progress of the cached model revision.
    threads = [dict(row) for row in db.execute("""
        SELECT r.thread,count(*) AS recordings,
          sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='extraction' AND s.revision=?
              AND s.input_key=r.active_version AND s.status='complete')) AS complete,
          sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='extraction' AND s.revision=?
              AND s.input_key=r.active_version AND s.status='failed')) AS failed,
          sum(length(t.text)) AS characters
        FROM recording r JOIN transcript t ON t.id=r.active_version WHERE r.present=1 GROUP BY r.thread
    """, (revision, revision))]
    chunks = dict(db.execute("""
        SELECT count(*) AS chunks,sum(status='failed') AS failed_chunks,coalesce(sum(kept),0) AS claims_kept,
               coalesce(sum(proposed),0) AS facts_proposed,coalesce(sum(completion_tokens),0) AS completion_tokens
        FROM extraction_chunk WHERE revision=?
    """, (revision,)).fetchone())
    recent = db.execute("""
        SELECT count(*) FROM extraction_chunk WHERE revision=? AND status='complete' AND updated>=datetime('now','-1 hour')
    """, (revision,)).fetchone()[0]
    reasons = Counter()
    for (rejected,) in db.execute("SELECT rejected FROM extraction_chunk WHERE revision=? AND rejected IS NOT NULL", (revision,)):
        reasons.update(json.loads(rejected))
    done_chars = db.execute("""
        SELECT coalesce(sum(length(t.text)),0) FROM recording r JOIN transcript t ON t.id=r.active_version
        WHERE EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='extraction' AND s.revision=?
              AND s.input_key=r.active_version AND s.status='complete')
    """, (revision,)).fetchone()[0]
    total_chars = sum(t["characters"] for t in threads)
    completed_chunks = db.execute("""
        SELECT count(*) FROM extraction_chunk c WHERE c.revision=? AND c.status='complete' AND EXISTS (
            SELECT 1 FROM stage s WHERE s.recording_id=c.recording_id AND s.name='extraction' AND s.revision=?
            AND s.status='complete')""", (revision, revision)).fetchone()[0]
    chars_per_chunk = done_chars / completed_chunks if completed_chunks else CHUNK_CHARS * 0.9  # Observed.
    per_hour_chars = recent * chars_per_chunk
    return {"revision": revision, "claim_revision": claims_revision, "threads": threads, **chunks,
            "rejected_facts": dict(reasons),
            "chunks_completed_last_hour": recent,
            "estimated_hours_remaining_all_threads": round((total_chars - done_chars) / per_hour_chars, 1) if per_hour_chars else None}


def rederive(db, announce, source, target, validator=None):
    """Re-validate cached model responses from revision `source` into a new revision `target` (no model calls).

    Claims are rebuilt with the current validator; corrections follow through `claim_key`. The source
    revision is deactivated only after the target covers the same recordings."""
    if source == target:
        raise ValueError("Choose a new revision name")
    run_row = db.execute("SELECT * FROM extraction_run WHERE revision=?", (source,)).fetchone()
    if not run_row:
        raise ValueError("Unknown source revision")
    with db:
        db.execute("""
            INSERT INTO extraction_run(revision,method,model,prompt_sha256,config,active) VALUES (?,?,?,?,?,1)
            ON CONFLICT(revision) DO NOTHING
        """, (target, "llm", run_row["model"], run_row["prompt_sha256"],
              json.dumps({**json.loads(run_row["config"] or "{}"), "rederived_from": source,
                          "validator": validator or LATEST_VALIDATOR})))
    validator = validator or json.loads(db.execute("SELECT config FROM extraction_run WHERE revision=?",
                                                   (target,)).fetchone()["config"]).get("validator", LATEST_VALIDATOR)
    done = {row[0] for row in db.execute("SELECT id FROM extraction_chunk WHERE revision=? AND status='complete'",
                                         (target,))}
    chunks = db.execute("""
        SELECT c.*,r.active_version FROM extraction_chunk c JOIN recording r ON r.id=c.recording_id
        WHERE c.revision=? AND c.status='complete' AND c.version=r.active_version ORDER BY c.recording_id,c.first_ordinal
    """, (source,)).fetchall()
    by_recording = {}
    for chunk in chunks:
        by_recording.setdefault(chunk["recording_id"], []).append(chunk)
    totals = Counter()
    for count, (rid, items) in enumerate(by_recording.items(), 1):
        row = db.execute("SELECT r.*,t.language FROM recording r JOIN transcript t ON t.id=r.active_version WHERE r.id=?",
                         (rid,)).fetchone()
        pieces = {piece[0]["ordinal"]: piece for piece in chunk_lines(recording_lines(db, row["active_version"]))}
        with db:
            for chunk in items:
                piece = pieces.get(chunk["first_ordinal"])
                if not piece:
                    totals["chunks_missing"] += 1
                    continue
                chunk_id = sha256(f"{target}:{chunk['id']}".encode()).hexdigest()[:24]
                if chunk_id in done:
                    totals["chunks_already_derived"] += 1
                    continue
                claims, topics, rejected = convert(chunk["response"], row, piece, chunk_id, target, run_row["model"],
                                                   validator=validator)
                result = {"content": chunk["response"], "prompt_tokens": chunk["prompt_tokens"],
                          "completion_tokens": chunk["completion_tokens"], "elapsed_ms": chunk["elapsed_ms"]}
                store_chunk(db, row, piece, chunk_id, target, run_row["model"], chunk["input_sha256"], result,
                            claims, topics, rejected)
                totals["chunks"] += 1
                totals["claims"] += len(claims)
            stage = db.execute("SELECT status,input_key FROM stage WHERE recording_id=? AND name='extraction' AND revision=?",
                               (rid, source)).fetchone()
            if stage and stage["status"] == "complete" and stage["input_key"] == row["active_version"]:
                mark(db, rid, "extraction", target, row["active_version"], detail=json.dumps({"rederived_from": source}))
                totals["recordings"] += 1
        if count % 200 == 0:
            announce(f"Re-derived {count:,}/{len(by_recording):,} recordings")
    with db:
        db.execute("UPDATE extraction_run SET active=0 WHERE revision=?", (source,))
        db.execute("INSERT INTO settings VALUES('extraction_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (target,))
    return {"source": source, "target": target, "validator": validator, **totals}


def revalidate(db, announce, model=DEFAULT_MODEL):
    """Apply the latest validation rules to all cached responses of the model revision (incremental)."""
    source = revision_name(model)
    if LATEST_VALIDATOR == "v1":
        return {"source": source, "note": "Latest validator is v1, which extraction already applies"}
    target = f"{source}-val{LATEST_VALIDATOR}"
    if target == successor(db, source) or not db.execute(
            "SELECT 1 FROM extraction_run WHERE revision=?", (target,)).fetchone():
        return rederive(db, announce, source, target, LATEST_VALIDATOR)
    raise ValueError(f"{source} already has a different active successor; resolve it before revalidating")
