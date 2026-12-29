"""Who is in the archive: the owner ("I" in questions) and the people they exchange recordings with.

Names come from `participants.json` next to the database, which stays private with the rest of the data. Without
that file they are derived from the sender labels and conversation names of the ingested recordings. The active set
is refreshed by `connect()` and after each ingest; one process works with one archive.

    {"owner": "Alex R",
     "people": [{"label": "Alex R", "name": "Alex", "aliases": ["lex"]}, {"label": "Jordan M", "name": "Jordan"}]}

`label` is the sender or conversation as the export writes it, `name` is how answers and extracted facts name the person.
The owner's name is part of the model prompts, so changing it later makes the model read every recording again.
"""
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import json
import os
import re
import sqlite3

FILE = "participants.json"
EXPORT_LABEL = re.compile(r"\w[\w'’.-]*(?: [\w'’.-]+)* \w")  # "Jordan M": how Marco Polo names a conversation.


@dataclass(frozen=True)
class Participants:
    owner_label: str | None = None
    names: dict = field(default_factory=dict)     # label -> name, owner first
    aliases: dict = field(default_factory=dict)   # casefolded spelling -> name
    examples: dict = field(default_factory=dict)  # optional private wording for the prompt examples
    source: str = "none"

    @property
    def owner(self):
        return self.names.get(self.owner_label)

    @property
    def partners(self):
        return [name for label, name in self.names.items() if label != self.owner_label]

    def label_of(self, name):
        return next((label for label, known in self.names.items() if known.casefold() == name.casefold()), None)


def build(owner, people, examples=None, source="configured"):
    people = sorted(people, key=lambda person: person["label"] != owner)
    names, aliases = {}, {}
    for person in people:
        label, name = person["label"], person.get("name") or person["label"].split(" ")[0]
        names[label] = name
        for spelling in (name, label, *person.get("aliases", [])):
            aliases.setdefault(spelling.casefold(), name)
    return Participants(owner, names, aliases, dict(examples or {}), source)


def configured(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    people = data.get("people") if isinstance(data, dict) else None
    if (not isinstance(people, list) or not all(isinstance(p, dict) and isinstance(p.get("label"), str) and p["label"].strip()
                                                for p in people) or data.get("owner") not in {p["label"] for p in people}):
        raise ValueError(f'{path.name} needs "people", each with a "label", and an "owner" that is one of those labels')
    return build(data["owner"], people, data.get("prompt_examples"))


def derived(db):
    """The owner sends to several conversations, or is the sender a conversation is not named after."""
    try:
        rows = db.execute("SELECT thread,sender,count(*) FROM recording WHERE present=1 GROUP BY thread,sender").fetchall()
    except sqlite3.OperationalError:  # Before the first migration.
        return Participants()
    threads = {row[0] for row in rows if row[0] and row[0] != "Unassigned"}
    sent, reach = Counter(), Counter()
    for _, sender, count in rows:
        if sender and sender != "Unknown":
            sent[sender] += count
            reach[sender] += 1
    if not sent:
        return Participants()
    owner = max(sent, key=lambda s: (s not in threads, reach[s], sent[s], s))
    labels = [owner, *sorted(sent.keys() - {owner}, key=lambda s: (-sent[s], s)),
              *sorted(t for t in threads - sent.keys() if EXPORT_LABEL.fullmatch(t))]
    first = Counter(label.split(" ")[0] for label in labels)
    # Two people called Sam keep their full labels, so facts about them stay apart.
    return build(owner, [{"label": label, "name": label if first[label.split(" ")[0]] > 1 else label.split(" ")[0]}
                         for label in labels], source="derived")


def senders(db):
    """Names of participants who have recordings of their own, owner first."""
    sent = {row[0] for row in db.execute("SELECT DISTINCT sender FROM recording WHERE present=1")}
    return [name for label, name in active().names.items() if label in sent]


_active = Participants()


def config_path(db):
    file = db.execute("PRAGMA database_list").fetchone()[2]
    return Path(file).parent / FILE if file else None


def refresh(db):
    global _active
    path = config_path(db)
    _active = configured(path) if path and path.is_file() else derived(db)
    return _active


def active():
    return _active


def save(db, owner=None):
    """Write the active participants to `participants.json` for editing. An existing file is never replaced."""
    path, now = config_path(db), derived(db)
    if not now.names:
        raise ValueError("Ingest recordings first, so that there are names to write")
    owner = owner or now.owner_label
    if owner not in now.names:
        raise ValueError(f"Unknown sender {owner!r}. Choose one of: {', '.join(now.names)}")
    body = {"owner": owner, "people": [{"label": label, "name": name, "aliases": []} for label, name in now.names.items()]}
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as output:
        json.dump(body, output, ensure_ascii=False, indent=2)
    refresh(db)
    return path


def describe(people=None):
    people = people or active()
    return {"owner": people.owner, "owner_label": people.owner_label, "source": people.source,
            "people": [{"label": label, "name": name, "owner": label == people.owner_label,
                        "aliases": sorted(a for a, n in people.aliases.items() if n == name and a not in
                                          {name.casefold(), label.casefold()})} for label, name in people.names.items()]}
