"""Synthetic tests for lexicon facets, themes, collections, exploration, people and the add-and-process pipeline."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
import json
import unittest

from conversation_archive import pipeline, themes
from conversation_archive.catalog import animals, group_detail, groups, overview, subjects
from conversation_archive.db import connect, migrate
from conversation_archive.explore import chronicle, explore, export_csv, fts_query
from conversation_archive.ingest import identity, ingest
from conversation_archive.lexicon import animals_in, run_lexicon, subjects_in
from conversation_archive.people import clean_phases, person_profile
from conversation_archive.server import apply_correction
from conversation_archive.topics import run_rules


def item(**values):
    base = {"y": "story_idea", "n": "Time-loop heist screenplay", "w": "I", "d": "A crew relives one robbery.",
            "dt": ["museum vault", "five loops"], "ar": "film_tv", "c": "", "an": "", "pp": [], "em": ["excitement"],
            "i": 3, "f": True, "t": "unspecified", "te": "", "q": "a heist movie where the crew keeps reliving the same night", "l": 0}
    base.update(values)
    return base


def response(items):
    return {"content": json.dumps({"items": items}), "finish": "stop", "prompt_tokens": 10, "completion_tokens": 5,
            "elapsed_ms": 1, "max_tokens": 2600}


class ExpansionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.source = self.path / "source"
        self.source.mkdir()
        self.database = self.path / "local" / "archive.sqlite"
        migrate(self.database)
        self.db = connect(self.database)
        self.addCleanup(self.db.close)

    def write(self, stamp, speaker, texts, thread="Jordan_M_1_of_1", zone="PST"):
        base = self.source / thread / f"{stamp}_{zone}_{speaker}" / f"{stamp}_{zone}_{speaker}"
        base.parent.mkdir(parents=True, exist_ok=True)
        doc = {"model": "test", "language": "en", "text": " ".join(texts),
               "segments": [{"id": i, "start": i * 5, "end": i * 5 + 5, "text": t} for i, t in enumerate(texts)]}
        base.with_suffix(".json").write_text(json.dumps(doc))
        return base

    def load(self):
        result = ingest(self.db, self.source, lambda _: None)
        self.db.execute("UPDATE recording SET duration_ms=600000")
        self.db.commit()
        return result

    def themed(self, items_by_call):
        calls = iter(items_by_call)
        with mock.patch.object(themes, "call_with_retry", side_effect=lambda *a, **k: response(next(calls))):
            return themes.run(self.db, lambda _: None, workers=1)

    # ------------------------------------------------------------------ lexicon

    def test_animals_skip_idioms_programming_and_sports(self):
        self.assertEqual([a for a, _, _ in animals_in("We saw a moose and two bald eagles by the river")], ["moose", "eagle"])
        for text in ("I was sick as a dog", "I wrote a python script", "the bears game", "chicken sandwiches again",
                     "she does that every time"):
            self.assertEqual(animals_in(text), [], text)
        self.assertEqual(animals_in("a ball python")[0][0], "snake")
        self.assertIn("qm.double_slit", [k for k, _, _ in subjects_in("the double slit experiment")])
        self.assertEqual(subjects_in("oh my god, the youtube algorithm"), [])

    def test_lexicon_tags_every_recording_once(self):
        self.write("2024-01-02_12-00-00", "Alex_R", ["My dog chased a squirrel.", "My dog chased a squirrel.",
                                                       "Probability explains the Monty Hall problem."])
        self.load()
        first = run_lexicon(self.db, lambda _: None)
        self.assertEqual((first["animal_mentions"], first["subject_mentions"]), (2, 1))  # Repeated line counted once.
        self.assertEqual(run_lexicon(self.db, lambda _: None)["recordings"], 0)
        found = explore(self.db, {"unit": "mentions", "facet": "animal", "value": "dog"})
        self.assertEqual(found["total"], 1)
        self.assertEqual(animals(self.db, {})["species"][0]["recordings"], 1)
        self.assertTrue(any(s["value"] == "math.probability" and s["recordings"] == 1
                            for area in subjects(self.db, {})["areas"] for s in area["subjects"]))

    # ------------------------------------------------------------------ themes

    def test_theme_items_keep_transcript_quotes_and_resolve_owner(self):
        self.write("2024-01-02_12-00-00", "Alex_R", ["So I had this idea for a heist movie where the crew keeps "
                                                       "reliving the same night, and it ends in a vault."])
        self.load()
        summary = self.themed([[item(), item(y="unknown"), item(q="words the transcript never contained at all"),
                                item(y="memory", n="Last summer trip", te="last summer", t="past",
                                     q="it ends in a vault")]])
        self.assertEqual(summary["items"], 2)
        self.assertEqual(summary["rejected_quote_not_found"], 1)
        self.assertEqual(summary["rejected_unknown_type"], 1)
        rows = self.db.execute("SELECT * FROM active_theme_item ORDER BY type").fetchall()
        self.assertEqual(rows[1]["owner"], "Alex")
        self.assertIn("heist movie where the crew", rows[1]["quote"])
        memory_time = self.db.execute("SELECT * FROM temporal_extent WHERE id=?", (rows[0]["event_time"],)).fetchone()
        self.assertEqual(memory_time["expression"], "")  # "last summer" is not in the transcript, so it is dropped.
        self.assertEqual(self.themed([])["selected_recordings"], 0)  # Completed recordings are not reread.

    def test_groups_merge_the_same_idea_across_recordings_and_follow_corrections(self):
        self.write("2024-01-02_12-00-00", "Alex_R", ["a heist movie where the crew keeps reliving the same night"])
        self.write("2024-03-02_12-00-00", "Jordan_M", ["your heist movie where the crew keeps reliving the same night is great"])
        self.write("2024-05-02_12-00-00", "Alex_R", ["a dream about a flooding house with my grandmother inside"])
        self.load()
        self.themed([[item()], [item(n="Time loop heist screenplay", w="you",
                                     q="heist movie where the crew keeps reliving the same night")],
                     [item(y="dream", n="Flooding house dream", f=False, q="a dream about a flooding house with my grandmother")]])
        result = themes.group_items(self.db)
        self.assertEqual((result["items"], result["groups"], result["multi_mention_groups"]), (3, 2, 1))
        listing = groups(self.db, {"type": "story_idea"})
        self.assertEqual(listing["groups"][0]["items"], 2)
        self.assertEqual(listing["groups"][0]["owners"], ["Alex"])
        key = listing["groups"][0]["key"]
        self.assertEqual(len(group_detail(self.db, key)["items"]), 2)
        second = group_detail(self.db, key)["items"][1]["item_key"]
        apply_correction(self.db, {"type": "item", "item_key": second, "action": "reject", "reason": "Not the same idea"})
        self.assertEqual(groups(self.db, {"type": "story_idea"})["groups"][0]["items"], 1)
        apply_correction(self.db, {"type": "item", "item_key": second, "action": "restore", "reason": "It was"})
        apply_correction(self.db, {"type": "item", "item_key": key, "action": "rename_group", "updated": {"title": "Loop"},
                                   "reason": "Working title"})
        self.assertEqual(groups(self.db, {"type": "story_idea"})["groups"][0]["title"], "Loop")
        with self.assertRaises(ValueError):
            apply_correction(self.db, {"type": "item", "item_key": key, "action": "reject", "reason": " "})
        self.assertEqual(next(c for c in overview(self.db)["collections"] if c["type"] == "dream")["items"], 1)

    # ------------------------------------------------------------------ explore and chronicle

    def test_explore_filters_sorts_groups_and_exports(self):
        self.write("2023-01-02_08-00-00", "Alex_R", ["Quantum entanglement is spooky action at a distance."])
        self.write("2024-01-02_20-00-00", "Jordan_M", ["I went fishing and caught a salmon near Lakeview."])
        self.load()
        run_rules(self.db, lambda _: None)
        run_lexicon(self.db, lambda _: None)
        self.assertEqual(explore(self.db, {"unit": "recordings", "speaker": "Jordan"})["total"], 1)
        self.assertEqual(explore(self.db, {"unit": "recordings", "topic": "quantum_physics"})["total"], 1)
        self.assertEqual(explore(self.db, {"unit": "recordings", "topic_not": "quantum_physics"})["total"], 1)
        self.assertEqual(explore(self.db, {"unit": "recordings", "hour_from": "18", "hour_to": "23"})["total"], 1)
        self.assertEqual(explore(self.db, {"unit": "moments", "q": '"spooky action"'})["total"], 1)
        self.assertEqual(explore(self.db, {"unit": "moments", "q": "salmon -Lakeview"})["total"], 0)
        grouped = explore(self.db, {"unit": "recordings", "group": "year", "sort": "oldest"})
        self.assertEqual([g["key"] for g in grouped["groups"]], ["2023", "2024"])
        self.assertIn("salmon", export_csv(self.db, {"unit": "mentions", "value": "salmon"}))
        self.assertEqual(fts_query('"a phrase" word -not'), '("a phrase" "word") NOT "not"')
        self.assertIsNone(fts_query("  "))
        timeline = chronicle(self.db, {"overlay": "topic:quantum_physics,animal:salmon,q:salmon"})
        self.assertEqual(sum(lane["recordings"] for lane in timeline["lanes"]), 2)
        self.assertEqual(sum(timeline["overlays"]["animal:salmon"].values()), 1)

    # ------------------------------------------------------------------ people

    def test_profile_without_own_recordings_describes_the_side_held(self):
        self.write("2022-05-02_12-00-00", "Alex_R", ["Hi Riley, how is the new baby?"], thread="Riley_S_2_of_3")
        self.load()
        profile = person_profile(self.db, "Riley")
        self.assertIn("only Alex's side", profile["coverage_note"])
        self.assertEqual((profile["stats"]["recordings"], profile["stats"]["basis"]), (1, "Alex's recordings to Riley"))
        self.assertEqual(clean_phases([{"place": None, "work": "a job", "events": []},
                                       {"place": "Lakeview", "work": "new job", "events": []}]),
                         [{"place": "Lakeview", "work": None, "events": []}])

    # ------------------------------------------------------------------ add and process

    def test_uploads_land_under_added_and_never_overwrite(self):
        self.write("2022-05-02_12-00-00", "Alex_R", ["Existing recording."])
        self.load()
        body = json.dumps({"segments": [{"id": 0, "start": 0, "end": 2, "text": "A new message from Nina."}],
                           "text": "A new message from Nina."}).encode()
        saved = pipeline.save_upload(self.db, BytesIO(body), len(body), filename="clip.json", thread="Nina S",
                                     sender="Nina S", recorded="2026-07-04T09:30:00")
        self.assertEqual(saved, "Added/Nina_S/2026-07-04_09-30-00_PDT_Nina_S/2026-07-04_09-30-00_PDT_Nina_S.json")
        with self.assertRaises(FileExistsError):
            pipeline.save_upload(self.db, BytesIO(body), len(body), filename="clip.json", thread="Nina S",
                                 sender="Nina S", recorded="2026-07-04T09:30:00")
        for bad in ({"filename": "x.exe"}, {"thread": "../../etc"}, {"recorded": "yesterday"}):
            with self.assertRaises(ValueError):
                pipeline.save_upload(self.db, BytesIO(body), len(body), **{"filename": "c.json", "thread": "Nina S",
                                                                           "sender": "Nina S", "recorded": "2026-07-04T09:30:00", **bad})
        self.assertEqual(identity(Path(saved).with_suffix("").as_posix())[:2], ("Nina S", "Nina S"))
        self.assertEqual(len(pipeline.scan(self.db)["new"]), 1)
        self.load()
        self.assertEqual(self.db.execute("SELECT thread FROM recording WHERE sender='Nina S'").fetchone()[0], "Nina S")
        self.assertEqual(pipeline.scan(self.db)["new"], [])

    def test_scan_finds_untranscribed_videos_and_skips_byte_copies(self):
        base = self.write("2022-05-02_12-00-00", "Alex_R", ["Existing recording."])
        base.with_suffix(".mp4").write_bytes(b"video-bytes")
        self.load()
        self.db.execute("UPDATE asset SET sha256=(SELECT sha256 FROM asset WHERE kind='json') WHERE kind='video'")
        import hashlib
        self.db.execute("UPDATE asset SET sha256=? WHERE kind='video'", (hashlib.sha256(b"video-bytes").hexdigest(),))
        self.db.commit()
        copy = self.source / "Jordan_M_1_of_2" / "2022-05-02_12-00-00_PST_Alex_R"
        copy.mkdir(parents=True)
        (copy / "2022-05-02_12-00-00_PST_Alex_R.mp4").write_bytes(b"video-bytes")
        fresh = self.source / "Jordan_M_1_of_2" / "2026-01-01_10-00-00_PST_Jordan_M"
        fresh.mkdir()
        (fresh / "2026-01-01_10-00-00_PST_Jordan_M.mp4").write_bytes(b"other-video")
        found = pipeline.scan(self.db)
        self.assertEqual([e["key"] for e in found["untranscribed"]], ["Jordan_M_1_of_2/2026-01-01_10-00-00_PST_Jordan_M/2026-01-01_10-00-00_PST_Jordan_M"])
        self.assertEqual(len(found["duplicates"]), 1)

        def fake(video, model):
            return pipeline.transcript_files({"text": "Hello from Jordan.", "language": "en",
                                              "segments": [{"id": 0, "start": 0, "end": 1.5, "text": "Hello from Jordan."}]},
                                             model, video)
        with mock.patch.object(pipeline, "transcript_files_for", side_effect=fake):
            result = pipeline.transcribe_missing(self.db, lambda _: None, entries=found["untranscribed"])
        self.assertEqual(len(result["transcribed"]), 1)
        written = json.loads((fresh / "2026-01-01_10-00-00_PST_Jordan_M.json").read_text())
        self.assertEqual((written["schema_version"], written["source"]), (1, "2026-01-01_10-00-00_PST_Jordan_M.mp4"))
        with mock.patch.object(pipeline, "transcript_files_for", side_effect=fake):  # Never overwrites.
            again = pipeline.transcribe_missing(self.db, lambda _: None, entries=found["untranscribed"])
        self.assertIn("already exists", again["failed"][0]["error"])

    def test_process_runs_every_stage_once_and_reports_to_the_job(self):
        self.write("2022-05-02_12-00-00", "Alex_R", ["My cat knocked over the lamp again."])
        with self.db:
            self.db.execute("INSERT INTO settings VALUES('source_root',?)", (str(self.source.resolve()),))
            self.db.execute("INSERT INTO job(id,kind,status) VALUES ('j1','process','running')")
        with mock.patch("conversation_archive.semantic.build_index", return_value={"embedded": 0}), \
             mock.patch("conversation_archive.ingest.verify_media", return_value={}):
            result = pipeline.process(self.db, self.database, lambda _: None, transcribe=False, use_model=False, job="j1")
        self.assertEqual(result["new_or_changed"], 1)
        job = pipeline.jobs(self.db)[0]
        self.assertEqual(job["status"], "complete")
        statuses = {step["name"]: step["status"] for step in job["steps"]}
        self.assertEqual(statuses["Model extraction of facts"], "skipped")
        self.assertEqual(statuses["Animals and subjects"], "complete")
        self.assertEqual(self.db.execute("SELECT count(*) FROM subject_mention WHERE value='cat'").fetchone()[0], 1)
        with mock.patch("conversation_archive.semantic.build_index", return_value={}), \
             mock.patch("conversation_archive.ingest.verify_media", return_value={}):
            self.assertEqual(pipeline.process(self.db, self.database, lambda _: None, transcribe=False,
                                              use_model=False)["new_or_changed"], 0)


if __name__ == "__main__":
    unittest.main()
