"""Phase 3 persistent storage tests."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from crashvault.cli import initialize_database
from crashvault.database import CrashVault
from crashvault.errors import StorageError


class PersistentStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.database_path = Path(self.temporary_directory.name) / "database"
        initialize_database(str(self.database_path))

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def reopen(self) -> CrashVault:
        return CrashVault(self.database_path)

    def test_set_then_reopen_then_get(self) -> None:
        CrashVault(self.database_path).set("user:1", "Alice")
        self.assertEqual(self.reopen().get("user:1"), "Alice")

    def test_multiple_keys_and_overwrite_survive_reopening(self) -> None:
        database = CrashVault(self.database_path)
        database.set("one", "1")
        database.set("two", "2")
        database.set("one", "updated")
        reopened = self.reopen()
        self.assertEqual(reopened.get("one"), "updated")
        self.assertEqual(reopened.get("two"), "2")

    def test_delete_and_exists_survive_reopening(self) -> None:
        database = CrashVault(self.database_path)
        database.set("remove", "value")
        database.set("keep", "value")
        self.assertTrue(database.delete("remove"))
        reopened = self.reopen()
        self.assertFalse(reopened.exists("remove"))
        self.assertTrue(reopened.exists("keep"))

    def test_keys_and_prefix_keys_survive_reopening(self) -> None:
        database = CrashVault(self.database_path)
        database.set("user:1", "Alice")
        database.set("user:2", "Bob")
        database.set("team:1", "Core")
        reopened = self.reopen()
        self.assertEqual(reopened.keys(), ["team:1", "user:1", "user:2"])
        self.assertEqual(reopened.keys("user:"), ["user:1", "user:2"])

    def test_empty_database_and_empty_value_can_be_opened(self) -> None:
        self.assertEqual(self.reopen().keys(), [])
        CrashVault(self.database_path).set("empty", "")
        self.assertEqual(self.reopen().get("empty"), "")

    def test_unicode_and_special_characters_survive_reopening(self) -> None:
        key = "greeting:こんにちは"
        value = "Hello, world! @#$%"
        CrashVault(self.database_path).set(key, value)
        self.assertEqual(self.reopen().get(key), value)

    def test_database_directories_are_isolated(self) -> None:
        other_path = Path(self.temporary_directory.name) / "other"
        initialize_database(str(other_path))
        CrashVault(self.database_path).set("key", "first")
        CrashVault(other_path).set("key", "second")
        self.assertEqual(self.reopen().get("key"), "first")
        self.assertEqual(CrashVault(other_path).get("key"), "second")

    def test_missing_database_path_is_a_clear_error(self) -> None:
        with self.assertRaisesRegex(StorageError, "database directory does not exist"):
            CrashVault(self.database_path / "missing")

    def test_cli_persists_across_separate_processes(self) -> None:
        subprocess.run(
            [sys.executable, "-m", "crashvault", "set", str(self.database_path), "user:1", "Alice"],
            check=True,
            capture_output=True,
            text=True,
        )
        result = subprocess.run(
            [sys.executable, "-m", "crashvault", "get", str(self.database_path), "user:1"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.stdout, "Alice\n")
