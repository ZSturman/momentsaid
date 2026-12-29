"""Faceted exploration and the interactive chronicle.

One filter vocabulary applies to every unit the archive stores:
- items: model-extracted themes (story ideas, theories, explanations, deaths, emotional moments, ...)
- facts: model and rule claims
- moments: transcript passages that match a text search
- mentions: lexicon matches for animals and fine-grained subjects
- recordings: whole messages

Counts are always of the unit shown. All values are bound parameters.
"""
from collections import Counter, defaultdict
import csv
import io
import json
import re

from .answers import EARLIEST, LATEST
from .extract import first_name
from .lexicon import canonical_animal
from .participants import active
from .themes import TYPES

UNITS = {"items", "facts", "moments", "mentions", "recordings"}
SORTS = {"newest", "oldest", "relevance", "longest", "intensity", "confidence", "mentions"}
GROUPS = {"", "year", "month", "thread", "speaker", "type", "area", "kind", "value", "owner", "group"}
WORD = re.compile(r"[^\W_]+\*?", re.UNICODE)
FIRST = "substr(r.sender,1,instr(r.sender || ' ',' ')-1)"


def listed(params, key):
    value = params.get(key) or ""
    return [item.strip() for item in value.split(",") if item.strip()][:60]


def fts_query(text):
    """User words to a safe FTS5 query: phrases in quotes stay phrases, `-word` excludes, `a OR b` is allowed."""
    parts, negative = [], []
    for phrase in re.findall(r'"([^"]+)"', text):
        words = WORD.findall(phrase)
        if words:
            parts.append('"' + " ".join(w.rstrip("*") for w in words) + '"')
    text = re.sub(r'"[^"]*"', " ", text)
    tokens = text.split()
    for index, token in enumerate(tokens):
        if token == "OR" and parts and index + 1 < len(tokens):
            parts.append("OR")
            continue
        exclude = token.startswith("-")
        words = WORD.findall(token)
        for word in words:
            term = f'"{word.rstrip("*")}"' + ("*" if word.endswith("*") else "")
            (negative if exclude else parts).append(term)
    while parts and parts[-1] == "OR":
        parts.pop()
    if not parts:
        return None
    query = " ".join(parts)
    if negative:
        query = f"({query}) NOT " + " NOT ".join(negative)
    return query


def recording_filters(params, *, dates=True):
    """Conditions on the recording `r` shared by every unit."""
    where, args = ["r.present=1"], []

    def inlist(column, values):
        where.append(f"{column} IN ({','.join('?' for _ in values)})")
        args.extend(values)

    if threads := listed(params, "thread"):
        inlist("r.thread", threads)
    if speakers := listed(params, "speaker"):
        inlist(FIRST if not any(map(active().label_of, speakers)) else "r.sender",
               [active().label_of(name) or name for name in speakers])
    if dates and params.get("axis") != "event":
        if params.get("start"):
            where.append("r.stamp_local>=?")
            args.append(params["start"])
        if params.get("end"):
            where.append("r.stamp_local<?")
            args.append(params["end"])
    if weekdays := listed(params, "weekday"):
        inlist("strftime('%w',r.stamp_local)", weekdays)
    if params.get("hour_from") or params.get("hour_to"):
        where.append("CAST(strftime('%H',r.stamp_local) AS INTEGER) BETWEEN ? AND ?")
        args.extend([int(params.get("hour_from") or 0), int(params.get("hour_to") or 23)])
    if params.get("min_minutes"):
        where.append("coalesce(r.duration_ms,0)>=?")
        args.append(float(params["min_minutes"]) * 60000)
    if params.get("max_minutes"):
        where.append("coalesce(r.duration_ms,0)<=?")
        args.append(float(params["max_minutes"]) * 60000)
    topic_exists = "EXISTS (SELECT 1 FROM active_topic_mention tm WHERE tm.recording_id=r.id AND tm.topic {})"
    if topics := listed(params, "topic"):
        where.append(topic_exists.format(f"IN ({','.join('?' for _ in topics)})"))
        args.extend(topics)
    for topic in listed(params, "topic_all"):
        where.append(topic_exists.format("=?"))
        args.append(topic)
    for topic in listed(params, "topic_not"):
        where.append("NOT " + topic_exists.format("=?"))
        args.append(topic)
    for facet, key in (("subject", "subject"), ("animal", "animal")):
        if values := listed(params, key):
            where.append(f"""EXISTS (SELECT 1 FROM active_subject_mention sm WHERE sm.recording_id=r.id
                AND sm.facet='{facet}' AND sm.value IN ({','.join('?' for _ in values)}))""")
            args.extend(values)
    if params.get("has_items"):
        where.append("EXISTS (SELECT 1 FROM active_theme_item ti WHERE ti.recording_id=r.id AND ti.type=?)")
        args.append(params["has_items"])
    where.append("""NOT EXISTS (SELECT 1 FROM exclusion x WHERE (x.kind='recording' AND x.value=r.id)
        OR (x.kind='speaker' AND x.value=r.sender) OR (x.kind='person' AND x.value=""" + FIRST + "))")
    return where, args


def event_window(params, earliest, latest):
    if params.get("axis") != "event":
        return [], []
    where, args = [], []
    if params.get("start"):
        where.append(f"{latest}>?")
        args.append(params["start"])
    if params.get("end"):
        where.append(f"{earliest}<?")
        args.append(params["end"])
    return where, args


def item_rows(db, params):
    where, args = recording_filters(params)
    joins = ""
    rank = "0"
    if query := fts_query(params.get("q", "")):
        joins = """JOIN (SELECT ti.item_key AS key,min(bm25(theme_item_fts)) AS rank FROM theme_item_fts
                   JOIN theme_item ti ON ti.rowid=theme_item_fts.rowid WHERE theme_item_fts MATCH ? GROUP BY ti.item_key) h
                   ON h.key=i.item_key"""
        args.insert(0, query)
        rank = "h.rank"
    if types := listed(params, "type"):
        where.append(f"i.type IN ({','.join('?' for _ in types)})")
        args.extend(types)
    if areas := listed(params, "area"):
        where.append(f"i.area IN ({','.join('?' for _ in areas)})")
        args.extend(areas)
    if emotions := listed(params, "emotion"):
        where.append(f"EXISTS (SELECT 1 FROM json_each(i.emotions) e WHERE e.value IN ({','.join('?' for _ in emotions)}))")
        args.extend(emotions)
    if params.get("min_intensity"):
        where.append("coalesce(i.intensity,0)>=?")
        args.append(int(params["min_intensity"]))
    if params.get("fiction") in {"0", "1"}:
        where.append("i.fiction=?")
        args.append(int(params["fiction"]))
    if owners := listed(params, "owner"):
        where.append(f"i.owner IN ({','.join('?' for _ in owners)})")
        args.extend(owners)
    if params.get("about"):
        where.append("(i.owner=? OR EXISTS (SELECT 1 FROM json_each(i.people) p WHERE p.value=?) OR i.title LIKE ?)")
        args.extend([params["about"], params["about"], f"%{params['about']}%"])
    if params.get("group_key"):
        where.append("g.group_key=?")
        args.append(params["group_key"])
    earliest = "coalesce(t.earliest,CASE WHEN t.precision='holds at recording' THEN substr(i.observed_at,1,10) END)"
    latest = "coalesce(t.latest,CASE WHEN t.precision='holds at recording' THEN date(substr(i.observed_at,1,10),'+1 day') END)"
    extra, extra_args = event_window(params, earliest, latest)
    where.extend(extra)
    args.extend(extra_args)
    rows = db.execute(f"""
        SELECT i.*,r.sender,r.duration_ms,{rank} AS rank,{earliest} AS earliest,{latest} AS latest,t.precision,
            t.expression AS time_expression,g.group_key,tg.title AS group_title,tg.items AS group_items,
            tg.recordings AS group_recordings
        FROM active_theme_item i {joins}
        JOIN eligible_recording r ON r.id=i.recording_id
        LEFT JOIN temporal_extent t ON t.id=i.event_time
        LEFT JOIN theme_group_member g ON g.item_key=i.item_key
        LEFT JOIN theme_group tg ON tg.key=g.group_key
        WHERE {' AND '.join(where)}
    """, args).fetchall()
    if animals := listed(params, "item_animal"):
        wanted = {canonical_animal(a) for a in animals}
        rows = [row for row in rows if canonical_animal(row["animal"]) in wanted]
    return rows


def fact_rows(db, params):
    where, args = recording_filters(params)
    joins, rank = "", "0"
    if query := fts_query(params.get("q", "")):
        joins = """JOIN (SELECT cl.id AS id,bm25(claim_fts) AS rank FROM claim_fts JOIN claim cl ON cl.rowid=claim_fts.rowid
                   WHERE claim_fts MATCH ?) h ON h.id=c.id"""
        args.insert(0, query)
        rank = "h.rank"
    for key, column in (("kind", "c.kind"), ("modality", "c.modality"), ("importance", "c.importance"),
                        ("category", "c.category")):
        if values := listed(params, key):
            where.append(f"{column} IN ({','.join('?' for _ in values)})")
            args.extend(values)
    if params.get("about"):
        where.append("(c.subject=? OR c.object=? OR c.subject LIKE ?)")
        args.extend([params["about"], params["about"], params["about"] + "'s %"])
    extra, extra_args = event_window(params, EARLIEST, LATEST)
    where.extend(extra)
    args.extend(extra_args)
    return db.execute(f"""
        SELECT c.*,r.sender,r.thread,r.stamp_local,r.zone,r.duration_ms,{rank} AS rank,{EARLIEST} AS earliest,
            {LATEST} AS latest,t.precision,t.expression AS time_expression
        FROM active_claim c {joins} JOIN eligible_recording r ON r.id=c.recording_id
        LEFT JOIN temporal_extent t ON t.id=c.event_time
        WHERE {' AND '.join(where)}
    """, args).fetchall()


def moment_rows(db, params):
    query = fts_query(params.get("q", ""))
    if not query:
        return []
    where, args = recording_filters(params)
    return db.execute(f"""
        SELECT p.id,p.start_ms,p.end_ms,p.text,r.id AS recording_id,r.sender,r.thread,r.stamp_local,r.zone,r.duration_ms,
            bm25(passage_fts) AS rank,snippet(passage_fts,0,'[',']','…',24) AS snippet
        FROM passage_fts JOIN passage p ON p.id=passage_fts.rowid JOIN eligible_recording r ON r.active_version=p.version
        WHERE passage_fts MATCH ? AND {' AND '.join(where)} LIMIT 5000
    """, [query, *args]).fetchall()


def mention_rows(db, params):
    where, args = recording_filters(params)
    facet = params.get("facet") if params.get("facet") in {"animal", "subject"} else None
    if facet:
        where.append("m.facet=?")
        args.append(facet)
    for key, column in (("value", "m.value"), ("family", "m.family")):
        if values := listed(params, key):
            where.append(f"{column} IN ({','.join('?' for _ in values)})")
            args.extend(values)
    if params.get("q"):
        where.append("s.text LIKE ?")
        args.append(f"%{params['q']}%")
    return db.execute(f"""
        SELECT m.id,m.facet,m.value,m.family,m.surface,m.start_ms,m.end_ms,s.text,r.id AS recording_id,r.sender,
            r.thread,r.stamp_local,r.zone,r.duration_ms,0 AS rank
        FROM active_subject_mention m JOIN eligible_recording r ON r.id=m.recording_id JOIN segment s ON s.id=m.segment_id
        WHERE {' AND '.join(where)}
    """, args).fetchall()


def recording_rows(db, params):
    where, args = recording_filters(params)
    joins, rank = "", "0"
    if query := fts_query(params.get("q", "")):
        joins = """JOIN (SELECT p.version AS version,min(bm25(passage_fts)) AS rank,count(*) AS hits FROM passage_fts
                   JOIN passage p ON p.id=passage_fts.rowid WHERE passage_fts MATCH ? GROUP BY p.version) h
                   ON h.version=r.active_version"""
        args.insert(0, query)
        rank = "h.rank"
    return db.execute(f"""
        SELECT r.id AS recording_id,r.id,r.sender,r.thread,r.stamp_local,r.zone,r.duration_ms,{rank} AS rank,
            length(tr.text) AS characters,substr(tr.text,1,320) AS text
        FROM eligible_recording r {joins} JOIN transcript tr ON tr.id=r.active_version
        WHERE {' AND '.join(where)}
    """, args).fetchall()


def present(unit, row):
    """A uniform result card. `interpretation` is model or rule text; `quote` is always transcript text."""
    base = {"unit": unit, "recording_id": row["recording_id"], "speaker": row["sender"], "thread": row["thread"],
            "date": row["stamp_local"], "zone": row["zone"], "start_ms": row["start_ms"] if "start_ms" in row.keys() else None,
            "duration_ms": row["duration_ms"]}
    if unit == "items":
        return {**base, "id": row["id"], "item_key": row["item_key"], "type": row["type"],
                "type_label": TYPES.get(row["type"], (row["type"],))[0], "title": row["title"],
                "interpretation": row["summary"], "details": json.loads(row["details"] or "[]"),
                "area": row["area"], "concept": row["concept"], "owner": row["owner"],
                "people": json.loads(row["people"] or "[]"), "animal": canonical_animal(row["animal"]),
                "emotions": json.loads(row["emotions"] or "[]"), "intensity": row["intensity"],
                "fiction": bool(row["fiction"]), "quote": row["quote"], "confidence": row["confidence"],
                "event_time": {"earliest": row["earliest"], "latest_exclusive": row["latest"],
                               "precision": row["precision"], "expression": row["time_expression"]},
                "group_key": row["group_key"], "group_title": row["group_title"], "group_items": row["group_items"],
                "group_recordings": row["group_recordings"], "end_ms": row["end_ms"]}
    if unit == "facts":
        return {**base, "id": row["id"], "claim_id": row["id"], "claim_key": row["claim_key"], "kind": row["kind"],
                "title": f"{row['subject']} {row['predicate'] or ''} {row['object'] or ''}".strip(),
                "interpretation": row["description"], "quote": row["quote"], "modality": row["modality"],
                "importance": row["importance"], "category": row["category"], "subject": row["subject"],
                "confidence": row["confidence"], "method": row["method"], "end_ms": row["end_ms"],
                "event_time": {"earliest": row["earliest"], "latest_exclusive": row["latest"],
                               "precision": row["precision"], "expression": row["time_expression"]}}
    if unit == "moments":
        return {**base, "id": row["id"], "quote": row["text"], "snippet": row["snippet"], "end_ms": row["end_ms"]}
    if unit == "mentions":
        return {**base, "id": row["id"], "facet": row["facet"], "value": row["value"], "family": row["family"],
                "surface": row["surface"], "quote": row["text"].strip(), "end_ms": row["end_ms"]}
    return {**base, "id": row["id"], "quote": row["text"], "characters": row["characters"]}


GROUP_KEYS = {
    "year": lambda r: (r["stamp_local"] or "")[:4] or "Undated",
    "month": lambda r: (r["stamp_local"] or "")[:7] or "Undated",
    "thread": lambda r: r["thread"],
    "speaker": lambda r: first_name(r["sender"]),
}


def group_key(unit, group, row):
    if group in GROUP_KEYS:
        return GROUP_KEYS[group](row)
    keys = row.keys()
    column = {"type": "type", "area": "area", "kind": "kind", "value": "value", "owner": "owner",
              "group": "group_title"}.get(group)
    if column and column in keys:
        value = row[column]
        if group == "type":
            return TYPES.get(value, (value,))[0]
        return value or "None"
    return ""


def sort_rows(rows, sort, unit):
    if sort == "relevance":
        return sorted(rows, key=lambda r: (r["rank"] or 0, r["stamp_local"] or ""))
    if sort == "oldest":
        return sorted(rows, key=lambda r: (r["stamp_local"] or "9", r["start_ms"] if "start_ms" in r.keys() and r["start_ms"] else 0))
    if sort == "longest":
        return sorted(rows, key=lambda r: -(r["duration_ms"] or 0))
    if sort == "intensity" and unit == "items":
        return sorted(rows, key=lambda r: (-(r["intensity"] or 0), r["stamp_local"] or ""))
    if sort == "confidence" and "confidence" in (rows[0].keys() if rows else ()):
        return sorted(rows, key=lambda r: -(r["confidence"] or 0))
    if sort == "mentions" and unit == "items":
        return sorted(rows, key=lambda r: (-(r["group_items"] or 1), r["group_title"] or "", r["stamp_local"] or ""))
    return sorted(rows, key=lambda r: r["stamp_local"] or "", reverse=True)


FACETS = {
    "items": ["type", "area", "owner", "emotions"],
    "facts": ["kind", "importance", "modality", "subject"],
    "mentions": ["facet", "value", "family"],
    "moments": [],
    "recordings": [],
}


def facets(unit, rows):
    counts = {"thread": Counter(), "speaker": Counter(), "year": Counter()}
    for name in FACETS[unit]:
        counts[name] = Counter()
    for row in rows:
        counts["thread"][row["thread"]] += 1
        counts["speaker"][first_name(row["sender"])] += 1
        counts["year"][(row["stamp_local"] or "")[:4] or "Undated"] += 1
        for name in FACETS[unit]:
            value = row[name]
            if name == "emotions":
                for emotion in json.loads(value or "[]"):
                    counts[name][emotion] += 1
            elif value is not None:
                counts[name][value] += 1
    output = {}
    for name, counter in counts.items():
        items = counter.most_common(80) if name != "year" else sorted(counter.items())
        output[name] = [{"value": value, "count": count,
                         **({"label": TYPES[value][0]} if name == "type" and value in TYPES else {})}
                        for value, count in items]
    return output


def explore(db, params):
    unit = params.get("unit") if params.get("unit") in UNITS else "items"
    sort = params.get("sort") if params.get("sort") in SORTS else ("relevance" if params.get("q") else "newest")
    group = params.get("group") if params.get("group") in GROUPS else ""
    fetch = {"items": item_rows, "facts": fact_rows, "moments": moment_rows, "mentions": mention_rows,
             "recordings": recording_rows}[unit]
    rows = fetch(db, params)
    ordered = sort_rows(rows, sort, unit)
    groups = []
    if group:
        totals = Counter(group_key(unit, group, row) for row in ordered)
        order = sorted(totals, key=lambda key: (-totals[key], key)) if group not in {"year", "month"} else sorted(totals)
        rank = {key: index for index, key in enumerate(order)}
        ordered = sorted(ordered, key=lambda row: rank[group_key(unit, group, row)])
        groups = [{"key": key, "count": totals[key]} for key in order]
    size = max(1, min(int(params.get("size") or 40), 200))
    page = max(0, int(params.get("page") or 0))
    window = ordered[page * size:(page + 1) * size]
    results = []
    for row in window:
        item = present(unit, row)
        if group:
            item["group"] = group_key(unit, group, row)
        results.append(item)
    return {"unit": unit, "sort": sort, "group": group, "total": len(rows), "page": page, "size": size,
            "recordings": len({row["recording_id"] for row in rows}), "results": results, "groups": groups,
            "facets": facets(unit, rows), "count_definition": f"Distinct {unit} matching every filter"}


def export_csv(db, params):
    params = {**params, "page": "0", "size": "200"}
    unit = params.get("unit") if params.get("unit") in UNITS else "items"
    fetch = {"items": item_rows, "facts": fact_rows, "moments": moment_rows, "mentions": mention_rows,
             "recordings": recording_rows}[unit]
    rows = sort_rows(fetch(db, params), params.get("sort") or "newest", unit)[:20000]
    buffer = io.StringIO()
    columns = ["date", "zone", "thread", "speaker", "recording_id", "start_ms", "title", "interpretation", "quote",
               "type", "kind", "area", "owner", "value"]
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        item = present(unit, row)
        item["type"] = item.get("type_label") or item.get("type")
        writer.writerow(item)
    return buffer.getvalue()


# --------------------------------------------------------------------------------------------- chronicle

def overlay_series(db, spec, where, args):
    """Per-day distinct recordings for one overlay: topic:<id>, subject:<id>, animal:<id>, type:<item type>,
    q:<words>, person:<name>."""
    kind, _, value = spec.partition(":")
    if not value:
        return None
    base = f"FROM eligible_recording r WHERE {' AND '.join(where)}"
    if kind == "topic":
        sql = f"SELECT date(r.stamp_local) d,count(*) n {base} AND EXISTS (SELECT 1 FROM active_topic_mention m WHERE m.recording_id=r.id AND m.topic=?) GROUP BY d"
    elif kind in {"subject", "animal"}:
        sql = f"SELECT date(r.stamp_local) d,count(*) n {base} AND EXISTS (SELECT 1 FROM active_subject_mention m WHERE m.recording_id=r.id AND m.facet='{kind}' AND m.value=?) GROUP BY d"
    elif kind == "type":
        sql = f"SELECT date(r.stamp_local) d,count(*) n {base} AND EXISTS (SELECT 1 FROM active_theme_item i WHERE i.recording_id=r.id AND i.type=?) GROUP BY d"
    elif kind == "person":
        sql = f"""SELECT date(r.stamp_local) d,count(*) n {base} AND EXISTS (SELECT 1 FROM active_claim c WHERE c.recording_id=r.id
                  AND (c.subject=? OR c.object=?)) GROUP BY d"""
        rows = db.execute(sql, [*args, value, value]).fetchall()
        return {row["d"]: row["n"] for row in rows if row["d"]}
    elif kind == "q":
        query = fts_query(value)
        if not query:
            return None
        sql = f"""SELECT date(r.stamp_local) d,count(*) n {base} AND r.active_version IN (SELECT p.version FROM passage_fts
                  JOIN passage p ON p.id=passage_fts.rowid WHERE passage_fts MATCH ?) GROUP BY d"""
        value = query
    else:
        return None
    return {row["d"]: row["n"] for row in db.execute(sql, [*args, value]).fetchall() if row["d"]}


def chronicle(db, params):
    from .longitudinal import life_phases
    from .people import clean_phases
    from .planner import make_plan

    where, args = recording_filters(params)
    lanes = defaultdict(dict)
    for row in db.execute(f"""
        SELECT r.thread,r.sender,date(r.stamp_local) AS d,count(*) AS n,round(sum(coalesce(r.duration_ms,0))/60000.0,1) AS minutes
        FROM eligible_recording r WHERE {' AND '.join(where)} AND r.stamp_local IS NOT NULL GROUP BY r.thread,r.sender,d
    """, args):
        lanes[(row["thread"], row["sender"])][row["d"]] = [row["n"], row["minutes"]]
    overlays = {}
    for spec in listed(params, "overlay")[:8]:
        series = overlay_series(db, spec, where, args)
        if series is not None:
            overlays[spec] = series
    types = listed(params, "types") or ["story_idea", "death", "invention", "theory", "dream", "memory", "animal"]
    marker_where = list(where) + [f"i.type IN ({','.join('?' for _ in types)})"]
    items = [{"kind": "item", "type": row["type"], "title": row["title"], "date": row["stamp_local"],
              "recording_id": row["recording_id"], "start_ms": row["start_ms"], "intensity": row["intensity"],
              "speaker": first_name(row["sender"]), "group_key": row["group_key"], "summary": row["summary"],
              "earliest": row["earliest"], "latest": row["latest"]}
             for row in db.execute(f"""
        SELECT i.type,i.title,i.summary,i.stamp_local,i.recording_id,i.start_ms,i.intensity,r.sender,g.group_key,
            t.earliest,t.latest
        FROM active_theme_item i JOIN eligible_recording r ON r.id=i.recording_id
        LEFT JOIN theme_group_member g ON g.item_key=i.item_key LEFT JOIN temporal_extent t ON t.id=i.event_time
        WHERE {' AND '.join(marker_where)} ORDER BY i.stamp_local LIMIT 4000
    """, [*args, *types])]
    events = [{"kind": "event", "type": row["kind"], "title": row["description"], "date": row["stamp_local"],
               "recording_id": row["recording_id"], "start_ms": row["start_ms"], "speaker": first_name(row["sender"]),
               "subject": row["subject"], "earliest": row["earliest"], "latest": row["latest"],
               "precision": row["precision"]}
              for row in db.execute(f"""
        SELECT c.kind,c.description,c.subject,c.recording_id,c.start_ms,r.sender,r.stamp_local,{EARLIEST} AS earliest,
            {LATEST} AS latest,t.precision
        FROM active_claim c JOIN eligible_recording r ON r.id=c.recording_id LEFT JOIN temporal_extent t ON t.id=c.event_time
        WHERE {' AND '.join(where)} AND c.importance='high' AND c.method='llm'
          AND c.kind IN ('event','employment','location','relationship','health','education','decision')
          AND c.modality IN ('actual','habitual_past') ORDER BY r.stamp_local LIMIT 3000
    """, args)]
    phases = {}
    for person in listed(params, "phases") or active().names.values():
        phases[person] = clean_phases(life_phases(db, make_plan(""), person))
    days = sorted({day for lane in lanes.values() for day in lane})
    return {"lanes": [{"thread": thread, "sender": sender, "days": days_map,
                       "recordings": sum(v[0] for v in days_map.values())}
                      for (thread, sender), days_map in sorted(lanes.items(), key=lambda kv: (kv[0][0], kv[0][1]))],
            "overlays": overlays, "markers": items, "events": events, "phases": phases,
            "range": {"first": days[0] if days else None, "last": days[-1] if days else None},
            "count_definition": "Lanes count recordings per day; overlays count recordings per day that match"}
