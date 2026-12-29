from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
import math
import re

from .db import mark
from .query import WORD, stop_words

REVISION = "reply-markers-v1"
REPLY = re.compile(r"\b(?:what you said|you (?:had )?(?:mentioned|said|asked)|your (?:last|previous) (?:marco polo|polo|video|message)|respond(?:ing)? to (?:you|your)|reply(?:ing)? to (?:you|your))\b", re.I)


def terms(lines):
    ignored = stop_words()
    return {word for word in WORD.findall(lines.casefold()) if len(word)>=4 and not word.isdigit() and word not in ignored}


def analyze_replies(db, announce):
    records = db.execute("""
        SELECT id,thread,sender,stamp_local,active_version FROM eligible_recording
        WHERE stamp_local IS NOT NULL AND active_version IS NOT NULL ORDER BY thread,stamp_local,id
    """).fetchall()
    history = defaultdict(list)
    edges, done = 0, 0
    for r in records:
        date = datetime.fromisoformat(r["stamp_local"])
        prior = [x for x in history[r["thread"]][-40:]
                 if x[0]<date and x[0]>=date-timedelta(days=14) and x[1]["sender"]!=r["sender"]]
        lines = db.execute("""
            SELECT id,text,start_ms FROM segment WHERE version=? AND trim(text)<>''
            ORDER BY ordinal LIMIT 140
        """, (r["active_version"],)).fetchall()
        vocabulary = terms(" ".join(x["text"] for x in lines))
        with db:
            db.execute("DELETE FROM reply_candidate WHERE later_id=? AND method=?", (r["id"],REVISION))
            anchors = [line for line in lines if REPLY.search(line["text"])
                       and not re.search(r"\bnot (?:a )?reply\b", line["text"], re.I)]
            used = set()
            for anchor in anchors[:5]:
                nearby = [line["text"] for line in lines if line["start_ms"] is not None and
                          anchor["start_ms"] is not None and abs(line["start_ms"]-anchor["start_ms"])<22_000]
                cue = terms(" ".join(nearby) or anchor["text"])
                scores = []
                for old_date, old, old_words in prior:
                    overlap = len(cue & old_words)
                    hours = (date-old_date).total_seconds()/3600
                    score = min(.82,.28 + min(overlap,12)*.034 + .2/(1+hours/24))
                    if overlap>=3 or (hours<3 and re.search(r"your (?:last|previous)",anchor["text"],re.I)):
                        scores.append((score,old_date,old))
                if not scores:
                    continue
                score, _, old = max(scores, key=lambda item:(item[0],item[1]))
                if old["id"] in used:
                    continue
                used.add(old["id"])
                db.execute("""
                    INSERT INTO reply_candidate(later_id,earlier_id,later_version,earlier_version,anchor,method,score)
                    VALUES (?,?,?,?,?,?,?)
                """, (r["id"],old["id"],r["active_version"],old["active_version"],anchor["id"],REVISION,round(score,2)))
                edges += 1
            mark(db, r["id"], "relations", REVISION, r["active_version"])
        history[r["thread"]].append((date,r,vocabulary))
        done += 1
        if done % 1000 == 0:
            announce(f"Scanned reply signals in {done:,}/{len(records):,} recordings")
    graded = grade_replies(db)
    return {"scanned":done,"inferred_links":edges,"support":graded}


def grade_replies(db, *, common_share=0.05):
    """Grade each candidate by the rarity of words shared between the reply cue and the earlier recording.

    Score: sum of log(N / document frequency) over shared words found in at most 5% of recordings.
    In a manual review of 30 random candidates, all 5 scoring 10 or more were correct or plausible, 5 of
    10 scoring 5 to 10 were, and 6 of 20 scoring below 5 were (3 of those 20 were wrong). The cue itself
    ("you said", "your last Polo") is dependable; which earlier recording it answers is what the grade rates."""
    vocab = {}
    frequency = Counter()
    for row in db.execute("SELECT r.id,r.active_version FROM recording r WHERE r.present=1 AND r.active_version IS NOT NULL"):
        words = terms(" ".join(x[0] for x in db.execute(
            "SELECT text FROM segment WHERE version=? ORDER BY ordinal LIMIT 140", (row["active_version"],))))
        vocab[row["id"]] = words
        frequency.update(words)
    total = max(1, len(vocab))
    graded = Counter()
    with db:
        for c in db.execute("SELECT c.*,s.start_ms,s.version FROM reply_candidate c JOIN segment s ON s.id=c.anchor").fetchall():
            nearby = db.execute("""
                SELECT text FROM segment WHERE version=? AND (? IS NULL OR start_ms IS NULL OR abs(start_ms-?)<22000)
                ORDER BY ordinal LIMIT 140
            """, (c["version"], c["start_ms"], c["start_ms"])).fetchall()
            cue = terms(" ".join(x[0] for x in nearby))
            shared = [w for w in cue & vocab.get(c["earlier_id"], set()) if frequency[w] <= common_share * total]
            score = sum(math.log(total / frequency[w]) for w in shared)
            support = "strong" if score >= 10 else "moderate" if score >= 5 else "weak"
            graded[support] += 1
            db.execute("UPDATE reply_candidate SET support=?,rare_terms=? WHERE later_id=? AND earlier_id=? AND method=?",
                       (support, json.dumps(sorted(shared, key=lambda w: frequency[w])[:10]),
                        c["later_id"], c["earlier_id"], c["method"]))
    return {"candidates": sum(graded.values()), **graded}


def list_replies(db, rid):
    rows = db.execute("""
        WITH pairs AS (
            SELECT later_id,earlier_id FROM reply_candidate WHERE later_id=? OR earlier_id=?
            UNION SELECT later_id,earlier_id FROM reply_review WHERE later_id=? OR earlier_id=?
        )
        SELECT m.later_id,m.earlier_id,p.anchor,p.score,p.support,p.rare_terms,s.text AS quote,
          rev.status,rev.reason, new.stamp_local AS later_date,old.stamp_local AS earlier_date
        FROM pairs m JOIN eligible_recording new ON new.id=m.later_id
        JOIN eligible_recording old ON old.id=m.earlier_id
        LEFT JOIN reply_candidate p ON p.later_id=m.later_id AND p.earlier_id=m.earlier_id
            AND p.later_version=new.active_version AND p.earlier_version=old.active_version AND p.method=?
        LEFT JOIN segment s ON s.id=p.anchor
        LEFT JOIN reply_review rev ON rev.id=(SELECT max(id) FROM reply_review WHERE later_id=m.later_id AND earlier_id=m.earlier_id)
        WHERE (p.anchor IS NOT NULL OR rev.status='confirmed') AND coalesce(rev.status,'inferred')<>'rejected'
        ORDER BY new.stamp_local,old.stamp_local
    """, (rid,rid,rid,rid,REVISION)).fetchall()
    output = []
    for row in rows:
        outgoing = row["later_id"]==rid
        output.append({"other_id":row["earlier_id"] if outgoing else row["later_id"],
                       "date":row["earlier_date"] if outgoing else row["later_date"],
                       "direction":"Replies to" if outgoing else "Reply from",
                       "status":row["status"] or "inferred","quote":row["quote"],
                       "anchor_segment_id":row["anchor"],"score":row["score"],"reason":row["reason"],
                       "support":row["support"],"shared_rare_words":json.loads(row["rare_terms"] or "[]")})
    return output


def review_reply(db, later, earlier, state, reason):
    pair = db.execute("""
        SELECT 1 FROM eligible_recording r JOIN eligible_recording p ON p.thread=r.thread
        WHERE r.id=? AND p.id=? AND r.stamp_local>p.stamp_local
    """, (later,earlier)).fetchone()
    if not pair or not reason.strip() or state not in {"confirmed","rejected","inferred"}:
        raise ValueError("Specify a later and earlier recording in the same conversation and a review reason")
    with db:
        return db.execute("INSERT INTO reply_review(later_id,earlier_id,status,reason) VALUES (?,?,?,?)",
                          (later,earlier,state,reason)).lastrowid
