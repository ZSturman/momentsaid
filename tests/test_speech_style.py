"""Synthetic tests for the standalone `speech_style` package. The first group is carried over from Analyze Speech."""
from array import array
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

from speech_style import audio, cli, transcribe
from speech_style.audio import analyze_audio, detect_pauses, measure
from speech_style.style import METRICS, speaking_style
from speech_style.text import analyze_corpus, analyze_text, collapse_repeats, transcript_record

HAS_FFMPEG = bool(shutil.which("ffmpeg"))


class SpeechStyleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def wav(self, sections, channels=1, name="fixture.wav", rate=1000):
        samples = array("h")
        for milliseconds, amplitude in sections:
            samples.extend([amplitude] * (milliseconds * rate // 1000) * channels)
        if sys.byteorder != "little":
            samples.byteswap()
        path = self.root / name
        with wave.open(str(path), "wb") as output:
            output.setnchannels(channels)
            output.setsampwidth(2)
            output.setframerate(rate)
            output.writeframes(samples.tobytes())
        return path

    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cli.main([str(a) for a in args])
        return code, json.loads(out.getvalue()) if out.getvalue() else None

    # -------------------------------------------------------------- carried over from Analyze Speech

    def test_text_and_empty_text(self):
        result = analyze_text("Um, I'm ready! Uh, let's go.")
        self.assertEqual((result["word_count"], result["sentence_count"], result["filler_counts"]["um"]), (6, 2, 1))
        self.assertEqual(analyze_text("")["average_words_per_sentence"], 0)

    def test_filename_metadata_bom_and_invalid_date(self):
        path = self.root / "Example_Speaker_2023-04-29_18-34-49.txt"
        path.write_text("\ufeffHello world.", encoding="utf-8")
        record = transcript_record(path)
        self.assertEqual((record["speaker"], record["recorded_at_local"], record["word_count"]),
                         ("Example_Speaker", "2023-04-29T18:34:49", 2))
        bad = self.root / "Example_2023-99-29_18-34-49.txt"
        bad.write_text("Hello.")
        self.assertEqual(transcript_record(bad)["metadata_status"], "unrecognized_filename")

    def test_corpus_preserves_unknown_and_reports_decode_failure(self):
        (self.root / "nested").mkdir()
        (self.root / "nested/Example_2023-04-29_18-34-49.txt").write_text("Hello world.")
        (self.root / "unknown.txt").write_text("")
        (self.root / "invalid.txt").write_bytes(b"\xff")
        code, result = self.run_cli("corpus", self.root)
        self.assertEqual(code, 1)  # Readable files are still reported.
        self.assertEqual([result[k] for k in ("files_found", "transcripts_analyzed", "empty_transcripts",
                                              "unrecognized_filenames")], [3, 2, 1, 1])
        self.assertEqual(len(result["errors"]), 1)
        self.assertNotIn("text", result["records"][0])

    def test_empty_and_missing_corpus(self):
        for directory in (self.root, self.root / "missing"):
            with self.assertRaises(ValueError):
                analyze_corpus(directory)

    def test_leading_interior_trailing_and_short_pauses(self):
        path = self.wav([(500, 0), (100, 10000), (600, 0), (100, 10000), (200, 0), (100, 10000), (700, 0)])
        self.assertEqual(detect_pauses(path), [(0, 500), (600, 1200), (1600, 2300)])

    def test_silence_and_no_pauses_are_json_safe(self):
        silent = analyze_audio(self.wav([(1000, 0)]))
        self.assertIsNone(silent["rms_dbfs"])
        self.assertEqual(silent["pause_count"], 1)
        loud = analyze_audio(self.wav([(1000, 10000)]))
        self.assertEqual((loud["pause_count"], loud["average_pause_seconds"]), (0, 0.0))
        json.dumps([silent, loud], allow_nan=False)

    def test_stereo_duration_and_transcript_rate(self):
        path = self.wav([(2000, 10000)], channels=2)
        transcript = self.root / "Example_2023-04-29_18-34-49.txt"
        transcript.write_text("One two three four.")
        result = analyze_audio(path, transcript)
        self.assertEqual((result["duration_seconds"], result["words_per_minute"]), (2, 120))

    def test_invalid_settings_and_missing_audio(self):
        path = self.wav([(100, 0)])
        for threshold, minimum in ((1, .5), (float("nan"), .5), (-40, 0), (-40, float("inf"))):
            with self.assertRaises(ValueError):
                analyze_audio(path, pause_threshold=threshold, min_pause_length=minimum)
        with self.assertRaises(ValueError):
            analyze_audio(self.root / "missing.wav")

    def test_import_needs_no_optional_packages_and_has_no_archive_dependency(self):
        code = ("import sys\nfor name in ('numpy','librosa','mlx_whisper','momentsaid'): sys.modules[name]=None\n"
                "import speech_style, speech_style.cli, speech_style.transcribe\n"
                "print(speech_style.analyze_text('um hello')['word_count'])")
        source = Path(audio.__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=self.root,
                                env={"PYTHONPATH": str(source), "PATH": "/usr/bin:/bin"})
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "2"), result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_report_file_is_never_overwritten(self):
        transcript = self.root / "a.txt"
        transcript.write_text("Hello.")
        report = self.root / "report.json"
        report.write_text("keep")
        with self.assertRaises(SystemExit) as stop:
            self.run_cli("transcript", transcript, "--output", report)
        self.assertEqual((stop.exception.code, report.read_text()), (2, "keep"))

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg is not installed")
    def test_compressed_audio_is_decoded_without_touching_the_source(self):
        wav = self.wav([(1000, 10000), (1000, 0), (1000, 10000)], rate=16000)
        media = self.root / "clip.m4a"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", wav, "-c:a", "aac", media], check=True, timeout=60)
        before = (media.read_bytes(), media.stat().st_mtime_ns, sorted(p.name for p in self.root.iterdir()))
        result = measure(media)
        self.assertAlmostEqual(result["duration_seconds"], 3, delta=0.15)
        self.assertEqual(result["pause_count"], 1)
        self.assertEqual((media.read_bytes(), media.stat().st_mtime_ns, sorted(p.name for p in self.root.iterdir())), before)

    def test_missing_ffmpeg_and_undecodable_media_give_clear_errors(self):
        broken = self.root / "broken.mp4"
        broken.write_bytes(b"not a video")
        with mock.patch.object(audio.shutil, "which", return_value=None), self.assertRaisesRegex(ValueError, "FFmpeg"):
            measure(broken)
        if HAS_FFMPEG:
            with self.assertRaisesRegex(ValueError, "could not decode"):
                measure(broken)

    # -------------------------------------------------------------- transcription: sources never move

    def fake(self, path, **_):
        return {"text": "Hello.", "language": "en", "segments": [{"start": 0, "end": 1, "text": "Hello.",
                                                                 "words": [{"word": "Hello.", "start": 0, "end": 1}]}]}

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg is not installed")
    def test_transcription_resumes_reuses_and_leaves_recordings_in_place(self):
        folder = self.root / "my videos"
        folder.mkdir()
        shutil.copy(self.wav([(500, 9000)]), folder / "one.wav")
        shutil.copy(self.root / "fixture.wav", folder / "two.wav")
        (folder / "two.txt").write_text("An existing transcript.")
        (folder / "broken.mp4").write_bytes(b"nope")
        originals = {p.name: p.read_bytes() for p in folder.iterdir()}
        dry = transcribe.transcribe_folder(folder, dry_run=True)
        self.assertEqual((dry["waiting"], dry["already_transcribed"], len(list(folder.iterdir()))), (2, 1, 4))
        first = transcribe.transcribe_folder(folder, transcriber=self.fake)
        self.assertEqual((first["completed"], len(first["failures"])), (1, 1))
        for name, content in originals.items():
            self.assertEqual((folder / name).read_bytes(), content)
        self.assertEqual(json.loads((folder / "one.json").read_text())["segments"][0]["words"][0]["word"], "Hello.")
        self.assertEqual(transcribe.transcribe_folder(folder, transcriber=self.fake)["completed"], 0)
        with self.assertRaises(ValueError):
            transcribe.transcribe_folder(folder, force=True, transcriber=self.fake)
        other = self.root / "out"
        for _ in range(2):
            self.assertEqual(transcribe.transcribe_folder(folder, output=other, force=True, transcriber=self.fake)["completed"], 2)
        self.assertEqual((folder / "two.txt").read_text(), "An existing transcript.")

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg is not installed")
    def test_interrupted_transcription_stops_cleanly(self):
        self.wav([(500, 9000)])

        def stop(*_, **__):
            raise KeyboardInterrupt
        result = transcribe.transcribe_folder(self.root, transcriber=stop)
        self.assertTrue(result["interrupted"])
        self.assertEqual([p.name for p in self.root.iterdir()], ["fixture.wav"])

    # -------------------------------------------------------------- speaking style

    def test_numpy_and_plain_python_agree(self):
        path = self.wav([(700, 0), (333, 12000), (600, 40), (1005, 3000), (900, 0)], channels=2)
        fast = audio.pcm_stats(path)
        with mock.patch.object(audio, "numpy", None):
            self.assertEqual(audio.pcm_stats(path), fast)
        with mock.patch.object(audio, "BLOCK_SECONDS", 1):  # Block boundaries do not change the result.
            self.assertEqual(audio.pcm_stats(path), fast)

    def test_measurements_and_estimates_are_separate_and_edges_are_not_pauses(self):
        path = self.wav([(2000, 0), (20000, 9000), (1000, 0), (20000, 9000), (3000, 0)])
        style = speaking_style(measure(path), ["um " + "word " * 79] + ["word " * 40], language="en")
        measured, estimated = style["measured"], style["estimated"]
        self.assertEqual((measured["pause_count"], measured["inner_quiet_ms"], measured["quiet_ms"]), (1, 1000, 6000))
        self.assertEqual(measured["pauses"], [[22000, 23000]])
        self.assertEqual((estimated["words"], estimated["wpm_speaking"], estimated["fillers"]["um"]), (120, 180.0, 1))
        self.assertLess(estimated["wpm_overall"], estimated["wpm_speaking"])
        self.assertEqual(style["flags"], [])
        self.assertFalse(set(measured) & set(estimated))
        for name in estimated:
            self.assertEqual(METRICS[name][0], "estimated")
        self.assertEqual(METRICS["pause_count"][0], "measured")

    def test_unreliable_recordings_are_flagged(self):
        noisy = measure(self.wav([(40000, 2000)]))
        flags = lambda lines, stats=noisy, language="en": speaking_style(stats, lines, language=language)["flags"]
        self.assertIn("noisy_background", flags(["word " * 100]))
        self.assertIn("transcript_repetition", flags(["word " * 100] + ["thank you"] * 9))
        self.assertIn("implausible_pace", flags(["word " * 900]))
        self.assertIn("short", flags(["hello"]))
        self.assertIn("no_words", flags([]))
        german = speaking_style(noisy, ["wort " * 100], language="de")
        self.assertIn("not_english", german["flags"])
        self.assertIsNone(german["estimated"]["fillers"])
        self.assertIn("silent", flags([], measure(self.wav([(40000, 0)]))))
        self.assertEqual(collapse_repeats(["a", "a", " ", "a", "b"]), (["a", "b"], 2))


if __name__ == "__main__":
    unittest.main()
