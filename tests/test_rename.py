"""The app was called Marco Polo Life Archive until December 2026. Archives made then must keep working."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
import os
import unittest

from conversation_archive import extract, themes, threads
from conversation_archive.db import FORMER_NAME, connect, data_folder, migrate
from conversation_archive.semantic import installed_model


class RenameTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.support = Path(temporary.name).resolve()
        self.current, self.former = self.support / "Conversation Archive", self.support / FORMER_NAME
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("CONVERSATION_ARCHIVE_DATA", None)

    def test_new_archives_use_the_new_folder(self):
        self.assertEqual(data_folder(self.support), self.current)
        self.former.mkdir()  # An empty leftover folder is not an archive.
        self.assertEqual(data_folder(self.support), self.current)

    def test_an_existing_archive_is_used_where_it_is(self):
        migrate(self.former / "archive.sqlite")
        before = (self.former / "archive.sqlite").read_bytes()
        self.current.mkdir()  # Logs or settings alone do not hide the archive.
        self.assertEqual(data_folder(self.support), self.former)
        self.assertEqual((self.former / "archive.sqlite").read_bytes(), before)

    def test_an_archive_in_the_new_folder_wins(self):
        for folder in (self.former, self.current):
            migrate(folder / "archive.sqlite")
        self.assertEqual(data_folder(self.support), self.current)

    def test_a_chosen_folder_wins(self):
        migrate(self.former / "archive.sqlite")
        os.environ["CONVERSATION_ARCHIVE_DATA"] = str(self.support / "demo")
        self.assertEqual(data_folder(self.support), self.support / "demo")

    def test_the_search_model_is_found_after_the_folder_is_renamed(self):
        migrate(self.former / "archive.sqlite")
        model = self.former / "models" / "potion"
        model.mkdir(parents=True)
        with closing(connect(self.former / "archive.sqlite")) as db, db:
            db.execute("INSERT INTO settings VALUES('semantic_model_path',?)", (str(model),))
            self.assertEqual(installed_model(db), str(model))
        self.former.rename(self.current)
        with closing(connect(self.current / "archive.sqlite")) as db:
            self.assertEqual(installed_model(db), str(self.current / "models" / "potion"))

    def test_prompts_are_unchanged(self):
        """The prompt identifies cached model responses: a changed word would make every archive be read again."""
        found = [sha256(module.SYSTEM_TEMPLATE.encode()).hexdigest()[:16] for module in (extract, themes)]
        self.assertEqual(found, ["0c11222484ecd15b", "5613a796527ba309"])

    def test_marco_polo_replies_are_still_recognized(self):
        self.assertTrue(threads.REPLY.search("I loved your last Marco Polo about the garden"))
        self.assertTrue(threads.REPLY.search("your previous polo"))


if __name__ == "__main__":
    unittest.main()
