from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
import json
import unittest

from conversation_archive import extract
from conversation_archive.answers import employment_status
from conversation_archive.db import connect, coverage, migrate
from conversation_archive.evaluate import verify_citation
from conversation_archive.ingest import ingest
from conversation_archive.knowledge import correct, correct_topic, correct_transcript, overlapping, reconcile, union_ms
from conversation_archive.maintenance import set_exclusion
from conversation_archive.planner import make_plan
from conversation_archive.query import answer
from conversation_archive.server import apply_correction, recording_detail, requested_range
from conversation_archive.temporal import resolve
from conversation_archive.threads import analyze_replies, list_replies, review_reply
from conversation_archive.topics import run_rules


def fact(**values):
    base = {"k": "activity", "s": "I", "p": "is driving to", "o": "work", "ot": "place", "a": "driving_to_work",
            "d": "Alex is driving to work.", "m": "actual", "t": "now", "te": "", "loc": "", "st": "none",
            "imp": "low", "q": "I am driving to work", "l": 0, "x": True}
    base.update(values)
    return base


def response(facts, topics=()):
    return {"content": json.dumps({"facts": facts, "topics": list(topics)}), "finish": "stop",
            "prompt_tokens": 100, "completion_tokens": 50, "elapsed_ms": 5}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.source = self.path / "source"
        self.source.mkdir()
        self.database = self.path / "local" / "archive.sqlite"
        migrate(self.database)
        (self.database.parent / "participants.json").write_text(json.dumps({"owner": "Alex R", "people": [
            {"label": "Alex R", "aliases": ["lex"]}, {"label": "Jordan M"}, {"label": "Sam K"}, {"label": "Riley S"}]}))
        self.db = connect(self.database)
        self.addCleanup(self.db.close)

    def write_recording(self, stamp, speaker, texts, thread="Jordan_M_1_of_1", zone="PST"):
        base = self.source / thread / f"{stamp}_{zone}_{speaker}"
        base.parent.mkdir(exist_ok=True)
        doc = {"model": "test", "language": "en", "text": " ".join(texts), "segments": [
            {"id": i, "start": i * 10, "end": (i + 1) * 10, "text": line} for i, line in enumerate(texts)]}
        path = base.with_suffix(".json")
        path.write_text(json.dumps(doc))
        return path

    def load(self):
        result = ingest(self.db, self.source, lambda _: None)
        self.db.execute("UPDATE recording SET duration_ms=6000000")  # Fixture metadata without binary video.
        self.db.commit()
        return result

    def ids(self):
        return [row["id"] for row in self.db.execute("SELECT id FROM recording ORDER BY stamp_local")]

    def recording_row(self, rid):
        return self.db.execute("SELECT r.*,t.language FROM recording r JOIN transcript t ON t.id=r.active_version "
                               "WHERE r.id=?", (rid,)).fetchone()

    # ------------------------------------------------------------ sources and search

    def test_ingest_is_idempotent_and_citations_resolve(self):
        path = self.write_recording("2024-01-02_12-00-00", "Alex_R", [
            "Well, I am driving to work.", "Here's a passing joke about wooden spoons."])
        before = path.read_bytes()
        self.assertEqual(self.load()["indexed"], 1)
        self.assertEqual(self.load()["unchanged"], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM transcript").fetchone()[0], 1)
        hits = answer(self.db, make_plan("I am driving to work", exact=True))
        self.assertEqual(coverage(self.db)["fts"], 1)
        self.assertEqual(hits["evidence"][0]["quote"], "Well, I am driving to work.")
        self.assertTrue(verify_citation(self.db, hits["evidence"][0]))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(answer(self.db, make_plan("wooden spoons"))["evidence"]), 1)

    # ------------------------------------------------------------ deterministic layers

    def test_temporal_resolution_never_borrows_the_recording_date_for_the_past(self):
        r = "2024-07-10T08:00:00"
        self.assertEqual(resolve("past", "yesterday", r)["earliest"], "2024-07-09")
        self.assertEqual(resolve("past", "in 2019", r)["latest"], "2020-01-01")
        undated = resolve("past", "when I was 18", r)
        self.assertIsNone(undated["earliest"])
        self.assertEqual(undated["latest"], "2024-07-10")
        self.assertEqual(resolve("past", "last summer", r)["earliest"], "2023-06-01")
        self.assertIsNone(resolve("past", "in my 30s", r)["earliest"])
        self.assertEqual(resolve("now", "", r)["earliest"], "2024-07-10")
        self.assertEqual(resolve("future", "next week", r)["earliest"], "2024-07-15")

    def test_commute_rules_and_negative_controls(self):
        self.write_recording("2024-01-02_07-00-00", "Alex_R", [
            "I'm driving to work, thinking about the Roman Empire.", "The Roman Empire lasted a long time."])
        self.write_recording("2024-01-02_07-30-00", "Alex_R", ["Still me. I'm on my way to work."])
        self.write_recording("2024-01-05_07-00-00", "Alex_R", [
            "If I am driving to work, I like to listen to music.", "I used to drive to work every day.",
            "Tomorrow I'm driving to work early.", "I'm going to work out after breakfast.",
            "I'm going to work on the project tonight."])
        self.write_recording("2024-01-06_07-00-00", "Alex_R", ["On my way to work."])
        self.load()
        run_rules(self.db, lambda _: None)
        result = answer(self.db, make_plan("How many recordings show Alex commuting to work while discussing history?"))
        structured = result["structured"]
        first, second, negatives, standalone = self.ids()
        self.assertEqual(set(structured["confirmed_recording_ids"]), {first, second})
        self.assertNotIn(negatives, structured["confirmed_recording_ids"] + structured["possible_recording_ids"])
        self.assertEqual(structured["possible_recording_ids"], [standalone])
        self.assertEqual(structured["distinct_trips"], 1)  # Two recordings 30 minutes apart describe one trip.
        self.assertEqual(structured["topics"]["world_history"]["confirmed_recordings_with_topic"], 1)
        self.assertEqual(structured["confirmed_driving_explicit"], 1)
        mentions = self.db.execute("SELECT count(*) FROM topic_mention WHERE topic='world_history'").fetchone()[0]
        self.assertEqual(mentions, 2)

    def test_employment_status_keeps_prospects_out_of_jobs(self):
        row = {"modality": "actual", "relation": "recent", "predicate": "applied for", "description": "Applied for a job"}
        self.assertEqual(employment_status(row), "applied")
        self.assertEqual(employment_status({**row, "predicate": "interviewed with"}), "interview")
        self.assertEqual(employment_status({**row, "modality": "hypothetical", "predicate": "works at"}), "prospective")
        self.assertEqual(employment_status({**row, "predicate": "quit working at"}), "ended")
        self.assertEqual(employment_status({**row, "predicate": "works at", "relation": "ongoing"}), "employed")
        self.assertEqual(employment_status({**row, "predicate": "worked at", "relation": "past"}), "former")

    # ------------------------------------------------------------ model extraction

    def test_model_output_is_validated_against_the_transcript(self):
        self.write_recording("2024-01-02_12-00-00", "Alex_R", [
            "I am driving to work.", "My boss Rylee quit yesterday.", "I used to live in Springfield when I was 18."])
        self.load()
        row = self.recording_row(self.ids()[0])
        lines = extract.recording_lines(self.db, row["active_version"])
        facts = [
            fact(),
            fact(k="employment", s="Rylee", p="quit", o="her job", a="none", m="actual", t="recent", te="yesterday",
                 q="My boss Rylee quit yesterday", l=1, d="Rylee quit her job."),
            fact(k="location", s="me", p="lived in", o="Springfield", a="none", t="past", te="when I was 18",
                 q="I used to live in Springfield when I was 18", l=2, d="Alex lived in Springfield."),
            fact(k="event", q="I went skydiving over the Blue Valley last week", l=0),  # Not in the transcript.
            fact(k="event", s="none", q="I am driving to work", l=0, p="exists"),       # No person subject.
            fact(k="event", s="Alex", p="visited", o="Paris", te="in 2015", t="past",
                 q="I am driving to work", l=0, d="Visited Paris."),                    # Time words not in text.
        ]
        claims, topics, rejected = extract.convert(response(facts)["content"], row, lines, "chunk", "rev", "model")
        self.assertEqual(rejected, Counter({"quote_not_found": 1, "no_person_subject": 1}))
        by_object = {claim["object"]: claim for claim in claims}
        self.assertEqual(by_object["work"]["subject"], "Alex")
        self.assertEqual(by_object["her job"]["subject"], "Rylee")  # A third party is not the participant Riley.
        self.assertEqual(by_object["her job"]["time"]["earliest"], "2024-01-01")
        self.assertIsNone(by_object["Springfield"]["time"]["earliest"])     # An age gives no date.
        self.assertIsNone(by_object["Paris"]["time"]["earliest"])      # "in 2015" was never said.
        for claim in claims:
            self.assertIn(claim["quote"], " ".join(line["text"] for line in lines))

    def test_extraction_resumes_without_duplicates_and_corrections_persist(self):
        lines = [f"Sentence number {i} about my day at the bakery job." for i in range(200)]
        lines[0] = "I am driving to work."
        self.write_recording("2024-01-02_12-00-00", "Alex_R", lines)
        self.load()
        rid = self.ids()[0]
        calls = []

        def model(name, text, **_):
            calls.append(text)
            if len(calls) == 2:
                raise TimeoutError("simulated interruption")
            first = int(text.split("Transcript lines:\n[")[1].split("]")[0])
            return response([fact(q=lines[first].rstrip("."), l=first, k="event", d=f"Fact {first}", p="said",
                                  o=f"thing {first}")])

        with mock.patch.object(extract, "call_model", model):
            first = extract.run(self.db, lambda _: None, model="test-model", ids=[rid], workers=1)
            self.assertEqual(first["chunk_failures"], 1)
            stage = self.db.execute("SELECT status FROM stage WHERE name='extraction'").fetchone()["status"]
            self.assertEqual(stage, "failed")
            second = extract.run(self.db, lambda _: None, model="test-model", ids=[rid], workers=1)
        self.assertEqual(second["chunks"], 1)  # Only the failed chunk is retried.
        chunks = first["chunks"] + second["chunks"]
        claims = self.db.execute("SELECT count(*),count(DISTINCT claim_key) FROM claim WHERE method='llm'").fetchone()
        self.assertEqual((claims[0], claims[1]), (chunks, chunks))
        claim = self.db.execute("SELECT id FROM claim WHERE method='llm' ORDER BY rowid LIMIT 1").fetchone()["id"]
        correct(self.db, claim, "revise", "Reviewed the recording", {"earliest": "2023-01-01", "latest": "2023-02-01"})
        correct(self.db, claim, "revise", "Second pass", {"location": "Silver Lake"})
        active = self.db.execute("SELECT correction_payload,location FROM active_claim WHERE id=?", (claim,)).fetchone()
        self.assertEqual(json.loads(active["correction_payload"])["earliest"], "2023-01-01")  # Revisions accumulate.
        self.assertEqual(active["location"], "Silver Lake")
        correct(self.db, claim, "reject", "Not a real event")
        self.assertIsNone(self.db.execute("SELECT 1 FROM active_claim WHERE id=?", (claim,)).fetchone())
        # A new extraction revision of the same statement inherits the rejection through its claim key.
        key = self.db.execute("SELECT claim_key FROM claim WHERE id=?", (claim,)).fetchone()["claim_key"]
        calls[:] = ["already interrupted"] * 5
        with mock.patch.object(extract, "call_model", model):
            extract.run(self.db, lambda _: None, model="test-model-2", ids=[rid], workers=1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM claim WHERE claim_key=?", (key,)).fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM active_claim WHERE claim_key=?", (key,)).fetchone()[0], 0)
        self.assertTrue(self.db.execute("SELECT 1 FROM claim WHERE id=?", (claim,)).fetchone())  # Never deleted.

    def test_rederive_reuses_cached_responses_and_keeps_corrections(self):
        self.write_recording("2024-01-02_12-00-00", "Alex_R", ["I am driving to work.", "My sister moved to Riverton."])
        self.load()
        rid = self.ids()[0]
        reply = response([fact(), fact(k="event", s="my sister", p="moved to", o="Riverton", a="none", t="past",
                                       q="My sister moved to Riverton", l=1, d="Alex's sister moved to Riverton.")])
        with mock.patch.object(extract, "call_model", lambda *a, **k: reply):
            extract.run(self.db, lambda _: None, model="m", ids=[rid], workers=1)
        old = extract.revision_name("m")
        rejected = self.db.execute("SELECT id FROM claim WHERE object='Riverton'").fetchone()["id"]
        correct(self.db, rejected, "reject", "Reviewed")
        with mock.patch.object(extract, "call_model", side_effect=AssertionError("no model calls")):
            result = extract.rederive(self.db, lambda _: None, old, "m-rederived")
        self.assertEqual((result["chunks"], result["claims"], result["recordings"]), (1, 2, 1))
        active = {row["object"]: row["revision"] for row in self.db.execute("SELECT object,revision FROM active_claim")}
        self.assertEqual(active, {"work": "m-rederived"})  # The rejection followed the claim key.
        self.assertEqual(self.db.execute("SELECT subject FROM claim WHERE revision='m-rederived' AND object='Riverton'")
                         .fetchone()["subject"], "Alex's sister")

    def test_conflicts_are_kept_and_classified(self):
        self.write_recording("2023-01-02_12-00-00", "Alex_R", ["I don't think free will exists at all."])
        self.write_recording("2024-06-02_12-00-00", "Alex_R", ["I think we do have free will in a limited sense."])
        self.load()
        with self.db:
            extract.ensure_run(self.db, "m", "llm-test")
        for rid, obj in zip(self.ids(), ["free will does not exist", "free will exists"]):
            row = self.recording_row(rid)
            lines = extract.recording_lines(self.db, row["active_version"])
            content = response([fact(k="belief", p="believes", o=obj, a="none", st="endorses", t="now",
                                     q=lines[0]["text"].rstrip("."), d=f"Alex believes {obj}.")])["content"]
            claims, topics, rejected = extract.convert(content, row, lines, "c" + rid, "llm-test", "m")
            with self.db:
                extract.store_chunk(self.db, row, lines, "c" + rid, "llm-test", "m", "x", response([]), claims, topics,
                                    rejected)
        from conversation_archive import knowledge
        judged = {}

        def judge(db, candidates, **_):
            return {(a["claim_key"], b["claim_key"]): judged.get("verdict") for a, b, _ in candidates
                    if judged.get("verdict")}

        with mock.patch.object(knowledge, "judge_pairs", judge):
            self.assertEqual(reconcile(self.db)["candidate_unjudged"], 1)  # Model unavailable: no conflict asserted.
            judged["verdict"] = "same_position"
            self.assertNotIn("change_of_opinion", reconcile(self.db))
            judged["verdict"] = "change_of_opinion"
            self.assertEqual(reconcile(self.db)["change_of_opinion"], 1)
        conflicts = answer(self.db, make_plan("Which conclusions have conflicting evidence?"))["structured"]
        self.assertEqual(len(conflicts["items"]), 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM active_claim").fetchone()[0], 2)

    # ------------------------------------------------------------ corrections, exclusions and replies

    def test_topic_and_transcript_corrections_change_results(self):
        self.write_recording("2024-01-02_12-00-00", "Alex_R", ["Quantum mechanics is strange.", "The whetstone was dull."])
        self.write_recording("2024-02-02_12-00-00", "Alex_R", ["We talked about superposition again."])
        self.load()
        run_rules(self.db, lambda _: None)
        first, second = self.ids()
        plan = make_plan("When did Alex discuss quantum mechanics most frequently?")
        self.assertIn("appears in 2 recordings", answer(self.db, plan)["answer"])
        correct_topic(self.db, second, "quantum_physics", "remove", "Superposition here meant something else")
        self.assertIn("appears in 1 recordings", answer(self.db, plan)["answer"])
        segment = self.db.execute("SELECT s.id FROM segment s JOIN recording r ON r.active_version=s.version "
                                  "WHERE r.id=? AND s.ordinal=1", (first,)).fetchone()["id"]
        self.assertEqual(answer(self.db, make_plan("grindstone", exact=True))["evidence"], [])
        correct_transcript(self.db, segment, "The grindstone was dull.", "Transcription error")
        hit = answer(self.db, make_plan("grindstone", exact=True))["evidence"]
        self.assertEqual(hit[0]["corrected_text"], "The grindstone was dull.")
        self.assertEqual(hit[0]["quote"], "The whetstone was dull.")  # The original stays visible.

    def test_exclusions_cover_every_read_path(self):
        self.write_recording("2024-01-02_12-00-00", "Jordan_M", ["The windmill prototype uses a gear and magnets."])
        self.write_recording("2024-01-02_13-00-00", "Alex_R", ["Your last Polo about the windmill prototype was great.",
                                                                  "Sam said the windmill is loud."])
        self.write_recording("2024-01-03_13-00-00", "Alex_R", ["Christianity and the Bible came up at dinner."])
        self.load()
        run_rules(self.db, lambda _: None)
        old, new, faith = self.ids()
        self.assertEqual(analyze_replies(self.db, lambda _: None)["inferred_links"], 1)
        self.assertEqual(list_replies(self.db, new)[0]["status"], "inferred")
        review_reply(self.db, new, old, "confirmed", "Explicit synthetic reply")
        self.assertEqual(list_replies(self.db, new)[0]["status"], "confirmed")
        set_exclusion(self.db, "recording", old, False)
        self.assertEqual(list_replies(self.db, new), [])
        self.assertIsNone(recording_detail(self.db, old))
        self.assertEqual(answer(self.db, make_plan("windmill"))["coverage"]["scope"]["recordings"], 2)
        set_exclusion(self.db, "person", "Sam", False)
        self.assertEqual(answer(self.db, make_plan("windmill"))["evidence"], [])  # The passage names Sam.
        set_exclusion(self.db, "topic", "religion_christianity", False)
        self.assertEqual(answer(self.db, make_plan("dinner bible"))["evidence"], [])
        self.assertEqual(self.db.execute(
            "SELECT count(*) FROM active_topic_mention WHERE topic='religion_christianity'").fetchone()[0], 0)
        set_exclusion(self.db, "topic", "religion_christianity", True)
        self.assertEqual(len(answer(self.db, make_plan("dinner bible"))["evidence"]), 1)

    def store_facts(self, rid, facts, revision="llm-test"):
        row = self.recording_row(rid)
        lines = extract.recording_lines(self.db, row["active_version"])
        with self.db:
            extract.ensure_run(self.db, "m", revision)
        claims, topics, rejected = extract.convert(response(facts)["content"], row, lines, "c" + rid, revision, "m")
        with self.db:
            extract.store_chunk(self.db, row, lines, "c" + rid, revision, "m", "x", response([]), claims, topics, rejected)
        return claims

    def test_question_types_separate_speakers_subjects_and_missing_evidence(self):
        self.write_recording("2021-05-02_12-00-00", "Jordan_M", ["My friend Nadia is a nurse in Fairview.",
                                                              "Back in 2019 I worked at the Channel 2 news station."])
        self.write_recording("2024-01-02_12-00-00", "Alex_R", ["Nadia quit the hospital, you told me.",
                                                                 "I applied to Greenfield yesterday.", "I don't live in Springfield anymore."])
        self.load()
        jordan, alex = self.ids()
        self.store_facts(jordan, [
            fact(k="identity", s="Nadia", p="is a", o="nurse", ot="thing", a="none", t="ongoing",
                 q="My friend Nadia is a nurse in Fairview", l=0, d="Nadia is a nurse."),
            fact(k="employment", s="I", p="worked at", o="Channel 2 news station", ot="organization", a="none",
                 t="past", te="Back in 2019", q="Back in 2019 I worked at the Channel 2 news station", l=1,
                 d="Jordan worked at the Channel 2 news station in 2019.", imp="high")])
        self.store_facts(alex, [
            fact(k="employment", s="Nadia", p="quit", o="the hospital", ot="organization", a="none", t="recent",
                 q="Nadia quit the hospital, you told me", l=0, d="Nadia quit the hospital.", m="reported"),
            fact(k="employment", p="applied to", o="Greenfield", ot="organization", a="none", t="recent", te="yesterday",
                 q="I applied to Greenfield yesterday", l=1, d="Alex applied to Greenfield."),
            fact(k="location", p="lives in", o="Springfield", ot="place", a="none", m="negated", t="ongoing",
                 q="I don't live in Springfield anymore", l=2, d="Alex no longer lives in Springfield.")])
        said = answer(self.db, make_plan("What did Jordan say about Nadia?"))
        self.assertEqual(said["plan"]["intent"], "said_about_person")
        self.assertEqual({e["speaker"] for e in said["structured"]["evidence"]}, {"Jordan M"})  # Speaker, not subject.
        who = answer(self.db, make_plan("Who said that Nadia is a nurse?"))["structured"]
        self.assertEqual(who["speakers"], {"Jordan M": 1})
        self.assertEqual(answer(self.db, make_plan("Did Alex ever work at Greenfield?"))["status"], "unknown")  # Plan only.
        self.assertEqual(answer(self.db, make_plan("Did Alex ever live in Springfield?"))["status"], "contradicted")
        missing = answer(self.db, make_plan("Did Alex ever live in Iceland?"))
        self.assertEqual(missing["status"], "unknown")
        self.assertIn("missing evidence, not evidence against", missing["answer"])
        before = answer(self.db, make_plan("What events from before 2022 did Jordan describe?"))
        self.assertEqual(before["plan"]["end"], "2022-01-01")
        self.assertIn("Channel 2", before["answer"])
        # Superseded revisions must not crowd active claims out of the claim index.
        with self.db:
            self.db.execute("UPDATE extraction_run SET active=0 WHERE revision='llm-test'")
            extract.ensure_run(self.db, "m", "llm-test-2")
        for _ in range(3):
            self.store_facts(jordan, [fact(k="identity", s="Nadia", p="is a", o="nurse", ot="thing", a="none",
                                         q="My friend Nadia is a nurse in Fairview", l=0, d="Nadia is a nurse.")],
                             revision="llm-test-2")
        self.assertEqual(answer(self.db, make_plan("Who said that Nadia is a nurse?"))["structured"]["speakers"],
                         {"Jordan M": 1})

    def test_planner_reads_time_axes(self):
        plan = make_plan("What did Jordan say in 2025 about something that happened in 2022?")
        self.assertEqual((plan.intent, plan.start, plan.event_start), ("statements_about_period", "2025-01-01", "2022-01-01"))
        plan = make_plan("What did the archive establish about Jordan's employment by the end of 2023?")
        self.assertEqual((plan.time_axis, plan.known_by, plan.subject), ("knowledge", "2024-01-01", "Jordan"))
        plan = make_plan("Where did Jordan work in February 2024?")
        self.assertEqual((plan.intent, plan.time_axis, plan.start, plan.end),
                         ("employment_lookup", "event", "2024-02-01", "2024-03-01"))
        self.assertEqual(make_plan("How many recordings show Alex commuting to work?").topics, [])
        plan = make_plan("What did Sam say about his job?")
        self.assertEqual((plan.intent, plan.topic, plan.speaker), ("topic_statements", "work_career", "Sam"))

    def test_server_guards(self):
        self.assertEqual(requested_range("bytes=2-5", 12), (2, 5, True))
        self.assertEqual(requested_range("bytes=-4", 12), (8, 11, True))
        with self.assertRaises(ValueError):
            requested_range("bytes=20-", 12)
        with self.assertRaises(ValueError):
            apply_correction(self.db, {"type": "claim", "claim_id": "missing", "action": "reject", "reason": "x"})
        with self.assertRaises(ValueError):
            apply_correction(self.db, {"type": "unknown"})
        self.assertFalse(overlapping({"start_ms": 0, "end_ms": 10}, {"start_ms": 10, "end_ms": 30}))
        self.assertEqual(union_ms([(0, 10), (4, 15), (20, 30)]), 25)


if __name__ == "__main__":
    unittest.main()
