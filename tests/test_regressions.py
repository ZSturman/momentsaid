"""Synthetic tests for undated recordings, repeated theme items, the Marco Polo export layout and speaking style."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json
import shutil
import socket
import sqlite3
import subprocess
import time
import unittest

from conversation_archive import extract, participants, pipeline, server, speaking, themes
from conversation_archive.answers import HANDLERS
from conversation_archive.catalog import group_detail, groups, overview
from conversation_archive.db import connect, migrate
from conversation_archive.evaluate import example_questions
from conversation_archive.explore import chronicle, explore
from conversation_archive.ingest import ingest
from conversation_archive.knowledge import analytics, reconcile
from conversation_archive.lexicon import run_lexicon
from conversation_archive.people import person_profile
from conversation_archive.query import answer, make_plan
from conversation_archive.threads import analyze_replies
from conversation_archive.topics import run_rules

from test_archive import fact, response as fact_response
from test_expansion import item, response as item_response

quiet = lambda _: None


class Fixture(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name).resolve()
        self.source = self.path / "source"
        self.source.mkdir()
        self.database = self.path / "local" / "archive.sqlite"
        migrate(self.database)
        self.db = connect(self.database)
        self.addCleanup(self.db.close)

    def write(self, key, texts, language="en"):
        base = self.source / key
        base.parent.mkdir(parents=True, exist_ok=True)
        base.with_suffix(".json").write_text(json.dumps({
            "model": "test", "language": language, "text": " ".join(texts),
            "segments": [{"id": i, "start": i * 5, "end": i * 5 + 5, "text": t} for i, t in enumerate(texts)]}))
        return base

    def video(self, base, *sections, rate=16000):
        """A small real MP4: (seconds, volume) sections of a tone."""
        parts = "+".join(f"{volume}*sin(440*2*PI*t)*between(t,{sum(s for s, _ in sections[:i])},{sum(s for s, _ in sections[:i + 1])})"
                         for i, (_, volume) in enumerate(sections))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc='{parts}':s={rate}:d={sum(s for s, _ in sections)}",
                        "-c:a", "aac", str(base.with_suffix(".mp4"))], check=True)


class UndatedTests(Fixture):
    """File names without a readable date must not break any page or question."""

    def load(self, *keys):
        for key in keys:
            self.write(key, ["I am driving to work, thinking about quantum mechanics and my dog.",
                             "I started a new job at the library last Monday.", "I live in Boston now.",
                             "I think free will is real.", "I don't think free will is real.", "I love astronomy."])
        ingest(self.db, self.source, quiet)
        self.db.execute("UPDATE recording SET duration_ms=600000")
        self.db.commit()
        run_rules(self.db, quiet)
        run_lexicon(self.db, quiet)
        facts = [fact(s="Alex"),
                 fact(s="Alex", k="employment", p="started a job at", o="library", ot="organization", a="none", t="recent", te="last Monday",
                      d="Alex started a job at the library.", q="I started a new job at the library last Monday", l=1, imp="high"),
                 fact(s="Alex", k="employment", p="works at", o="library", ot="organization", a="none", m="negated",
                      d="Alex does not work at the library.", q="a new job at the library", l=1),
                 fact(s="Alex", k="location", p="lives in", o="Boston", a="none", t="ongoing", loc="Boston",
                      d="Alex lives in Boston.", q="I live in Boston now", l=2, imp="high"),
                 fact(s="Alex", k="belief", p="believes", o="free will", ot="topic", a="none", st="endorses",
                      d="Free will is real.", q="I think free will is real", l=3),
                 fact(s="Alex", k="belief", p="does not believe", o="free will", ot="topic", a="none", st="rejects",
                      d="Free will is not real.", q="I don't think free will is real", l=4),
                 fact(s="Alex", k="disagreement", p="disagrees about", o="free will", ot="topic", a="none",
                      d="Alex disagrees about free will.", q="I don't think free will is real", l=4),
                 fact(s="Alex", k="interest", p="loves", o="astronomy", ot="topic", a="none", d="Alex loves astronomy.",
                      q="I love astronomy", l=5)]
        with mock.patch.object(extract, "call_model", lambda *a, **k: fact_response(facts)):
            extract.run(self.db, quiet, model="m", workers=1)
        self.assertGreater(self.db.execute("SELECT count(*) FROM active_claim").fetchone()[0], 0)

    def questions(self):
        plans = [make_plan(q) for q in ("Where did Alex work in 2024?", "What jobs did Alex hold?", "Where was Alex?",
                                        "How many recordings show Alex commuting to work?", "What did Alex say about astronomy?",
                                        "When did Alex discuss quantum mechanics most frequently?", "Who said something about the library?",
                                        "How did Alex's opinions about free will evolve?", "Did Alex ever work at the library?",
                                        "Which conclusions have conflicting evidence?", "What happened in 2024?", "free will")]
        for intent in HANDLERS:  # Every structured answer, whatever wording leads to it.
            plan = make_plan("What did Alex say about free will?")
            plan.intent, plan.activity = intent, "driving_to_work"
            plan.topic, plan.topics = "free_will", ["free_will"]
            plan.subject = plan.about = "Alex"
            plans.append(plan)
        return plans

    def check_everything(self):
        with mock.patch("conversation_archive.knowledge.judge_pairs", side_effect=lambda db, pairs: {
                (pair[0]["claim_key"], pair[1]["claim_key"]): "change_of_opinion" for pair in pairs}):
            relations = reconcile(self.db)
        self.assertTrue(relations)
        analyze_replies(self.db, quiet)
        plan = make_plan("")
        result = analytics(self.db, plan)
        json.dumps(result)
        for candidate in self.questions():
            with self.subTest(intent=candidate.intent, question=candidate.question):
                json.dumps(answer(self.db, candidate))
        json.dumps(chronicle(self.db, {"overlay": "animal:dog"}))
        for unit in ("items", "facts", "mentions", "recordings"):
            for group in ("year", "month", ""):
                explore(self.db, {"unit": unit, "group": group})
        person_profile(self.db, "Alex")
        return result

    def test_every_page_and_question_with_only_undated_recordings(self):
        self.load("diary/IMG_0412", "diary/voice memo 7")
        result = self.check_everything()
        self.assertEqual(result["recordings_by_year"], {"undated": 2})
        self.assertEqual(result["conversation_frequency"][0]["month"], "undated")

    def test_every_page_and_question_with_dated_and_undated_recordings(self):
        self.load("diary/IMG_0412", "Jordan_M_1_of_1/2024-01-02_12-00-00_PST_Alex_R", "Jordan_M_1_of_1/2024-03-02_12-00-00_PST_Alex_R")
        result = self.check_everything()
        self.assertEqual(result["recordings_by_year"], {"2024": 2, "undated": 1})
        self.assertEqual(result["topic_by_year"][0]["by_year"]["2024"]["share"], 1.0)  # Undated do not dilute 2024.


class RepeatedItemTests(Fixture):
    def test_a_chunk_read_twice_groups_once_and_keeps_both_rows(self):
        base = "Jordan_M_1_of_1/{}_12-00-00_PST_Alex_R"
        for stamp in ("2024-01-02", "2024-03-02"):
            self.write(base.format(stamp), ["a heist movie where the crew keeps reliving the same night"])
        ingest(self.db, self.source, quiet)
        reply = lambda title: mock.patch.object(themes, "call_with_retry", side_effect=lambda *a, **k: item_response([item(n=title)]))
        with reply("Time-loop heist screenplay"):
            themes.run(self.db, quiet, workers=1)
        self.db.execute("DELETE FROM stage WHERE name='themes'")
        self.db.commit()
        with reply("Time-loop heist screenplay, second reading"), mock.patch.object(themes, "prompt_sha", return_value="revised prompt"):
            themes.run(self.db, quiet, workers=1)
        self.assertEqual(self.db.execute("SELECT count(*),count(DISTINCT item_key) FROM theme_item").fetchone()[:], (4, 2))
        result = themes.group_items(self.db)  # Raised IntegrityError before migration 011.
        self.assertEqual((result["items"], result["groups"]), (2, 1))
        listing = groups(self.db, {"type": "story_idea"})["groups"][0]
        self.assertEqual((listing["items"], listing["recordings"]), (2, 2))
        self.assertEqual({i["title"] for i in group_detail(self.db, listing["key"])["items"]},
                         {"Time-loop heist screenplay, second reading"})
        self.assertEqual(next(c for c in overview(self.db)["collections"] if c["type"] == "story_idea")["items"], 2)
        self.assertEqual(themes.group_items(self.db), result)

    def test_migration_keeps_existing_rows(self):
        old = self.path / "old.sqlite"
        from importlib.resources import files
        with closing(sqlite3.connect(old)) as db:
            for script in sorted(files("conversation_archive").joinpath("migrations").iterdir(), key=lambda f: f.name):
                if script.name.endswith(".sql") and script.name < "011":
                    db.executescript(script.read_text())
            db.execute("PRAGMA user_version=10")
            db.execute("INSERT INTO recording(id,thread,sender) VALUES('r','t','s')")
            db.commit()
        migrate(old)
        with closing(connect(old)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM recording").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT count(*) FROM active_speaking_style").fetchone()[0], 0)


class ExportLayoutTests(Fixture):
    def test_export_as_downloaded_is_read_without_changes(self):
        """The August 2026 export: numbered folders per chat, files directly inside, photos among the videos."""
        folder = self.source / "Priya_K_2_of_3"
        folder.mkdir()
        for name in ("2026-08-05_14-12-23_PDT_Priya_K", "2026-01-05_14-12-23_PST_Mary_Ann_O"):
            (folder / f"{name}.mp4").write_bytes(name.encode())
            (folder / f"{name}.txt").write_text("Hello from the export.")
        (folder / "2026-08-05_15-00-00_PDT_Priya_K.jpg").write_bytes(b"photo")
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}
        result = ingest(self.db, self.source, quiet)
        self.assertEqual((result["indexed"], result["unsupported_files"]), (2, {".jpg": 1}))
        rows = self.db.execute("SELECT thread,sender,stamp_local,zone,stamp_utc FROM recording ORDER BY stamp_local").fetchall()
        self.assertEqual(tuple(rows[0]), ("Priya K", "Mary Ann O", "2026-01-05T14:12:23", "PST", "2026-01-05T22:12:23+00:00"))
        self.assertEqual(tuple(rows[1]), ("Priya K", "Priya K", "2026-08-05T14:12:23", "PDT", "2026-08-05T21:12:23+00:00"))
        self.assertEqual(pipeline.scan(self.db)["unsupported"], {".jpg": 1})
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}, before)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is not installed")
class SpeakingTests(Fixture):
    def load(self):
        for month in range(1, 7):
            key = f"Jordan_M_1_of_1/2024-0{month}-02_12-00-00_PST_Alex_R"
            base = self.write(key, ["one two three four five um"] + [f"line {i} has five words" for i in range(12)])
            self.video(base, (1, 0), (15, 0.5), (2, 0), (15, 0.3 + month / 50))  # Distinct bytes, so none is a copy.
        self.write("Jordan_M_1_of_1/2024-07-02_12-00-00_PST_Jordan_M", ["No video here."])
        broken = self.write("Jordan_M_1_of_1/2024-08-02_12-00-00_PST_Jordan_M", ["Broken video."])
        broken.with_suffix(".mp4").write_bytes(b"broken")
        ingest(self.db, self.source, quiet)

    def test_measures_once_reuses_transcripts_and_never_touches_sources(self):
        self.load()
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.source.rglob("*") if p.is_file()}
        with mock.patch.object(pipeline, "transcribe_media", side_effect=AssertionError("no transcription")):
            first = speaking.run(self.db, quiet, workers=2)
        self.assertEqual((first["measured"], first["failed"]), (6, 1))
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.source.rglob("*") if p.is_file()}, before)
        again = speaking.run(self.db, quiet)
        self.assertEqual((again["measured"], again["failed"]), (0, 1))  # Only the failure is retried.
        summary = speaking.summary(self.db, {})
        self.assertEqual(summary["progress"]["measured"], 6)
        person = summary["people"][0]
        self.assertEqual((person["name"], person["recordings"]), ("Alex R", 6))
        self.assertAlmostEqual(person["pauses_per_minute"], 60 / 33, delta=0.1)
        self.assertIsNone(person["by_year"][0]["wpm_speaking"] if person["pace_recordings"] < 5 else None)
        rid = self.db.execute("SELECT recording_id FROM speaking_style LIMIT 1").fetchone()[0]
        shown = server.recording_detail(self.db, rid)["speaking"]
        self.assertEqual(shown["measured"]["pause_count"], 1)
        self.assertEqual(shown["estimated"]["fillers"]["um"], 1)
        self.assertEqual(shown["metrics"]["wpm_speaking"]["basis"], "estimated")
        self.assertTrue(any("um" in text for text in shown["limitations"]))
        with self.db:
            self.db.execute("INSERT INTO exclusion(kind,value) VALUES('speaker','Alex R')")
        self.assertEqual(speaking.summary(self.db, {})["people"], [])

    def test_new_transcript_version_is_measured_again(self):
        self.load()
        speaking.run(self.db, quiet)
        self.write("Jordan_M_1_of_1/2024-01-02_12-00-00_PST_Alex_R", ["A corrected transcript."])
        ingest(self.db, self.source, quiet)
        self.assertEqual(speaking.progress(self.db)["measured"], 5)  # The old numbers no longer count.
        self.assertEqual(speaking.run(self.db, quiet)["measured"], 1)

    def test_is_optional_in_processing(self):
        self.load()
        with self.db:
            self.db.execute("INSERT INTO settings VALUES('source_root',?) ON CONFLICT(key) DO NOTHING", (str(self.source),))
        with mock.patch("conversation_archive.semantic.build_index", return_value={}), \
             mock.patch("conversation_archive.ingest.verify_media", return_value={}):
            for chosen, status in ((False, "skipped"), (True, "complete")):
                steps = pipeline.process(self.db, self.database, quiet, transcribe=False, use_model=False, speaking=chosen)["steps"]
                self.assertEqual(next(s for s in steps if s["name"].startswith("Speaking"))["status"], status)


class ParticipantTests(Fixture):
    """Names come from the recordings or from participants.json; none are built into the program."""

    def load(self, *keys):
        for key in keys:
            self.write(key, ["I am driving to work."])
        ingest(self.db, self.source, quiet)
        return participants.active()

    def configure(self, **data):
        (self.database.parent / participants.FILE).write_text(json.dumps(data))
        return participants.refresh(self.db)

    def test_owner_is_the_sender_with_several_conversations(self):
        people = self.load("Jordan_M_1_of_1/2024-01-01_10-00-00_PST_Jordan_M", "Jordan_M_1_of_1/2024-01-01_11-00-00_PST_Alex_R",
                           "Jordan_M_1_of_1/2024-01-01_12-00-00_PST_Jordan_M", "Riley_S_1_of_1/2024-01-02_10-00-00_PST_Alex_R")
        self.assertEqual((people.owner, people.partners), ("Alex", ["Jordan", "Riley"]))  # Riley sent nothing.
        self.assertEqual(participants.senders(self.db), ["Alex", "Jordan"])
        self.assertEqual(make_plan("Where did I work?").people, ["Alex"])
        profile = person_profile(self.db, "Riley")
        self.assertIn("only Alex's side", profile["coverage_note"])
        run_rules(self.db, quiet)
        run_lexicon(self.db, quiet)
        self.assertNotIn("Where did", " ".join(example_questions(self.db)))  # Jobs need facts from a model.
        with mock.patch("conversation_archive.evaluate.has_facts", return_value=True):
            questions = example_questions(self.db)
        self.assertIn("Where did Jordan work in 2024?", questions)
        self.assertNotIn("{", " ".join(questions))

    def test_a_library_without_other_people_or_names_still_works(self):
        self.assertIsNone(self.load("diary/IMG_0412").owner)
        plan = make_plan("Where did I work?")
        self.assertEqual(plan.people, [])
        answer(self.db, plan)
        self.assertEqual(example_questions(self.db), [])
        json.dumps(server.vocabulary(self.db))
        json.dumps(analytics(self.db, make_plan("")))

    def test_people_who_share_a_first_name_stay_apart(self):
        people = self.load("Sam_K_1_of_1/2024-01-01_10-00-00_PST_Sam_K", "Sam_T_1_of_1/2024-01-01_11-00-00_PST_Sam_T",
                           "Sam_T_1_of_1/2024-01-01_12-00-00_PST_Alex_R", "Sam_K_1_of_1/2024-01-01_13-00-00_PST_Alex_R")
        self.assertEqual(people.partners, ["Sam K", "Sam T"])
        self.assertEqual(explore(self.db, {"unit": "recordings", "speaker": "Sam K"})["total"], 1)
        self.assertEqual(explore(self.db, {"unit": "recordings", "speaker": "Alex"})["total"], 2)

    def test_private_file_sets_owner_names_spellings_and_prompt_wording(self):
        self.load("Jordan_M_1_of_1/2024-01-01_10-00-00_PST_Jordan_M", "Jordan_M_1_of_1/2024-01-01_11-00-00_PST_Alex_R")
        before = (extract.prompt_sha(), themes.prompt_sha())
        people = self.configure(owner="Alex R", people=[{"label": "Jordan M", "aliases": ["jordy"]}, {"label": "Alex R"}])
        self.assertEqual((list(people.names.values()), make_plan("What did jordy say?").people), (["Alex", "Jordan"], ["Jordan"]))
        self.assertEqual((extract.prompt_sha(), themes.prompt_sha()), before)  # Same owner: cached output stays valid.
        self.configure(owner="Jordan M", people=[{"label": "Jordan M"}, {"label": "Alex R"}], prompt_examples={"pet_death": "Death of Rex"})
        self.assertIn("Jordan's mother", extract.system_prompt())
        self.assertIn("Death of Rex", themes.system_prompt())
        self.assertNotIn("<", themes.system_prompt().replace("<OWNER>", "<"))
        self.configure(owner="Alex R", people=[{"label": "Alex R", "name": "Lex"}, {"label": "Jordan M"}])
        self.assertEqual(explore(self.db, {"unit": "recordings", "speaker": "Lex"})["total"], 1)
        self.assertEqual(len(answer(self.db, make_plan("What did Lex say about driving?"))["evidence"]), 1)

    def test_bad_file_is_reported_and_saving_never_replaces_it(self):
        self.load("Jordan_M_1_of_1/2024-01-01_10-00-00_PST_Jordan_M", "Jordan_M_1_of_1/2024-01-01_11-00-00_PST_Alex_R")
        with self.assertRaisesRegex(ValueError, "Unknown sender"):
            participants.save(self.db, "Nobody")
        path = participants.save(self.db)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            participants.save(self.db)
        for bad in ('{"owner": "X", "people": []}', '{"people": "no"}', "[]", "{"):
            path.write_text(bad)
            with self.assertRaises(ValueError):
                connect(self.database)


class ServerErrorTests(Fixture):
    def test_unexpected_errors_get_an_answer_without_private_text(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with mock.patch("builtins.print") as printed:
            Thread(target=server.serve, args=(self.database, port), daemon=True).start()
            url = f"http://127.0.0.1:{port}"
            for _ in range(50):
                try:
                    urlopen(url + "/api/speaking", timeout=5).close()
                    break
                except OSError:
                    time.sleep(0.05)
            with mock.patch("conversation_archive.server.answer", side_effect=RuntimeError("secret words")):
                with self.assertRaises(HTTPError) as caught:
                    urlopen(url + "/api/search?q=secret+words", timeout=5)
            self.assertEqual(caught.exception.code, 500)
            self.assertIn("RuntimeError", json.load(caught.exception)["error"])
            self.assertNotIn("secret", " ".join(str(call) for call in printed.call_args_list))
            with self.assertRaises(HTTPError) as refused:  # Requests addressed to another host are still refused.
                urlopen(Request(url + "/api/speaking", headers={"Host": "example.com"}), timeout=5)
            self.assertEqual(refused.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
