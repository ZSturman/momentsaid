"""Themes: model-extracted items such as story ideas, theories, explanations, deaths and emotional moments.

A second local-model pass reads the same chunks as fact extraction and returns *items*: substantial pieces of
content that people want to browse as collections ("every fiction story idea", "every explanation of a math
topic", "every death"). The rules match fact extraction: each item must quote the transcript, the stored quote
is transcript text, time words must come from the transcript and dates are computed by `temporal.resolve`.
Titles, summaries and details are the model's interpretation and are labeled that way in the explorer.

Items of one type that describe the same idea are grouped across recordings by `group_items`.
"""
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from hashlib import sha256
import json
import re
import threading
import time
from urllib.request import Request, build_opener, ProxyHandler

from .db import mark
from .participants import active
from .extract import (BASE, DEFAULT_MODEL, NoRedirect, TIME_WORDS, chunk_lines, first_name, locate_quote, normalize,
                      partner_of, recording_lines, request_text, resolve_person)
from .temporal import resolve

PROMPT_VERSION = "themes-v1"
GROUP_REVISION = "group-v1"
# id: (label, description for the model and the explorer)
TYPES = {
    "story_idea": ("Fiction and story ideas", "an invented story, film, show, comic, book, game, sketch or character concept that someone made up or is developing, including plots, scenes, characters and worlds"),
    "invention": ("Inventions, apps and business ideas", "a non-fiction idea for something to build, make, sell or start: an app, tool, product, website, business, project or experiment"),
    "theory": ("Theories and big ideas", "the speaker's own hypothesis, speculation or original idea about how something works: physics, quantum mechanics, the universe, consciousness, society, history, people"),
    "explanation": ("Explanations", "someone explaining or teaching a concept, mechanism, method or how something works, such as a math idea, a physics concept, a tool or a process"),
    "animal": ("Animal stories", "an anecdote, encounter or meaningful moment involving a particular animal or pet, not a passing mention"),
    "death": ("Deaths and losses", "the death or loss of a person or animal, a funeral, a terminal illness, or grief over a death"),
    "emotional": ("Deep and emotional moments", "a vulnerable, deeply felt or emotionally significant moment: grief, love, fear, regret, pride, loneliness, gratitude, hope"),
    "dream": ("Dreams", "a dream or nightmare someone had while asleep"),
    "memory": ("Memories and anecdotes", "a vivid story from someone's past: childhood, school, travel, work, family, an accident or adventure"),
    "recommendation": ("Recommendations and reviews", "a book, film, show, game, podcast, video, lecture, music or place recommended or discussed in some depth"),
    "advice": ("Advice and life lessons", "advice someone gives or a lesson they say they learned"),
    "funny": ("Funny moments and jokes", "a joke, comic bit, prank or funny story someone tells"),
}
TYPE_IDS = list(TYPES)
AREAS = ["mathematics", "quantum_physics", "physics", "cosmology_space", "biology", "chemistry", "earth_science",
         "consciousness_mind", "psychology", "philosophy", "ethics", "religion", "history", "politics_society",
         "economics_money", "technology_ai", "programming", "engineering_making", "health_medicine", "art_design",
         "film_tv", "writing_literature", "comics", "games", "music", "nature_animals", "food", "travel_places", "work",
         "relationships", "family", "childhood", "sports", "humor", "other"]
EMOTIONS = ["joy", "love", "gratitude", "pride", "hope", "awe", "amusement", "relief", "excitement", "sadness",
            "grief", "loneliness", "fear", "anxiety", "anger", "frustration", "guilt", "shame", "regret", "nostalgia",
            "confusion", "longing", "none"]
RELATIONS = ["now", "recent", "past", "ongoing", "future", "unspecified"]
# Groups merge items whose names or concepts match; these types are kept as separate moments.
UNGROUPED = {"emotional", "dream", "funny", "advice"}

# Fictional example names. A private `prompt_examples` in participants.json can keep the wording an archive was read with.
EXAMPLES = {"titles": '"Time-loop heist screenplay", "Lost kayak on the lake", "Grandpa\'s funeral", "Monty Hall problem", '
                      '"Dream about flooding house", "Plant watering reminder app"',
            "pet_death": "Death of Biscuit the dog"}


def system_prompt():
    text, people = SYSTEM_TEMPLATE.replace("<OWNER>", active().owner or "Alex"), active()
    for key, example in EXAMPLES.items():
        text = text.replace(f"<{key}>", people.examples.get(key, example))
    return text


# Changing a word here makes the model read every recording again: see extract.SYSTEM_TEMPLATE.
SYSTEM_TEMPLATE = f"""You find substantial, browsable content in one excerpt of an automatically transcribed Marco Polo video message. Marco Polo messages are one-way video messages between friends. The request gives the speaker, the person addressed, and the recording date.

Return minified JSON on a single line, with no line breaks or indentation: {{"items":[...]}} with at most 6 items. Return {{"items":[]}} when the excerpt has nothing substantial. Most excerpts have 0 to 2 items.

Item types:
{chr(10).join(f"- {key}: {description}" for key, (_, description) in TYPES.items())}

Item fields:
y: the type id.
n: a short, specific, reusable name for the item, 2 to 8 words, the same name you would give it if it came up again. Examples: <titles>.
w: whose idea, story or experience it is: a first name, or a description such as "<OWNER>'s mother". Use the speaker's first name for I/me/my and the addressee's first name for you/your.
d: one or two neutral sentences describing it, no stronger than the speaker said.
dt: up to 6 short specific details, such as characters, setting, plot points, steps of an explanation, names, causes, numbers, or what happened. Use [] if there are none.
ar: subject area, one of: {", ".join(AREAS)}.
c: the specific concept, work title, species or named subject, such as "probability", "wave function collapse", "The Expanse", "golden retriever"; otherwise "".
an: for animal items or a death of an animal, the kind of animal, such as "dog", "muskox", "kangaroo"; otherwise "".
pp: names of other people involved, up to 6; [] if none.
em: up to 3 emotions expressed, from: {", ".join(EMOTIONS)}.
i: emotional depth or personal significance from 1 (light) to 5 (profound).
f: true if the content is fiction, imagined or hypothetical; false if it is about real life.
t: time relation to the recording: {", ".join(RELATIONS)}.
te: the exact words that indicate when it happened, such as "last night", "when I was 12", "in 2019"; otherwise "".
q: an exact quote copied from the transcript lines, 8 to 40 words, that best shows the item. Copy the words exactly, including transcription errors.
l: the line number where the quote starts.

Rules:
- Only substantial content: a passing mention ("I fed the dog") is not an animal item, and a single feeling word is not an emotional moment. Routine plans, schedules and logistics are never items. Prefer fewer, richer items.
- A story idea is fiction that the speaker, the addressee or a friend invented or is developing. Retelling or reviewing an existing book, comic, film, show or game is a recommendation item, even when it describes the plot. Real events are memory items.
- A theory is the speaker's own speculation, including fan theories about films or comics. Explaining an established idea, such as how entanglement works or what calculus is for, is an explanation.
- Use death for any real death discussed with some substance: family, friends, pets, acquaintances, public figures, history, news and true crime. Name who died in n, such as "<pet_death>" or "Uncle Jim's death".
- Do not split one idea into several items. Do not invent names, details or dates that are not in the text."""

SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "maxItems": 6, "items": {
        "type": "object",
        "properties": {
            "y": {"type": "string", "enum": TYPE_IDS},
            "n": {"type": "string"},
            "w": {"type": "string"},
            "d": {"type": "string"},
            "dt": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
            "ar": {"type": "string", "enum": AREAS},
            "c": {"type": "string"},
            "an": {"type": "string"},
            "pp": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
            "em": {"type": "array", "maxItems": 3, "items": {"type": "string", "enum": EMOTIONS}},
            "i": {"type": "integer", "minimum": 1, "maximum": 5},
            "f": {"type": "boolean"},
            "t": {"type": "string", "enum": RELATIONS},
            "te": {"type": "string"},
            "q": {"type": "string"},
            "l": {"type": "integer"},
        },
        "required": ["y", "n", "w", "d", "dt", "ar", "c", "an", "pp", "em", "i", "f", "t", "te", "q", "l"],
        "additionalProperties": False,
    }}},
    "required": ["items"],
    "additionalProperties": False,
}


def prompt_sha():
    return sha256((system_prompt() + json.dumps(SCHEMA, sort_keys=True)).encode()).hexdigest()
# Recordings whose text has one of these cues are processed first, so partial runs find the most items early.
CUES = re.compile(r"story idea|idea for a|movie (?:about|where)|main character|the plot|screenplay|script|comic|"
                  r"what if|imagine|my theory|i think the universe|quantum|physics|math|explain|the way it works|"
                  r"died|passed away|funeral|death|dream|nightmare|cried|crying|i miss|i love you|scared|"
                  r"when i was (?:a kid|little|young|\d+)|i remember|app idea|business idea|invent|"
                  r"dog|cat|bear|moose|muskox|kangaroo|bird|fish|animal|recommend|you should (?:watch|read)|"
                  r"advice|lesson|funny|joke|hilarious", re.I)


def machine_check(model, *, min_free=10, pressure_limit=2):
    """Why the run must yield the Mac, or None. macOS's own memory-pressure state (the Activity Monitor
    graph) reaching `pressure_limit` (2 warning, 4 critical), very little free memory, or another loaded model
    means the job is competing with the rest of the Mac; continuing would push it into swap."""
    import subprocess

    def sysctl(name):
        try:
            return int(subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True,
                                      timeout=5).stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    pressure = sysctl("kern.memorystatus_vm_pressure_level")  # 1 normal, 2 warning, 4 critical
    if pressure is not None and pressure >= pressure_limit:
        return "macOS reports " + ("critical" if pressure >= 4 else "elevated") + " memory pressure"
    free = sysctl("kern.memorystatus_level")
    if free is not None and free < min_free:
        return f"only {free}% of memory free"
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(BASE.replace("/v1", "/api/v0") + "/models", timeout=5) as handle:
            loaded = [m["id"] for m in json.load(handle)["data"] if m.get("state") == "loaded"]
    except (OSError, ValueError, KeyError):
        return None  # Connection problems are handled by the failure streak.
    others = [name for name in loaded if name != model]
    if others:
        return "another model is loaded: " + ", ".join(others)
    return None


# Set by a SIGTERM handler (the idle scheduler pausing the run). The run stops submitting work at once.
STOP_REQUESTED = threading.Event()


class YieldMachine(RuntimeError):
    """The run stopped to give memory back; completed chunks are kept and the next run resumes."""


def revision_name(model):
    slug = re.sub(r"[^a-z0-9.]+", "-", model.casefold()).strip("-")
    return f"{PROMPT_VERSION}-{slug}"


def call_model(model, text, *, timeout=600, max_tokens=2600):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    body = {"model": model, "temperature": 0, "max_tokens": max_tokens, "reasoning_effort": "none",
            "response_format": {"type": "json_schema", "json_schema": {"name": "items", "strict": True, "schema": SCHEMA}},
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
    result = call_model(model, text, max_tokens=max_tokens)
    if result["finish"] == "length" and retry_tokens and retry_tokens > max_tokens:
        result = call_model(model, text, max_tokens=retry_tokens)
        result["truncation_retry"] = retry_tokens
    result["max_tokens"] = result.get("truncation_retry") or max_tokens
    return result


def clean_list(values, limit=6):
    output = []
    for value in values or []:
        value = " ".join(str(value).split())
        if value and value.casefold() not in {v.casefold() for v in output}:
            output.append(value[:200])
    return output[:limit]


def convert(response, row, lines, chunk_id, revision):
    """Validate a model response. Return (items, rejections)."""
    rejected = Counter()
    try:
        proposed = json.loads(response)["items"]
    except (ValueError, KeyError, TypeError):
        return [], Counter({"invalid_json": 1})
    speaker, partner = first_name(row["sender"]), partner_of(row)
    by_ordinal = {line["ordinal"]: index for index, line in enumerate(lines)}
    chunk_text = " ".join(line["text"] for line in lines)
    items, keys = [], set()
    for item in proposed:
        if item.get("y") not in TYPES:
            rejected["unknown_type"] += 1
            continue
        title, summary = " ".join(item["n"].split())[:120], " ".join(item["d"].split())
        if not title or not summary:
            rejected["empty_fields"] += 1
            continue
        located = locate_quote(item["q"], lines, by_ordinal.get(item["l"]))
        if not located:
            rejected["quote_not_found"] += 1
            continue
        first, last, quote, match = located
        key = sha256(json.dumps([row["active_version"], lines[first]["id"], item["y"]]).encode()).hexdigest()[:24]
        if key in keys:
            rejected["duplicate_in_chunk"] += 1
            continue
        keys.add(key)
        owner = resolve_person(item["w"], speaker, partner)[0] if item["w"].strip() else speaker
        people = [resolve_person(name, speaker, partner)[0] for name in clean_list(item["pp"])]
        expression = item["te"].strip()
        if expression and (normalize(expression) not in normalize(chunk_text) or not TIME_WORDS.search(expression)):
            expression = ""  # Time words must come from the transcript.
        time_info = resolve(item["t"], expression, row["stamp_local"])
        if item["t"] == "past" and not expression:
            time_info["basis"] = "bounded"
        start, end = lines[first]["start_ms"], lines[last]["end_ms"]
        duration = row["duration_ms"]
        timed = start is not None and end is not None and 0 <= start < end and (duration is None or end <= duration)
        confidence = {"exact": 0.8, "normalized": 0.72, "fuzzy": 0.6}[match]
        if row["language"] not in (None, "en"):
            confidence -= 0.15
        items.append({
            "id": sha256(f"{revision}:{chunk_id}:{key}".encode()).hexdigest()[:24], "item_key": key,
            "type": item["y"], "title": title, "summary": summary, "details": json.dumps(clean_list(item["dt"])),
            "area": item["ar"], "concept": " ".join(item["c"].split())[:120] or None,
            "owner": owner, "people": json.dumps(people), "animal": item["an"].strip().casefold()[:60] or None,
            "emotions": json.dumps([e for e in dict.fromkeys(item["em"]) if e != "none"]),
            "intensity": max(1, min(5, int(item["i"]))), "fiction": int(bool(item["f"])),
            "quote": quote, "quote_match": match, "segment_id": lines[first]["id"],
            "segment_end_id": lines[last]["id"], "start_ms": start if timed else None, "end_ms": end if timed else None,
            "time": time_info, "relation": item["t"], "confidence": round(confidence, 3),
        })
    return items, rejected


def store_chunk(db, row, lines, chunk_id, revision, digest, result, items, rejected, error=None):
    db.execute("DELETE FROM theme_item WHERE chunk_id=? AND revision=?", (chunk_id, revision))
    for item in items:
        t = item["time"]
        time_id = db.execute("""
            INSERT INTO temporal_extent(relation,earliest,latest,precision,expression,basis) VALUES (?,?,?,?,?,?)
        """, (item["relation"], t["earliest"], t["latest"], t["precision"], t["expression"], t["basis"])).lastrowid
        db.execute("""
            INSERT OR IGNORE INTO theme_item(id,item_key,chunk_id,recording_id,version,revision,type,title,summary,details,
                area,concept,owner,people,animal,emotions,intensity,fiction,speaker,quote,quote_match,segment_id,
                segment_end_id,start_ms,end_ms,event_time,observed_at,confidence)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (item["id"], item["item_key"], chunk_id, row["id"], row["active_version"], revision, item["type"],
              item["title"], item["summary"], item["details"], item["area"], item["concept"], item["owner"],
              item["people"], item["animal"], item["emotions"], item["intensity"], item["fiction"], row["sender"],
              item["quote"], item["quote_match"], item["segment_id"], item["segment_end_id"], item["start_ms"],
              item["end_ms"], time_id, row["stamp_local"], item["confidence"]))
    db.execute("""
        INSERT INTO theme_chunk(id,recording_id,version,revision,first_ordinal,last_ordinal,input_sha256,status,response,
            error,proposed,kept,rejected,prompt_tokens,completion_tokens,elapsed_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET status=excluded.status,response=excluded.response,error=excluded.error,
            proposed=excluded.proposed,kept=excluded.kept,rejected=excluded.rejected,prompt_tokens=excluded.prompt_tokens,
            completion_tokens=excluded.completion_tokens,elapsed_ms=excluded.elapsed_ms,updated=CURRENT_TIMESTAMP
    """, (chunk_id, row["id"], row["active_version"], revision, lines[0]["ordinal"], lines[-1]["ordinal"], digest,
          "failed" if error else "complete", result.get("content") if result else None, error,
          sum(rejected.values()) + len(items) if not error else None, len(items), json.dumps(rejected),
          result.get("prompt_tokens") if result else None, result.get("completion_tokens") if result else None,
          result.get("elapsed_ms") if result else None))


def ensure_run(db, model, revision):
    db.execute("""
        INSERT INTO theme_run(revision,model,prompt_sha256,config) VALUES (?,?,?,?) ON CONFLICT(revision) DO NOTHING
    """, (revision, model, prompt_sha(), json.dumps({"prompt_version": PROMPT_VERSION, "temperature": 0, "endpoint": BASE})))
    db.execute("INSERT INTO settings VALUES('themes_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (revision,))


def spread(rows):
    months = {}
    for row in rows:
        months.setdefault((row["stamp_local"] or "")[:7], []).append(row)
    ordered = []
    for rank in range(max((len(group) for group in months.values()), default=0)):
        ordered.extend(group[rank] for _, group in sorted(months.items()) if rank < len(group))
    return ordered


def select_recordings(db, revision, *, ids=None, thread=None, limit=None):
    rows = db.execute("""
        SELECT r.*,t.language,t.text AS full_text FROM eligible_recording r JOIN transcript t ON t.id=r.active_version
        WHERE r.active_version IS NOT NULL AND (? IS NULL OR r.thread=?) AND NOT EXISTS (
            SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='themes' AND s.revision=?
            AND s.input_key=r.active_version AND s.status='complete')
        ORDER BY r.stamp_local,r.id
    """, (thread, thread, revision)).fetchall()
    if ids is not None:
        wanted = set(ids)
        rows = [row for row in rows if row["id"] in wanted]
    likely = [row for row in rows if CUES.search(row["full_text"] or "")]
    rest = [row for row in rows if not CUES.search(row["full_text"] or "")]
    ordered = spread(likely) + spread(rest)
    return ordered[:limit] if limit else ordered


def run(db, announce, *, model=DEFAULT_MODEL, workers=8, ids=None, thread=None, limit=None, deadline=None,
        max_tokens=2600, retry_tokens=5000, abort_after=16, guard=False, served_as=None, grace=3.0,
        tolerate_warning=False):
    """`served_as` is the LM Studio instance identifier to send requests to (the scheduler loads the model under
    a private name); the revision is still named after `model`. When `STOP_REQUESTED` is set the run submits nothing new,
    gives requests already in flight `grace` seconds, and leaves unfinished chunks unrecorded, so they are
    simply redone next time."""
    endpoint = served_as or model
    revision, prompt = revision_name(model), prompt_sha()
    with db:
        ensure_run(db, model, revision)
    recordings = select_recordings(db, revision, ids=ids, thread=thread, limit=limit)
    done_chunks = {row[0] for row in db.execute(
        "SELECT id FROM theme_chunk WHERE revision=? AND status='complete'", (revision,))}
    totals, failures, remaining, pending = Counter(), Counter(), {}, {}
    begin = time.time()
    streak = [0]

    def finish_recording(row):
        status = "failed" if failures[row["id"]] else "complete"
        detail = db.execute("""SELECT count(*) AS chunks,sum(status='failed') AS failed,coalesce(sum(kept),0) AS items
            FROM theme_chunk WHERE revision=? AND recording_id=? AND version=?""",
                            (revision, row["id"], row["active_version"])).fetchone()
        mark(db, row["id"], "themes", revision, row["active_version"], status, json.dumps(dict(detail)))
        totals["recordings_" + status] += 1

    def complete(future):
        row, piece, digest, chunk_id = pending.pop(future)
        try:
            result = future.result()
            if result["finish"] == "length":
                raise ValueError(f"response truncated at the token limit ({result['max_tokens']} tokens)")
            items, rejected = convert(result["content"], row, piece, chunk_id, revision)
            if rejected.get("invalid_json"):
                raise ValueError("invalid JSON from model")
            with db:
                store_chunk(db, row, piece, chunk_id, revision, digest, result, items, rejected)
            totals["chunks"] += 1
            totals["items"] += len(items)
            for reason, count in rejected.items():
                totals["rejected_" + reason] += count
            streak[0] = 0
        except Exception as error:  # Recorded and retried on the next run.
            if STOP_REQUESTED.is_set():
                remaining[row["id"]] -= 1
                return  # The scheduler unloaded the model while pausing: not a failure, just unfinished.
            # Any run of consecutive failures stops the run: an unreachable server, an unloaded model or a
            # model that rejects every request would otherwise mark the whole archive failed in seconds.
            streak[0] += 1
            with db:
                store_chunk(db, row, piece, chunk_id, revision, digest, None, [], Counter(),
                            error=f"{type(error).__name__}: {error}"[:500])
            failures[row["id"]] += 1
            totals["chunk_failures"] += 1
        remaining[row["id"]] -= 1
        if remaining[row["id"]] == 0:
            with db:
                finish_recording(row)

    yielded = [None]
    checked = [0.0]
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        for row in recordings:
            if STOP_REQUESTED.is_set() and not yielded[0]:
                yielded[0] = "the scheduler asked the run to pause"
            if (deadline and time.time() > deadline) or streak[0] >= abort_after or yielded[0]:
                break
            pieces = list(chunk_lines(recording_lines(db, row["active_version"])))
            remaining[row["id"]] = len(pieces)
            if not pieces:
                with db:
                    finish_recording(row)
            for piece in pieces:
                text = request_text(row, piece)
                digest = sha256((prompt + text).encode()).hexdigest()
                chunk_id = sha256(f"{revision}:{row['active_version']}:{piece[0]['ordinal']}:{digest}".encode()).hexdigest()[:24]
                if guard and time.time() - checked[0] > 20:
                    checked[0] = time.time()
                    yielded[0] = machine_check(endpoint, pressure_limit=4 if tolerate_warning else 2)
                    if yielded[0]:
                        announce(f"Themes: pausing because {yielded[0]}")
                        break
                if STOP_REQUESTED.is_set():
                    yielded[0] = "the scheduler asked the run to pause"
                    break
                if chunk_id in done_chunks:
                    remaining[row["id"]] -= 1
                    if remaining[row["id"]] == 0:
                        with db:
                            finish_recording(row)
                    continue
                while len(pending) >= (workers if guard else workers * 2) and not yielded[0]:
                    finished, _ = wait(pending, timeout=1 if guard else None, return_when=FIRST_COMPLETED)
                    for future in finished:
                        complete(future)
                    if STOP_REQUESTED.is_set():
                        yielded[0] = "the scheduler asked the run to pause"
                    elif guard and time.time() - checked[0] > 20:
                        checked[0] = time.time()
                        yielded[0] = machine_check(endpoint, pressure_limit=4 if tolerate_warning else 2)
                        if yielded[0]:
                            announce(f"Themes: pausing because {yielded[0]}")
                if yielded[0]:
                    break
                pending[pool.submit(call_with_retry, endpoint, text, max_tokens, retry_tokens)] = (row, piece, digest, chunk_id)
                if totals["chunks"] and totals["chunks"] % 50 == 0 and totals["announced"] != totals["chunks"]:
                    totals["announced"] = totals["chunks"]
                    rate = totals["chunks"] / max(1, time.time() - begin)
                    announce(f"Themes: {totals['chunks']:,} chunks, {totals['items']:,} items, "
                             f"{totals['recordings_complete']:,} recordings complete, {rate*60:.1f} chunks/min")
            if yielded[0]:
                break
        limit_at = time.time() + grace if yielded[0] else None
        while pending:
            timeout = max(0.0, limit_at - time.time()) if limit_at else None
            finished, _ = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
            for future in finished:
                complete(future)
            if limit_at and time.time() >= limit_at:
                totals["chunks_left_unfinished"] = len(pending)  # Not recorded: they are redone next run.
                pending.clear()
    finally:
        pool.shutdown(wait=not yielded[0], cancel_futures=True)
    totals.pop("announced", None)
    summary = {"revision": revision, "model": model, "selected_recordings": len(recordings),
               "elapsed_s": round(time.time() - begin), **totals}
    if yielded[0]:
        raise YieldMachine(f"Paused because {yielded[0]}. Completed work is kept. {json.dumps(summary)}")
    if streak[0] >= abort_after:
        raise ConnectionError(f"Stopped after {streak[0]} consecutive failed chunks (LM Studio unreachable, model not "
                              f"loaded, or requests rejected). Completed work is kept. {json.dumps(summary)}")
    return summary


def progress(db):
    revision = db.execute("SELECT value FROM settings WHERE key='themes_revision'").fetchone()
    if not revision:
        return {"revision": None, "note": "The themes pass has not run"}
    revision = revision[0]
    threads = [dict(row) for row in db.execute("""
        SELECT r.thread,count(*) AS recordings,
            sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='themes' AND s.revision=?
                AND s.input_key=r.active_version AND s.status='complete')) AS complete
        FROM recording r WHERE r.present=1 AND r.active_version IS NOT NULL GROUP BY r.thread ORDER BY recordings DESC
    """, (revision,))]
    chunks = dict(db.execute("""SELECT count(*) AS chunks,sum(status='complete') AS complete,sum(status='failed') AS failed,
        coalesce(sum(kept),0) AS items FROM theme_chunk WHERE revision=?""", (revision,)).fetchone())
    return {"revision": revision, "threads": threads, "chunks": chunks,
            "recordings": sum(t["recordings"] for t in threads), "complete": sum(t["complete"] for t in threads)}


# ---------------------------------------------------------------------------------------------- grouping

STOP = set("""a an the and or of to in on at for with by from as is are was were be about my his her their our your its
this that these those idea ideas story stories concept theory explanation how why what when who death dream memory
time thing things new old one two first""".split())


def content_words(text):
    return {word for word in normalize(text or "").split() if word not in STOP and len(word) > 2}


def group_items(db, announce=lambda _: None):
    """Recompute groups of items that describe the same idea, story, work or event."""
    from .semantic import installed_model, load_model

    rows = db.execute("SELECT * FROM active_theme_item ORDER BY observed_at,start_ms").fetchall()
    moves = {row["item_key"]: json.loads(row["payload"])["to"] for row in db.execute("""
        SELECT c.item_key,c.payload FROM theme_correction c WHERE c.id=(SELECT max(id) FROM theme_correction
            WHERE item_key=c.item_key AND action='move')""")}
    renames = {row["item_key"]: json.loads(row["payload"])["title"] for row in db.execute("""
        SELECT c.item_key,c.payload FROM theme_correction c WHERE c.id=(SELECT max(id) FROM theme_correction
            WHERE item_key=c.item_key AND action='rename_group')""")}
    encoder = None
    path = installed_model(db)
    if path:
        try:
            encoder = load_model(path)
        except (OSError, ValueError):
            encoder = None
    parent = {}

    def find(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[max(a, b, key=order.get)] = min(a, b, key=order.get)

    order = {row["item_key"]: index for index, row in enumerate(rows)}
    by_type = defaultdict(list)
    for row in rows:
        parent[row["item_key"]] = row["item_key"]
        by_type[row["type"]].append(row)
    for kind, members in by_type.items():
        if kind in UNGROUPED or len(members) < 2:
            continue
        texts = [f"{row['title']}. {row['concept'] or ''}" for row in members]
        words = [content_words(text) | ({row["animal"]} if row["animal"] else set()) for text, row in zip(texts, members)]
        vectors = None
        if encoder is not None:
            import numpy as np
            vectors = np.asarray(encoder.encode(texts, use_multiprocessing=False), dtype="float32")
            vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9
        threshold = 0.9 if kind in {"death", "memory"} else 0.86
        for i in range(len(members)):
            similar = (vectors[i + 1:] @ vectors[i]) if vectors is not None else None
            for offset, j in enumerate(range(i + 1, len(members))):
                shared = words[i] & words[j]
                if not shared:
                    continue
                jaccard = len(shared) / len(words[i] | words[j])
                concept_match = (members[i]["concept"] and members[j]["concept"]
                                 and normalize(members[i]["concept"]) == normalize(members[j]["concept"])
                                 and kind in {"explanation", "recommendation", "story_idea", "invention"})
                if jaccard >= 0.6 or concept_match or (similar is not None and similar[offset] >= threshold
                                                       and jaccard >= 0.25):
                    union(members[i]["item_key"], members[j]["item_key"])
        announce(f"Grouped {len(members):,} {kind} items")
    root = {key: find(key) for key in parent}
    for key, target in moves.items():
        if key in root and target in root:
            root[key] = root[target]  # Moves one item; the rest of its former group stays together.
    clusters = defaultdict(list)
    for row in rows:
        clusters[root[row["item_key"]]].append(row)
    groups = {members[0]["item_key"]: members for members in clusters.values()}
    with db:
        db.execute("DELETE FROM theme_group")
        for anchor, members in groups.items():
            titles = Counter(row["title"] for row in members)
            title = next((renames[row["item_key"]] for row in reversed(members) if row["item_key"] in renames), None)
            title = title or max(titles, key=lambda t: (titles[t], -order[next(r["item_key"] for r in members
                                                                              if r["title"] == t)]))
            db.execute("""INSERT INTO theme_group(key,type,title,items,recordings,first_at,last_at,speakers,owners,areas,
                max_intensity,revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (
                anchor, Counter(row["type"] for row in members).most_common(1)[0][0], title, len(members),
                len({row["recording_id"] for row in members}), members[0]["observed_at"], members[-1]["observed_at"],
                json.dumps(sorted({row["speaker"] for row in members})),
                json.dumps(sorted({row["owner"] for row in members if row["owner"]})),
                json.dumps([a for a, _ in Counter(row["area"] for row in members).most_common(3)]),
                max(row["intensity"] or 0 for row in members), GROUP_REVISION))
            db.executemany("INSERT INTO theme_group_member VALUES (?,?)", ((anchor, row["item_key"]) for row in members))
    return {"items": len(rows), "groups": len(groups),
            "multi_mention_groups": sum(1 for members in groups.values() if len(members) > 1)}


def correct(db, item_key, action, reason, payload=None):
    if not reason.strip():
        raise ValueError("Give a reason for the correction")
    if action not in {"reject", "restore", "retitle", "move", "rename_group", "retype"}:
        raise ValueError("Unknown theme correction")
    if not db.execute("SELECT 1 FROM theme_item WHERE item_key=?", (item_key,)).fetchone():
        raise ValueError("Unknown item")
    payload = payload or {}
    if action == "retitle" and not str(payload.get("title", "")).strip():
        raise ValueError("Give the new title")
    if action == "rename_group" and not str(payload.get("title", "")).strip():
        raise ValueError("Give the new group name")
    if action == "retype" and payload.get("type") not in TYPES:
        raise ValueError("Unknown item type")
    if action == "move" and not db.execute("SELECT 1 FROM theme_item WHERE item_key=?", (payload.get("to"),)).fetchone():
        raise ValueError("Unknown target item")
    with db:
        correction = db.execute("INSERT INTO theme_correction(item_key,action,payload,reason) VALUES (?,?,?,?)",
                                (item_key, action, json.dumps(payload) if payload else None, reason)).lastrowid
    group_items(db)
    return correction
