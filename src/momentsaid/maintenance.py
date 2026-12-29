from pathlib import Path
import os
import sqlite3

from .db import setting


def set_exclusion(db, kind, value, restore):
    """Hide a recording, a sender label, a person (their recordings, claims about them, and passages naming
    them), or a topic (its mentions, claims, and the passages where it was tagged) from every read path."""
    from .topics import TAXONOMY
    if kind == "recording":
        valid = db.execute("SELECT 1 FROM recording WHERE id=?", (value,)).fetchone()
    elif kind == "speaker":
        valid = db.execute("SELECT 1 FROM recording WHERE sender=?", (value,)).fetchone()
    elif kind == "person":
        valid = value.strip() and " " not in value.strip()
    else:
        valid = value in TAXONOMY
    if not valid:
        raise ValueError("Use a recording ID, a full sender label, a single first name, or a topic id")
    with db:
        if restore:
            db.execute("DELETE FROM exclusion WHERE kind=? AND value=?", (kind,value))
        else:
            db.execute("INSERT OR IGNORE INTO exclusion(kind,value) VALUES(?,?)", (kind,value))
    return {"action":"restored" if restore else "excluded","kind":kind,"value":value}


def export_db(db, destination):
    destination = Path(destination).expanduser().resolve()
    root = setting(db, "source_root")
    if root and destination.is_relative_to(Path(root)):
        raise ValueError("Choose a destination outside the source archive")
    os.close(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    copy = sqlite3.connect(destination)
    try:
        db.backup(copy)
    finally:
        copy.close()
    return {"exported_database":str(destination)}


def purge_derived(db, stage):
    with db:
        if stage == "semantic":
            deleted = db.execute("DELETE FROM embedding").rowcount
            db.execute("DELETE FROM settings WHERE key IN ('semantic_revision','semantic_model_path')")
        elif stage == "relations":
            deleted = db.execute("DELETE FROM reply_candidate").rowcount
        else:
            raise ValueError("Unsupported derived stage")
        db.execute("DELETE FROM stage WHERE name=?", (stage,))
    return {"stage":stage,"rows_deleted":deleted}
