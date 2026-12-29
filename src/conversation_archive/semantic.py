from functools import lru_cache
from pathlib import Path
import os

from .db import mark, setting

REPOSITORY = "minishlab/potion-base-8M"
COMMIT = "9597c00aa8d66f4631c5beed63e19418be8c3d9c"
REVISION = f"{REPOSITORY}@{COMMIT}"


def installed_model(db):
    """The stored model folder. The path is absolute, so after the data folder was renamed or moved it is looked up again
    next to the database."""
    stored = setting(db, "semantic_model_path")
    if not stored or Path(stored).is_dir():
        return stored
    beside = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent / "models" / Path(stored).name
    return str(beside) if beside.is_dir() else stored


def model_directory(db, data_directory):
    current = installed_model(db)
    if current and setting(db, "semantic_revision") == REVISION:
        return Path(current)
    return data_directory / "models" / f"potion-base-8m-{COMMIT[:12]}"


def fetch_model(directory):
    from huggingface_hub import snapshot_download

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    snapshot_download(REPOSITORY, revision=COMMIT, local_dir=directory,
                      allow_patterns=["config.json", "model.safetensors", "tokenizer.json"])


@lru_cache(maxsize=2)
def load_model(directory):
    try:
        from model2vec import StaticModel
    except ImportError as error:
        raise ValueError("model2vec is missing. Install Conversation Archive again") from error
    return StaticModel.from_pretrained(Path(directory))


def build_index(db, directory, announce, *, batch_size=192):
    import numpy as np

    if not (directory / "model.safetensors").exists():
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        try:
            fetch_model(directory)
        except Exception as error:
            raise ValueError(f"The search model could not be downloaded ({type(error).__name__}). It is needed once (about "
                             "30 MB); word search works without it. Check the internet connection, then try again.") from error
    model = load_model(str(directory))
    count = 0
    while True:
        rows = db.execute("""
            SELECT p.id,p.text FROM passage p JOIN recording r ON p.version=r.active_version
            WHERE r.present=1 AND NOT EXISTS (
                SELECT 1 FROM embedding e WHERE e.passage_id=p.id AND e.revision=?
            ) ORDER BY p.id LIMIT ?
        """, (REVISION, batch_size)).fetchall()
        if not rows:
            break
        vectors = model.encode([r["text"] for r in rows], use_multiprocessing=False, max_length=512)
        with db:
            db.executemany("INSERT OR IGNORE INTO embedding VALUES(?,?,?)",
                           ((row["id"], REVISION, np.asarray(vector,dtype="<f4").tobytes())
                            for row, vector in zip(rows, vectors, strict=True)))
        count += len(rows)
        if count % (batch_size * 10) == 0:
            announce(f"Embedded {count:,} transcript passages")
    with db:
        complete = db.execute("""
            SELECT r.id,r.active_version FROM recording r WHERE r.present=1
              AND EXISTS (SELECT 1 FROM passage p WHERE p.version=r.active_version)
              AND NOT EXISTS (SELECT 1 FROM passage p WHERE p.version=r.active_version
                  AND NOT EXISTS (SELECT 1 FROM embedding e WHERE e.passage_id=p.id AND e.revision=?))
        """, (REVISION,)).fetchall()
        for row in complete:
            mark(db, row["id"], "semantic", REVISION, row["active_version"])
        db.execute("""
            INSERT INTO settings VALUES('semantic_revision',?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """, (REVISION,))
        db.execute("""
            INSERT INTO settings VALUES('semantic_model_path',?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """, (str(directory),))
    return {"passages_added": count, "recordings_complete": len(complete), "model": REVISION}


def semantic_rank(db, text, where, params, limit):
    revision = setting(db, "semantic_revision")
    directory = installed_model(db)
    if revision != REVISION or not directory or not Path(directory).is_dir():
        return []
    try:
        import numpy as np
    except ImportError:
        return []
    model = load_model(directory)
    vector = model.encode([text], use_multiprocessing=False)[0]
    rows = db.execute(f"""
        SELECT e.passage_id,e.vector FROM embedding e JOIN passage p ON p.id=e.passage_id
        JOIN recording r ON r.active_version=p.version WHERE e.revision=? AND {where}
    """, (revision, *params)).fetchall()
    if not rows:
        return []
    matrix = np.frombuffer(b"".join(r["vector"] for r in rows), dtype="<f4").reshape(len(rows), -1)
    scores = matrix @ vector
    take = min(limit, len(rows))
    top = np.argpartition(scores, -take)[-take:]
    return [(rows[i]["passage_id"], round(float(scores[i]), 4))
            for i in sorted(top, key=lambda i: (-scores[i], rows[i]["passage_id"]))]
