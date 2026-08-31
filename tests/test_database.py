"""Phase 2 in-memory database tests."""
import unittest
from crashvault.database import CrashVault
from crashvault.errors import InvalidKeyError, KeyNotFoundError
class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = CrashVault()

    def test_set_and_get(self) -> None:
        self.database.set("user:1", "Alice")
        self.assertEqual(self.database.get("user:1"), "Alice")

    def test_missing_get_raises_clear_error(self) -> None:
        with self.assertRaisesRegex(KeyNotFoundError, "key 'missing' does not exist"):
            self.database.get("missing")

    def test_set_overwrites_existing_value(self) -> None:
        self.database.set("color", "red")
        self.database.set("color", "blue")
        self.assertEqual(self.database.get("color"), "blue")

    def test_delete_returns_true_for_existing_key(self) -> None:
        self.database.set("user:1", "Alice")
        self.assertTrue(self.database.delete("user:1"))
        self.assertFalse(self.database.exists("user:1"))

    def test_delete_returns_false_for_missing_key(self) -> None:
        self.assertFalse(self.database.delete("missing"))

    def test_exists_for_present_and_absent_keys(self) -> None:
        self.database.set("present", "yes")
        self.assertTrue(self.database.exists("present"))
        self.assertFalse(self.database.exists("absent"))

    def test_keys_returns_all_keys_sorted(self) -> None:
        self.database.set("zebra", "1")
        self.database.set("apple", "2")
        self.assertEqual(self.database.keys(), ["apple", "zebra"])

    def test_keys_filters_by_prefix(self) -> None:
        self.database.set("user:1", "Alice")
        self.database.set("user:2", "Bob")
        self.database.set("team:1", "Core")
        self.assertEqual(self.database.keys("user:"), ["user:1", "user:2"])

    def test_empty_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidKeyError, "non-empty"):
            self.database.set("", "value")

    def test_empty_value_is_valid(self) -> None:
        self.database.set("empty", "")
        self.assertEqual(self.database.get("empty"), "")

    def test_unicode_and_special_characters(self) -> None:
        self.database.set("greeting:こんにちは", "Hello, world! @#$%")
        self.assertEqual(
            self.database.get("greeting:こんにちは"), "Hello, world! @#$%"
        )

    def test_multiple_keys_are_independent(self) -> None:
        for index in range(10):
            self.database.set(f"key:{index}", str(index))
        self.assertEqual(self.database.get("key:7"), "7")
        self.assertEqual(len(self.database.keys()), 10)
