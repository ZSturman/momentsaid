"""The check that keeps private archive content out of commits. The people here are invented."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

CHECK = Path(__file__).parents[1] / "ops/hooks/check.py"


@unittest.skipUnless(CHECK.exists(), "not part of the package")
class PrivateContentTests(unittest.TestCase):
    def setUp(self):
        spec = spec_from_file_location("check", CHECK)
        self.check = module_from_spec(spec)
        spec.loader.exec_module(self.check)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "participants.json").write_text(json.dumps({"owner": "Alex R", "people": [
            {"label": "Alex R", "name": "Alex", "aliases": ["lex"]}, {"label": "Riley S"}]}))
        self.check.DATA = [Path(folder.name)]

    def found(self, path, text):
        return list(self.check.problems(path, text.encode(), self.check.names()))

    def test_first_names_and_nicknames_are_found_in_any_case(self):
        self.assertEqual(self.check.names(), ["Alex", "Alex R", "Riley", "Riley S", "lex"])
        for text in ("stop words: with would alex riley think", "Riley_S_1_of_2", "ask Lex"):
            self.assertTrue(self.found("src/words.py", text), text)
        self.assertEqual(self.found("src/words.py", "a flexible lexicon, reflex"), [])
        self.assertEqual(self.found("LICENSE", "Copyright (c) Alex R"), [])

    def test_private_files_and_pictures_are_refused(self):
        for path in ("a.mp4", "Added/x.py", "docs/private/notes.md", "x.sqlite", "participants.json", "talk.txt"):
            self.assertTrue(self.found(path, "x"), path)
        picture = b"\x89PNG\r\n\x1a\n\xff\xfe"
        self.assertEqual(list(self.check.problems("docs/images/search.png", picture, [])), [])
        self.assertTrue(list(self.check.problems("docs/other.png", picture, [])))

    def test_addresses_and_home_folders_are_refused(self):
        self.assertTrue(self.found("a.md", "write to someone" + "@" + "gmail.com"))
        self.assertTrue(self.found("a.md", "/Users" + "/someone/Movies"))
        self.assertEqual(self.found("a.md", "1+someone@users.noreply.github.com"), [])


if __name__ == "__main__":
    unittest.main()
