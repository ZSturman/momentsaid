"""Coverage report: counts only, no transcript text, so it can live in docs/ (`conversation-archive coverage-report`)."""
from collections import Counter
from datetime import datetime
import json


def coverage_report(db):
    q = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    model_rev = db.execute("""SELECT revision FROM extraction_run WHERE method='llm'
        AND json_extract(config,'$.rederived_from') IS NULL ORDER BY created_at LIMIT 1""").fetchone()
    model_rev = model_rev[0] if model_rev else None
    claims_rev = db.execute("SELECT value FROM settings WHERE key='extraction_revision'").fetchone()
    claims_rev = claims_rev[0] if claims_rev else None
    threads = db.execute("""
        SELECT r.thread,count(*) AS recordings,
          sum(EXISTS(SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='extraction' AND s.revision=?
              AND s.input_key=r.active_version AND s.status='complete')) AS extracted
        FROM recording r WHERE r.present=1 GROUP BY r.thread ORDER BY r.thread""", (model_rev,)).fetchall()
    chunks = db.execute("""SELECT r.thread,count(*) AS chunks,sum(c.status='complete') AS complete,
          sum(c.status='failed') AS failed,coalesce(sum(c.kept),0) AS claims,coalesce(sum(c.completion_tokens),0) AS tokens,
          min(c.updated) AS first,max(c.updated) AS last
        FROM extraction_chunk c JOIN recording r ON r.id=c.recording_id WHERE c.revision=? GROUP BY r.thread
        ORDER BY r.thread""", (model_rev,)).fetchall()
    rejected = Counter()
    for (row,) in db.execute("SELECT rejected FROM extraction_chunk WHERE revision=? AND rejected IS NOT NULL", (model_rev,)):
        rejected.update(json.loads(row))
    failures = db.execute("""SELECT c.id,c.recording_id,c.first_ordinal,c.last_ordinal,c.error FROM extraction_chunk c
        WHERE c.revision=? AND c.status='failed'""", (model_rev,)).fetchall()
    kinds = db.execute("SELECT kind,count(*) FROM active_claim GROUP BY kind ORDER BY 2 DESC").fetchall()
    relations = db.execute("""SELECT classification,count(*) FROM claim_relation
        WHERE revision=(SELECT max(revision) FROM claim_relation WHERE revision LIKE 'reconcile-%')
        GROUP BY classification ORDER BY 2 DESC""").fetchall()
    judgments = db.execute("SELECT verdict,count(*) FROM claim_pair_judgment GROUP BY verdict ORDER BY 2 DESC").fetchall()
    entities = db.execute("""SELECT e.type,count(DISTINCT e.id) FROM entity e JOIN claim_entity c ON c.entity_id=e.id
        GROUP BY e.type""").fetchall()
    total_chunks = sum(c["chunks"] for c in chunks)
    span_hours = None
    if chunks:
        first = min(c["first"] for c in chunks); last = max(c["last"] for c in chunks)
        span_hours = (datetime.fromisoformat(last) - datetime.fromisoformat(first)).total_seconds() / 3600
    lines = [
        "# Coverage report", "",
        f"Generated {datetime.now().isoformat(timespec='minutes')} by `uv run conversation-archive coverage-report --output docs/private/COVERAGE.md`. "
        "Counts only; no transcript content.", "",
        f"- Model revision (cached responses): `{model_rev}`",
        f"- Active claim revision: `{claims_rev}`", "",
        "## Recordings by conversation", "", "| Conversation | Recordings | Model-extracted |", "|---|---|---|",
        *[f"| {t['thread']} | {t['recordings']:,} | {t['extracted']:,} |" for t in threads],
        f"| **Total** | **{sum(t['recordings'] for t in threads):,}** | **{sum(t['extracted'] for t in threads):,}** |", "",
        "## Extraction chunks", "", "| Conversation | Chunks | Complete | Failed | Claims kept | Output tokens |",
        "|---|---|---|---|---|---|",
        *[f"| {c['thread']} | {c['chunks']:,} | {c['complete']:,} | {c['failed'] or 0} | {c['claims']:,} | {c['tokens']:,} |" for c in chunks],
        f"| **Total** | **{total_chunks:,}** | **{sum(c['complete'] for c in chunks):,}** | **{sum(c['failed'] or 0 for c in chunks)}** "
        f"| **{sum(c['claims'] for c in chunks):,}** | **{sum(c['tokens'] for c in chunks):,}** |", "",
        f"Model facts rejected by validation: " + ", ".join(f"{k.replace('_', ' ')} {v:,}" for k, v in rejected.most_common()) + ".",
        f"Chunk timestamps span {span_hours:.1f} hours (includes pauses between runs)." if span_hours else "", "",
        "Unresolved chunk failures: " + ("none." if not failures else ""),
        *[f"- `{f['id']}` recording `{f['recording_id']}` lines {f['first_ordinal']}-{f['last_ordinal']}: {f['error']}" for f in failures], "",
        "## Active claims", "", f"Total: {q('SELECT count(*) FROM active_claim'):,}", "",
        "| Kind | Claims |", "|---|---|", *[f"| {k} | {n:,} |" for k, n in kinds], "",
        f"Topic mentions (active): {q('SELECT count(*) FROM active_topic_mention'):,}. "
        f"Claims with playback offsets: {q('SELECT count(*) FROM active_claim WHERE start_ms IS NOT NULL'):,}.", "",
        "## Reconciliation", "", "| Relation classification | Pairs |", "|---|---|", *[f"| {k} | {n:,} |" for k, n in relations], "",
        "Model judgments of candidate pairs: " + ", ".join(f"{k.replace('_', ' ')} {n:,}" for k, n in judgments) + ".", "",
        "Named entities: " + ", ".join(f"{k} {n:,}" for k, n in entities) + ".", "",
    ]
    return "\n".join(line for line in lines if line is not None)
