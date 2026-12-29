from contextlib import closing
from importlib.resources import files
from pathlib import Path
import os
import sqlite3

from . import participants

SUPPORT = Path.home() / "Library/Application Support"
FORMER_NAME = "Marco Polo Life Archive"  # The app's name until December 2026.


def data_folder(support=SUPPORT):
    """Where archives live. An archive made under the app's former name is used where it is, never moved or copied."""
    if chosen := os.environ.get("CONVERSATION_ARCHIVE_DATA"):
        return Path(chosen).expanduser().resolve()
    current, former = support / "Conversation Archive", support / FORMER_NAME
    if not (current / "archive.sqlite").exists() and (former / "archive.sqlite").exists():
        return former
    return current


DATA = data_folder()


def connect(path, *, create=False):
    path = Path(path).expanduser().resolve()
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=180)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    try:
        participants.refresh(db)
    except Exception:
        db.close()
        raise
    return db


def migrate(path):
    with closing(connect(path, create=True)) as db:
        current = db.execute("PRAGMA user_version").fetchone()[0]
        for file in sorted(files("conversation_archive").joinpath("migrations").iterdir(), key=lambda x: x.name):
            if not file.name.endswith(".sql"):
                continue
            version = int(file.name.split("_", 1)[0])
            if version > current:
                db.executescript(f"BEGIN IMMEDIATE;\n{file.read_text()}\nPRAGMA user_version={version};\nCOMMIT;")


def setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def stamp_part(stamp, length=10):
    """The year (4), month (7) or date (10) of a recording clock, or "undated" when the file name gave none."""
    return stamp[:length] if stamp else "undated"


def mark(db, rid, stage, revision, input_key, status="complete", detail=None):
    db.execute("""
        INSERT INTO stage(recording_id,name,revision,input_key,status,detail) VALUES (?,?,?,?,?,?)
        ON CONFLICT(recording_id,name,revision) DO UPDATE SET
        input_key=excluded.input_key,status=excluded.status,detail=excluded.detail,updated=CURRENT_TIMESTAMP
    """, (rid, stage, revision, input_key, status, detail))


def coverage(db):
    total = db.execute("SELECT count(*) FROM recording WHERE present=1").fetchone()[0]
    stages = {}
    for name in ("fts", "media", "semantic", "rules", "extraction", "relations"):
        stages[name] = db.execute("""
            SELECT count(*) FROM recording r WHERE r.present=1 AND EXISTS (
                SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name=?
                AND s.status='complete' AND s.input_key=r.active_version
                AND (? NOT IN ('semantic','extraction','rules') OR s.revision=(SELECT value FROM settings WHERE key=s.name || '_revision'))
            )
        """, (name, name)).fetchone()[0]
    return {"recordings": total, **stages}


def status(db):
    archive = coverage(db)
    archive["threads"] = [dict(row) for row in db.execute("""
        SELECT thread, count(*) AS recordings,
               sum(active_version IS NOT NULL) AS indexed,
               min(stamp_local) AS first, max(stamp_local) AS last
        FROM recording WHERE present=1 GROUP BY thread ORDER BY recordings DESC
    """)]
    archive["passages"] = db.execute("""
        SELECT count(*) FROM passage p JOIN recording r ON r.active_version=p.version AND r.present=1
    """).fetchone()[0]
    archive["stage_failures"] = [dict(row) for row in db.execute("""
        SELECT name,revision,count(*) AS recordings FROM stage JOIN recording ON recording_id=id
        WHERE present=1 AND status='failed' GROUP BY name,revision
    """)]
    return archive


def recording_stages(db, rid=None):
    rows = db.execute("""
        SELECT r.id,r.sender,r.thread,r.stamp_local,r.active_version,
               s.name,s.revision,s.status,s.detail,s.updated
        FROM recording r LEFT JOIN stage s ON s.recording_id=r.id
          AND (s.input_key=r.active_version OR (r.active_version IS NULL AND s.status IN ('failed','waiting')))
        WHERE r.present=1 AND (? IS NULL OR r.id=?)
        ORDER BY r.stamp_local,r.id,s.name,s.revision
    """, (rid,rid)).fetchall()
    records = {}
    for row in rows:
        record = records.setdefault(row["id"], {key:row[key] for key in
                                    ("id","sender","thread","stamp_local","active_version")})
        stages = record.setdefault("stages",{})
        if row["name"]:
            stages.setdefault(row["name"], []).append({key:row[key] for key in
                                                         ("status","revision","detail","updated")})
    return list(records.values())
