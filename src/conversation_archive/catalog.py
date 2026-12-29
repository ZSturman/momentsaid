"""Collections: grouped theme items, the animal index, and the subject index."""
from collections import Counter, defaultdict
import json

from .explore import listed, present, recording_filters, item_rows
from .lexicon import SUBJECTS, canonical_animal
from .themes import TYPES, progress


def overview(db):
    types = {row["type"]: dict(row) for row in db.execute("""
        SELECT i.type,count(*) AS items,count(DISTINCT i.recording_id) AS recordings,min(i.stamp_local) AS first,
            max(i.stamp_local) AS last FROM active_theme_item i GROUP BY i.type""")}
    groups = {row["type"]: row["n"] for row in db.execute("SELECT type,count(*) AS n FROM theme_group GROUP BY type")}
    collections = [{"type": key, "label": label, "description": description, **types.get(key, {"items": 0}),
                    "groups": groups.get(key, 0)} for key, (label, description) in TYPES.items()]
    animals = db.execute("""SELECT count(DISTINCT value) AS species,count(*) AS mentions,count(DISTINCT recording_id) AS recordings
        FROM active_subject_mention WHERE facet='animal' AND value NOT IN ('animal','pet')""").fetchone()
    top_animals = [dict(r) for r in db.execute("""SELECT value,count(DISTINCT recording_id) AS recordings
        FROM active_subject_mention WHERE facet='animal' AND value NOT IN ('animal','pet') GROUP BY value
        ORDER BY recordings DESC LIMIT 14""")]
    areas = defaultdict(lambda: {"subjects": 0, "recordings": set()})
    for row in db.execute("SELECT value,family,recording_id FROM active_subject_mention WHERE facet='subject'"):
        areas[row["family"]]["recordings"].add(row["recording_id"])
    for key, (_, area, _) in SUBJECTS.items():
        areas[area]["subjects"] += 1
    return {"collections": collections, "animals": {**dict(animals), "top": top_animals},
            "subject_areas": [{"area": area, "subjects": data["subjects"], "recordings": len(data["recordings"])}
                              for area, data in areas.items()],
            "progress": progress(db),
            "count_definition": "Items are model-extracted moments; groups merge items that describe the same idea, "
                                "story, work or event across recordings"}


def groups(db, params):
    rows = item_rows(db, params)
    by_group = defaultdict(list)
    for row in rows:
        by_group[row["group_key"] or row["item_key"]].append(row)
    output = []
    for key, members in by_group.items():
        members.sort(key=lambda r: (r["stamp_local"] or "", r["start_ms"] or 0))
        first = members[0]
        titles = Counter(r["title"] for r in members)
        emotions = Counter(e for r in members for e in json.loads(r["emotions"] or "[]"))
        output.append({
            "key": key, "type": first["type"], "type_label": TYPES.get(first["type"], (first["type"],))[0],
            "title": first["group_title"] or titles.most_common(1)[0][0], "items": len(members),
            "recordings": len({r["recording_id"] for r in members}), "first": first["stamp_local"],
            "last": members[-1]["stamp_local"], "owners": sorted({r["owner"] for r in members if r["owner"]}),
            "speakers": sorted({r["sender"].split(" ")[0] for r in members}),
            "threads": sorted({r["thread"] for r in members}),
            "areas": [a for a, _ in Counter(r["area"] for r in members).most_common(3)],
            "concepts": [c for c, _ in Counter(r["concept"] for r in members if r["concept"]).most_common(4)],
            "animals": sorted({canonical_animal(r["animal"]) for r in members if r["animal"]}),
            "emotions": [e for e, _ in emotions.most_common(4)],
            "max_intensity": max(r["intensity"] or 0 for r in members),
            "fiction": any(r["fiction"] for r in members),
            "summary": max(members, key=lambda r: (len(json.loads(r["details"] or "[]")), len(r["summary"])))["summary"],
            "preview": {"recording_id": first["recording_id"], "start_ms": first["start_ms"], "quote": first["quote"]},
        })
    sort = params.get("sort") or "mentions"
    keyers = {"mentions": lambda g: (-g["items"], -g["recordings"], g["first"] or ""),
              "recordings": lambda g: (-g["recordings"], -g["items"]),
              "newest": lambda g: g["last"] or "", "oldest": lambda g: g["first"] or "",
              "intensity": lambda g: (-g["max_intensity"], -g["items"]), "title": lambda g: g["title"].casefold(),
              "span": lambda g: g["first"] or ""}
    reverse = sort == "newest"
    output.sort(key=keyers.get(sort, keyers["mentions"]), reverse=reverse)
    if sort == "span":
        from datetime import date
        output.sort(key=lambda g: -(date.fromisoformat(g["last"][:10]) - date.fromisoformat(g["first"][:10])).days
                    if g["first"] and g["last"] else 0)
    if params.get("min_items"):
        output = [g for g in output if g["items"] >= int(params["min_items"])]
    size = max(1, min(int(params.get("size") or 60), 300))
    page = max(0, int(params.get("page") or 0))
    facet_owner = Counter(o for g in output for o in g["owners"])
    facet_area = Counter(a for g in output for a in g["areas"][:1])
    return {"total": len(output), "items": len(rows), "page": page, "size": size,
            "groups": output[page * size:(page + 1) * size],
            "facets": {"owner": facet_owner.most_common(30), "area": facet_area.most_common(40)},
            "count_definition": "Groups of items describing the same idea, story, work or event; items are mentions"}


def group_detail(db, key):
    group = db.execute("SELECT * FROM theme_group WHERE key=?", (key,)).fetchone()
    rows = item_rows(db, {"group_key": key}) if group else item_rows(db, {})
    if not group:
        rows = [row for row in rows if row["item_key"] == key]
        if not rows:
            return None
    rows = sorted(rows, key=lambda r: (r["stamp_local"] or "", r["start_ms"] or 0))
    members = [present("items", row) for row in rows]
    detail_counts = Counter(d for m in members for d in m["details"])
    return {"key": key, "title": group["title"] if group else members[0]["title"],
            "type": rows[0]["type"], "type_label": TYPES.get(rows[0]["type"], (rows[0]["type"],))[0],
            "items": members, "recordings": len({m["recording_id"] for m in members}),
            "first": members[0]["date"], "last": members[-1]["date"],
            "recurring_details": [d for d, n in detail_counts.most_common(20) if n > 1],
            "count_definition": "Every item in the group, oldest first"}


def group_dossier(db, key, refresh=False):
    from .narrative import write
    detail = group_detail(db, key)
    if not detail:
        return None
    evidence = [{"date": m["date"], "speaker": m["speaker"], "quote": m["quote"],
                 "interpretation": f"{m['title']}: {m['interpretation']} Details: {'; '.join(m['details'])}",
                 "recording_id": m["recording_id"], "start_ms": m["start_ms"]} for m in detail["items"]]
    return write(db, "group:" + key, f"{detail['type_label']}: {detail['title']}", evidence, refresh=refresh)


def animals(db, params):
    where, args = recording_filters(params)
    rows = db.execute(f"""
        SELECT m.value,m.family,count(*) AS mentions,count(DISTINCT m.recording_id) AS recordings,
            min(r.stamp_local) AS first,max(r.stamp_local) AS last,
            group_concat(DISTINCT substr(r.sender,1,instr(r.sender || ' ',' ')-1)) AS speakers,
            group_concat(DISTINCT lower(m.surface)) AS surfaces
        FROM active_subject_mention m JOIN eligible_recording r ON r.id=m.recording_id
        WHERE m.facet='animal' AND {' AND '.join(where)} GROUP BY m.value ORDER BY recordings DESC
    """, args).fetchall()
    by_speaker = defaultdict(Counter)
    for row in db.execute(f"""SELECT m.value,substr(r.sender,1,instr(r.sender || ' ',' ')-1) AS speaker,
        count(DISTINCT m.recording_id) AS n FROM active_subject_mention m JOIN eligible_recording r ON r.id=m.recording_id
        WHERE m.facet='animal' AND {' AND '.join(where)} GROUP BY m.value,speaker""", args):
        by_speaker[row["value"]][row["speaker"]] = row["n"]
    stories = Counter()
    named = defaultdict(set)
    for row in item_rows(db, {**params, "type": "animal"}):
        kind = canonical_animal(row["animal"]) or ""
        stories[kind] += 1
        if row["concept"] and row["concept"][:1].isupper() and canonical_animal(row["concept"]) != kind:
            named[kind or "animal"].add(row["concept"])
    species = [{**dict(row), "speakers": dict(by_speaker[row["value"]]),
                "stories": stories.get(row["value"], 0), "names": sorted(named.get(row["value"], ()))[:12],
                "surfaces": sorted(set((row["surfaces"] or "").split(",")))[:8]} for row in rows]
    families = Counter()
    for item in species:
        families[item["family"]] += item["recordings"]
    return {"species": species, "families": [{"family": f, "recordings": n} for f, n in families.most_common()],
            "named_animals": sorted({(animal, name) for animal, names in named.items() for name in names}),
            "story_count": sum(stories.values()),
            "count_definition": "Recordings that name the animal at least once (idioms such as 'sick as a dog', sports "
                                "teams and the Python language are excluded); stories are model-extracted animal items"}


def subjects(db, params):
    where, args = recording_filters(params)
    rows = db.execute(f"""
        SELECT m.value,count(*) AS mentions,count(DISTINCT m.recording_id) AS recordings,min(r.stamp_local) AS first,
            max(r.stamp_local) AS last
        FROM active_subject_mention m JOIN eligible_recording r ON r.id=m.recording_id
        WHERE m.facet='subject' AND {' AND '.join(where)} GROUP BY m.value
    """, args).fetchall()
    counts = {row["value"]: dict(row) for row in rows}
    by_speaker = defaultdict(Counter)
    by_year = defaultdict(Counter)
    for row in db.execute(f"""SELECT m.value,substr(r.sender,1,instr(r.sender || ' ',' ')-1) AS speaker,
        substr(r.stamp_local,1,4) AS year,count(DISTINCT m.recording_id) AS n
        FROM active_subject_mention m JOIN eligible_recording r ON r.id=m.recording_id
        WHERE m.facet='subject' AND {' AND '.join(where)} GROUP BY m.value,speaker,year""", args):
        by_speaker[row["value"]][row["speaker"]] += row["n"]
        by_year[row["value"]][row["year"]] += row["n"]
    explanations = Counter()
    for row in db.execute("SELECT area,type,count(*) AS n FROM active_theme_item GROUP BY area,type"):
        explanations[(row["area"], row["type"])] = row["n"]
    areas = defaultdict(list)
    for key, (label, area, _) in SUBJECTS.items():
        data = counts.get(key, {"mentions": 0, "recordings": 0, "first": None, "last": None})
        areas[area].append({"value": key, "label": label, **data, "speakers": dict(by_speaker[key]),
                            "years": dict(sorted(by_year[key].items()))})
    return {"areas": [{"area": area, "subjects": sorted(items, key=lambda s: -s["recordings"])}
                      for area, items in areas.items()],
            "count_definition": "Recordings with at least one lexicon match for the subject"}


def person_portrait(db, name, year=None, refresh=False):
    from .answers import claims as claim_rows, evidence
    from .narrative import write
    from .planner import make_plan
    plan = make_plan("", start=f"{year}-01-01" if year else None, end=f"{int(year) + 1}-01-01" if year else None)
    rows = claim_rows(db, plan, subject=name, importance=["high", "medium"],
                      order="CASE c.importance WHEN 'high' THEN 0 ELSE 1 END,r.stamp_local", limit=40)
    items = sorted((evidence(row) for row in rows), key=lambda e: e["date"] or "")
    if not items:
        return {"notice": f"No extracted facts about {name}{' in ' + str(year) if year else ''}."}
    material = [{"date": e["date"], "speaker": e["speaker"], "quote": e["quote"], "interpretation": e["description"],
                 "recording_id": e["recording_id"], "start_ms": e["start_ms"]} for e in items]
    return write(db, f"person:{name}:{year or 'all'}", f"{name}'s life{' in ' + str(year) if year else ''}", material,
                 refresh=refresh)
