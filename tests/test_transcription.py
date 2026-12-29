"""Adding recordings: silence, failures, interruption, copies and time zones. Whisper itself is replaced by a stand-in."""
from datetime import datetime
from pathlib import Path
from unittest import mock
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest

from conversation_archive import pipeline, server
from conversation_archive.db import connect, migrate, recording_stages, status
from conversation_archive.ingest import identity, ingest
from conversation_archive.verify import verify
from speech_style import transcribe

from test_regressions import Fixture, quiet

HAS_FFMPEG = bool(shutil.which("ffmpeg"))
DAY = "Jordan_M_1_of_1/2024-01-10_09-00-00_PST_Jordan_M/2024-01-10_09-00-00_PST_Jordan_M"


def whisper(*_, **__):
    return {"text": " Hello there.", "language": "en", "segments": [{"id": 0, "start": 0, "end": 1.5, "text": " Hello there."}]}


class TranscriptionTests(Fixture):
    def base(self, key=DAY):
        path = self.source / key
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def ids(self):
        return {r["id"]: r["present"] for r in self.db.execute("SELECT id,present FROM recording")}

    # ------------------------------------------------------------------ copies

    def test_a_later_copy_never_replaces_the_indexed_recording(self):
        base = self.write(DAY, ["Original words."])
        base.with_suffix(".mp4").write_bytes(b"same video")
        ingest(self.db, self.source, quiet)
        before = self.ids()
        for folder in ("Added/Jordan_M", "Jordan_M_1_of_2"):  # "Added" sorts first; both copies have as many files.
            copy = self.base(f"{folder}/{base.name}/{base.name}")
            copy.with_suffix(".mp4").write_bytes(b"same video")
            for suffix in (".json", ".srt", ".txt"):
                copy.with_suffix(suffix).write_text(base.with_suffix(".json").read_text())
        self.assertEqual(len(pipeline.scan(self.db)["duplicates"]), 2)
        ingest(self.db, self.source, quiet)
        self.assertEqual(self.ids(), before)
        after = pipeline.scan(self.db)
        self.assertEqual((after["duplicates"], after["new"]), ([], []))

    def test_two_copies_of_a_new_video_are_transcribed_once(self):
        for key in (DAY, "Added/Jordan_M/" + DAY.split("/", 1)[1]):
            self.base(key).with_suffix(".mp4").write_bytes(b"new video")
        with self.db:
            self.db.execute("INSERT INTO settings VALUES('source_root',?)", (str(self.source),))
        found = pipeline.scan(self.db)
        self.assertEqual((len(found["untranscribed"]), len(found["duplicates"])), (1, 1))

    # ------------------------------------------------------------------ import before transcription

    def test_a_video_without_a_transcript_waits_instead_of_failing(self):
        self.base().with_suffix(".mp4").write_bytes(b"video")
        result = ingest(self.db, self.source, quiet)
        self.assertEqual((result.get("without_transcript"), result.get("failed")), (1, None))
        self.assertEqual(status(self.db)["stage_failures"], [])
        self.assertEqual(recording_stages(self.db)[0]["stages"]["fts"][0]["detail"], "No transcript yet")
        self.assertEqual(pipeline.scan(self.db)["failed"], [])

    def test_verify_before_the_first_import_explains_itself(self):
        with self.assertRaisesRegex(ValueError, "No recordings have been added yet"):
            verify(self.db, announce=quiet)

    # ------------------------------------------------------------------ Whisper

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg is not installed")
    def test_silence_is_never_sent_to_whisper(self):
        quiet_clip, loud_clip = self.base(DAY + "_a"), self.base(DAY + "_b")
        self.video(quiet_clip, (2, 0))
        self.video(loud_clip, (1, 0), (1, 0.05))
        model = mock.Mock(side_effect=whisper)
        files = transcribe.transcribe_media(quiet_clip.with_suffix(".mp4"), transcriber=model)
        model.assert_not_called()
        self.assertEqual((json.loads(files[".json"])["segments"], files[".txt"].strip()), ([], ""))
        self.assertIn("Hello", transcribe.transcribe_media(loud_clip.with_suffix(".mp4"), transcriber=model)[".txt"])
        for suffix, content in files.items():
            quiet_clip.with_suffix(suffix).write_text(content)
        loud_clip.with_suffix(".mp4").unlink()
        self.assertEqual(ingest(self.db, self.source, quiet)["indexed"], 1)
        self.assertEqual(pipeline.scan(self.db)["untranscribed"], [])

    def test_words_invented_after_the_end_or_over_silence_are_left_out(self):
        import numpy
        tone = numpy.sin(numpy.arange(int(30.1 * transcribe.DECODE_RATE)) / 5).astype("float32") / 4
        tone[10 * transcribe.DECODE_RATE:20 * transcribe.DECODE_RATE] = 0
        def result(*spans):
            segments = [{"id": i, "start": a, "end": b, "text": f" {text}"} for i, (a, b, text) in enumerate(spans)]
            return {"text": "".join(s["text"] for s in segments), "language": "en", "segments": segments}
        spoken = result((0, 9.5, "One."), (9, 21, "Two."), (29.5, 30.4, "Bye."))
        self.assertIs(transcribe.without_inventions(spoken, tone), spoken)
        looped = result((0, 9.5, "One."), (12, 14, "Thank you."), (29.5, 30.1, "Bye."), (30, 30.7, "Again."), (31, 31.2, "Again."))
        cleaned = transcribe.without_inventions(looped, tone)
        self.assertEqual([s["id"] for s in cleaned["segments"]], [0, 2])
        self.assertEqual(cleaned["text"], " One. Bye.")
        short = result((0, 0.1, "Hi."))
        self.assertIs(transcribe.without_inventions(short, tone[:1600]), short)

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg is not installed")
    def test_decoded_audio_is_not_written_to_disk(self):
        self.video(self.base(), (1, 0.5))
        temporary = self.path / "tmp"
        temporary.mkdir()

        def look(samples, **_):
            self.assertEqual(list(temporary.iterdir()), [])
            self.assertAlmostEqual(len(samples) / 16000, 1, delta=0.1)
            return whisper()
        with mock.patch("tempfile.tempdir", str(temporary)):
            transcribe.transcribe_media(self.base().with_suffix(".mp4"), transcriber=look)

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg is not installed")
    def test_words_after_a_hole_in_the_sound_keep_their_place_in_the_video(self):
        whole = self.path / "whole.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=440:d=6:r=16000", "-af",
                        "aselect='not(between(t,2,4))'", "-c:a", "pcm_s16le", whole], check=True)
        self.assertAlmostEqual(len(transcribe.decode(whole)) / 16000, 6, delta=0.2)

    def test_the_most_complete_transcript_file_is_written_first(self):
        self.assertEqual(next(iter(transcribe.transcript_files(whisper(), "m", "a.mp4"))), ".json")

    def test_model_is_read_locally_once_downloaded(self):
        folder = self.path / "weights"
        folder.mkdir()
        calls = []

        def download(name, *, local_files_only=False, revision=None, **_):
            calls.append((local_files_only, revision))
            if local_files_only and not (folder / "config.json").exists():
                raise FileNotFoundError(name)
            (folder / "config.json").write_text("{}")
            (folder / "weights.safetensors").write_text("")
            return str(folder)
        hub = mock.Mock(snapshot_download=download)
        turbo = transcribe.MODELS["turbo"]
        with mock.patch.dict(sys.modules, huggingface_hub=hub):
            for _ in range(2):
                self.assertEqual(transcribe.local_model(turbo), str(folder))
            self.assertEqual([local for local, _ in calls], [True, False, True])
            self.assertEqual({revision for _, revision in calls}, {transcribe.REVISIONS[turbo]})
            hub.snapshot_download = mock.Mock(side_effect=ConnectionError("secret-host"))
            with self.assertRaisesRegex(transcribe.ModelUnavailable, "needed once") as caught:
                transcribe.local_model(turbo)
            self.assertNotIn("secret-host", str(caught.exception))

    def test_every_named_model_is_pinned(self):
        self.assertEqual(set(transcribe.MODELS.values()), set(transcribe.REVISIONS))

    def test_one_bad_recording_does_not_stop_the_rest_but_a_missing_model_does(self):
        keys = [DAY + end for end in "abc"]
        for key in keys:
            self.base(key).with_suffix(".mp4").write_bytes(key.encode())
        with self.db:
            self.db.execute("INSERT INTO settings VALUES('source_root',?)", (str(self.source),))
        entries = pipeline.scan(self.db)["untranscribed"]
        self.base(keys[2]).with_suffix(".mp4").unlink()  # Deleted after the scan.
        good = transcribe.transcript_files(whisper(), "m", "x.mp4")
        with mock.patch.object(pipeline, "transcript_files_for", side_effect=[RuntimeError("[metal] out of memory"), good]):
            result = pipeline.transcribe_missing(self.db, quiet, entries=entries)
        self.assertEqual([f["error"] for f in result["failed"]], ["[metal] out of memory", "video not found"])
        self.assertEqual(len(result["transcribed"]), 1)
        with mock.patch.object(pipeline, "transcript_files_for", side_effect=transcribe.ModelUnavailable("no model")) as tried:
            with self.assertRaises(transcribe.ModelUnavailable):
                pipeline.transcribe_missing(self.db, quiet, entries=entries[:1] + entries[:1])
            self.assertEqual(tried.call_count, 1)

    def test_an_existing_transcript_is_kept_and_not_transcribed_again(self):
        base = self.base()
        base.with_suffix(".mp4").write_bytes(b"video")
        with self.db:
            self.db.execute("INSERT INTO settings VALUES('source_root',?)", (str(self.source),))
        entries = pipeline.scan(self.db)["untranscribed"]
        base.with_suffix(".txt").write_text("Typed by hand meanwhile.")
        with mock.patch.object(pipeline, "transcript_files_for") as run:
            self.assertIn("already exists", pipeline.transcribe_missing(self.db, quiet, entries=entries)["failed"][0]["error"])
            run.assert_not_called()
        self.assertEqual((base.with_suffix(".txt").read_text(), base.with_suffix(".json").exists()), ("Typed by hand meanwhile.", False))

    # ------------------------------------------------------------------ jobs

    def test_processing_continues_when_a_model_cannot_be_downloaded(self):
        self.write(DAY, ["My cat knocked over the lamp."])
        with self.db:
            self.db.execute("INSERT INTO settings VALUES('source_root',?)", (str(self.source),))
        with mock.patch("conversation_archive.semantic.fetch_model", side_effect=ConnectionError("offline")), \
             mock.patch("conversation_archive.ingest.verify_media", return_value={}):
            result = pipeline.process(self.db, self.database, quiet, use_model=False)
        steps = {step["name"]: step for step in result["steps"]}
        self.assertEqual(steps["Semantic index"]["status"], "failed")
        self.assertIn("word search works without it", steps["Semantic index"]["detail"])
        self.assertEqual(steps["Animals and subjects"]["status"], "complete")

    def test_a_killed_job_can_be_started_again(self):
        job = "abcdef0123456789"
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--job", job])
        self.addCleanup(child.wait)
        with self.db:
            self.db.execute("INSERT INTO job(id,kind,status,pid) VALUES (?,'process','running',?)", (job, child.pid))
        self.assertEqual(pipeline.running_job(self.db)["id"], job)
        child.send_signal(signal.SIGKILL)  # Not waited for, so it stays in the process table as the server's child would.
        deadline = time.time() + 10
        while pipeline.running_job(self.db) and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(pipeline.jobs(self.db)[0]["status"], "failed")
        with self.db:  # Another program that now has the same number is not the job.
            self.db.execute("INSERT INTO job(id,kind,status,pid) VALUES ('other','process','running',?)", (os.getpid(),))
        self.assertIsNone(pipeline.running_job(self.db))

    def test_ctrl_c_ends_without_a_traceback(self):
        from conversation_archive import cli
        with mock.patch.object(cli, "run", side_effect=KeyboardInterrupt), mock.patch("sys.stderr"), \
             mock.patch("sys.argv", ["conversation-archive", "--db", str(self.database), "transcribe"]), self.assertRaises(SystemExit) as stop:
            cli.main()
        self.assertEqual(stop.exception.code, 130)

    def test_another_archives_scheduler_is_neither_shown_nor_controlled(self):
        from threading import Thread
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        from conversation_archive import scheduler
        made = []
        real = server.ThreadingHTTPServer
        with mock.patch.object(server, "ThreadingHTTPServer", lambda *a: made.append(real(*a)) or made[0]), \
             mock.patch("builtins.print"), mock.patch.object(scheduler, "send_command") as send:
            import socket
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            thread = Thread(target=server.serve, args=(self.database, port), daemon=True)
            thread.start()
            while not made:
                time.sleep(0.01)
            try:
                url = f"http://127.0.0.1:{port}/api/scheduler"
                self.assertFalse(json.load(urlopen(url))["installed"])
                with self.assertRaises(HTTPError) as refused:
                    urlopen(Request(url, b'{"action":"start_now"}', {"Content-Type": "application/json", "X-Archive-Request": "1"}))
                self.assertEqual(refused.exception.code, 400)
                refused.exception.close()
                send.assert_not_called()
            finally:
                made[0].shutdown()
                thread.join()

    # ------------------------------------------------------------------ time zones

    def test_other_time_zones_keep_date_and_sender(self):
        def parsed(zone, stamp="2024-07-04_12-00-00"):
            return identity(f"Ann_B_1_of_1/x/{stamp}_{zone}_Ann_B")[1:]
        self.assertEqual(parsed("PDT"), ("Ann B", "2024-07-04T12:00:00", "PDT", "2024-07-04T19:00:00+00:00"))
        self.assertEqual(parsed("EDT")[3], "2024-07-04T16:00:00+00:00")
        self.assertEqual(parsed("CEST")[3], "2024-07-04T10:00:00+00:00")
        self.assertEqual(parsed("GMT+0530"), ("Ann B", "2024-07-04T12:00:00", "GMT+0530", "2024-07-04T06:30:00+00:00"))
        self.assertEqual(parsed("GMT-3")[3], "2024-07-04T15:00:00+00:00")
        self.assertEqual(parsed("IST"), ("Ann B", "2024-07-04T12:00:00", "IST", None))  # Three countries use IST.
        self.assertEqual(parsed("QQQ")[0], "Unknown")

    def test_uploads_use_the_archives_own_time_zone(self):
        label = lambda place, month: pipeline.zone_label(datetime(2024, month, 4, 12), place)
        self.assertEqual([label("America/Los_Angeles", 1), label("America/Los_Angeles", 7), label("Europe/London", 7),
                          label("Asia/Kolkata", 7), label("America/Sao_Paulo", 7), label("Europe/Dublin", 7)],
                         ["PST", "PDT", "BST", "GMT+0530", "GMT-0300", "GMT+0100"])
        self.write("Ann_B_1_of_1/a/2024-01-10_09-00-00_EST_Ann_B", ["Hello."])
        ingest(self.db, self.source, quiet)
        self.assertEqual(pipeline.home_zone(self.db), "America/New_York")
        self.assertEqual(server.vocabulary(self.db)["time_zone"], "America/New_York")
        report = verify(self.db, announce=quiet)["dates"]
        self.assertEqual((report["utc_conversion_errors"], report["declared_zone_differs_from_daylight_saving_rules"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
