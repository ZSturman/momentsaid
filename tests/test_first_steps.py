"""What someone meets in the first minutes: help, demo recordings, one-step import and errors that say what to do."""
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import shutil
import socket
import unittest

from conversation_archive import cli, make_demo, pipeline
from conversation_archive.db import connect

SPOKEN = "1\n00:00:00,000 --> 00:00:04,000\nI finally started the job at the museum in Millbrook.\n"


class FirstStepsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.db = self.root / "data/archive.sqlite"

    def run_cli(self, *words):
        out, err = StringIO(), StringIO()
        code = 0
        with patch("sys.argv", ["conversation-archive", *map(str, words)]), redirect_stdout(out), redirect_stderr(err):
            try:
                cli.main()
            except SystemExit as stop:
                code = stop.code or 0
        return code, out.getvalue(), err.getvalue()

    def export(self):
        source = self.root / "export/Jordan_M_1_of_1"
        source.mkdir(parents=True)
        (source / "2023-02-11_09-15-00_PST_Alex_R.srt").write_text(SPOKEN)
        return source

    def test_no_command_shows_the_first_steps(self):
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        for command in ("make-demo", "process", "serve --open"):
            self.assertIn(command, out)
        self.assertIn("conversation-archive ", self.run_cli("--version")[1])

    def test_process_registers_the_folder_the_first_time(self):
        source = self.export()
        with patch("conversation_archive.semantic.build_index", return_value={"indexed": 0}):
            code, _, err = self.run_cli("--db", self.db, "process", self.root / "export", "--no-model")
            self.assertEqual((code, "serve --open" in err), (0, True), err)
            with closing(connect(self.db)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM passage").fetchone()[0], 1)
            self.assertEqual(self.run_cli("--db", self.db, "process", "--no-model")[0], 0)
            shutil.copytree(source, self.root / "other/Jordan_M_1_of_1")
            code, _, err = self.run_cli("--db", self.db, "process", self.root / "other", "--no-model")
        self.assertEqual(code, 1)
        self.assertIn(str(self.root / "export"), err)

    def test_errors_say_what_to_do(self):
        (self.root / "empty").mkdir()
        self.assertIn("There is no folder at", self.run_cli("--db", self.db, "process", self.root / "nowhere")[2])
        self.assertIn("No .mp4 recordings", self.run_cli("--db", self.db, "process", self.root / "empty")[2])
        self.assertIn("conversation-archive process", self.run_cli("--db", self.db, "scan")[2])
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = busy.getsockname()[1]
            code, _, err = self.run_cli("--db", self.db, "serve", "--port", port)
        self.assertEqual(code, 1)
        self.assertIn(f"--port {port + 1}", err)

    def test_missing_ffmpeg_is_named_with_the_fix(self):
        with patch.dict("sys.modules", mlx_whisper=object()), patch("shutil.which", return_value=None):
            status = pipeline.transcriber_status()
        self.assertFalse(status["available"])
        self.assertIn("brew install ffmpeg", status["note"])
        with patch("shutil.which", side_effect=lambda tool: None if tool == "ffmpeg" else "/usr/bin/" + tool):
            code, _, err = self.run_cli("make-demo", self.root / "demo")
        self.assertEqual(code, 1)
        self.assertIn("brew install ffmpeg", err)
        self.assertFalse((self.root / "demo").exists())

    def test_the_demo_never_writes_into_a_folder_with_files(self):
        (self.root / "mine.txt").write_text("keep")
        with patch("shutil.which", return_value="/usr/bin/tool"), self.assertRaisesRegex(ValueError, "already has files"):
            make_demo.make_demo(self.root)

    def test_model_stages_are_skipped_when_the_model_is_not_installed(self):
        self.export()
        server = {"reachable": True, "model": "some/model", "model_available": False}
        with patch("conversation_archive.semantic.build_index", return_value={"indexed": 0}), \
                patch("conversation_archive.pipeline.model_server_status", return_value=server):
            code, _, err = self.run_cli("--db", self.db, "process", self.root / "export")
        self.assertEqual(code, 0, err)
        self.assertIn("some/model is not installed", err)


if __name__ == "__main__":
    unittest.main()
