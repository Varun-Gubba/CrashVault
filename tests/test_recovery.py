"""Phase 5 crash recovery tests."""

import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from crashvault.cli import initialize_database
from crashvault.database import CrashVault
from crashvault.errors import WALCorruptionError
from crashvault.wal import WriteAheadLog

HEADER = struct.Struct(">4sBBI")
LENGTH = struct.Struct(">I")


class RecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.database_path = Path(self.temporary_directory.name) / "database"
        initialize_database(str(self.database_path))

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def append_set(self, key: str, value: str) -> None:
        wal = WriteAheadLog(self.database_path)
        wal.append_set(key, value)
        wal.close()

    def append_delete(self, key: str) -> None:
        wal = WriteAheadLog(self.database_path)
        wal.append_delete(key)
        wal.close()

    def test_empty_wal_recovery(self) -> None:
        database = CrashVault(self.database_path)
        self.assertEqual(database.keys(), [])
        self.assertEqual(database.recovery_report.records_replayed, 0)

    def test_single_set_and_unicode_data_replay(self) -> None:
        self.append_set("greeting:こんにちは", "Hello, world! @#$%")
        database = CrashVault(self.database_path)
        self.assertEqual(database.get("greeting:こんにちは"), "Hello, world! @#$%")
        self.assertEqual(database.recovery_report.records_replayed, 1)

    def test_operations_replay_in_order_with_overwrite_and_delete(self) -> None:
        self.append_set("A", "10")
        self.append_set("B", "20")
        self.append_set("A", "30")
        self.append_delete("B")
        database = CrashVault(self.database_path)
        self.assertEqual(database.get("A"), "30")
        self.assertFalse(database.exists("B"))

    def test_multiple_deletes_are_idempotent(self) -> None:
        self.append_set("A", "10")
        self.append_delete("A")
        self.append_delete("A")
        self.assertFalse(CrashVault(self.database_path).exists("A"))

    def test_recovery_adds_wal_operations_missing_from_data_file(self) -> None:
        CrashVault(self.database_path).set("user:1", "Alice")
        self.append_set("user:2", "Bob")
        recovered = CrashVault(self.database_path)
        self.assertEqual(recovered.get("user:1"), "Alice")
        self.assertEqual(recovered.get("user:2"), "Bob")

    def test_truncated_final_record_is_ignored(self) -> None:
        self.append_set("complete", "yes")
        with (self.database_path / "wal.cv").open("ab") as wal_file:
            wal_file.write(b"CVWL\x01")
        database = CrashVault(self.database_path)
        self.assertEqual(database.get("complete"), "yes")
        self.assertTrue(database.recovery_report.incomplete_final_record)
        database.set("after-recovery", "works")
        self.assertEqual(CrashVault(self.database_path).get("after-recovery"), "works")

    def test_malformed_wal_is_rejected(self) -> None:
        (self.database_path / "wal.cv").write_bytes(b"BADC\x01\x01\x00\x00\x00\x00")
        with self.assertRaisesRegex(WALCorruptionError, "invalid magic"):
            CrashVault(self.database_path)

    def test_invalid_operation_and_payload_are_rejected(self) -> None:
        (self.database_path / "wal.cv").write_bytes(b"CVWL\x01\x63\x00\x00\x00\x00")
        with self.assertRaisesRegex(WALCorruptionError, "unknown operation"):
            CrashVault(self.database_path)
        (self.database_path / "wal.cv").write_bytes(b"CVWL\x01\x01\x00\x00\x00\x04ABCD")
        with self.assertRaisesRegex(WALCorruptionError, "invalid payload"):
            CrashVault(self.database_path)

    def test_invalid_version_is_rejected(self) -> None:
        (self.database_path / "wal.cv").write_bytes(HEADER.pack(b"CVWL", 3, 1, 0))
        with self.assertRaisesRegex(WALCorruptionError, "unsupported version"):
            CrashVault(self.database_path)

    def test_invalid_utf8_payload_is_rejected(self) -> None:
        payload = LENGTH.pack(1) + LENGTH.pack(1) + b"\xffa"
        (self.database_path / "wal.cv").write_bytes(
            HEADER.pack(b"CVWL", 1, 1, len(payload)) + payload
        )
        with self.assertRaisesRegex(WALCorruptionError, "invalid payload"):
            CrashVault(self.database_path)

    def test_oversized_declared_payload_is_not_a_complete_record(self) -> None:
        (self.database_path / "wal.cv").write_bytes(HEADER.pack(b"CVWL", 1, 1, 0xFFFFFFFF))
        wal = WriteAheadLog(self.database_path)
        with self.assertRaisesRegex(WALCorruptionError, "incomplete record payload"):
            wal.records()

    def test_corruption_in_the_middle_of_wal_is_rejected(self) -> None:
        self.append_set("before", "1")
        with (self.database_path / "wal.cv").open("ab") as wal_file:
            wal_file.write(HEADER.pack(b"BADC", 1, 1, 0))
        self.append_set("after", "2")
        with self.assertRaisesRegex(WALCorruptionError, "invalid magic"):
            CrashVault(self.database_path)

    def test_valid_structure_tampering_is_not_detected_without_checksum(self) -> None:
        self.append_set("key", "value")
        wal_path = self.database_path / "wal.cv"
        tampered = bytearray(wal_path.read_bytes())
        tampered[-1] = ord("X")
        wal_path.write_bytes(tampered)
        with self.assertRaisesRegex(WALCorruptionError, "checksum does not match"):
            CrashVault(self.database_path)

    def test_corrupted_v2_header_and_checksum_are_rejected(self) -> None:
        self.append_set("key", "value")
        wal_path = self.database_path / "wal.cv"
        original = wal_path.read_bytes()
        for offset, mask in ((5, 3), (-1, 1)):
            tampered = bytearray(original)
            tampered[offset] ^= mask
            wal_path.write_bytes(tampered)
            with self.assertRaisesRegex(WALCorruptionError, "checksum does not match"):
                CrashVault(self.database_path)

    def test_truncated_final_v2_payload_and_checksum_are_repaired(self) -> None:
        self.append_set("complete", "yes")
        complete = (self.database_path / "wal.cv").read_bytes()
        self.append_set("incomplete", "value")
        wal_path = self.database_path / "wal.cv"
        full = wal_path.read_bytes()
        for truncate_to in (len(complete) + 12, len(full) - 10):
            wal_path.write_bytes(full[:truncate_to])
            recovered = CrashVault(self.database_path)
            self.assertEqual(recovered.get("complete"), "yes")
            self.assertFalse(recovered.exists("incomplete"))
            self.assertTrue(recovered.recovery_report.incomplete_final_record)
            wal_path.write_bytes(full)

    def test_v2_checksum_mismatch_in_middle_stops_recovery(self) -> None:
        self.append_set("before", "1")
        first_size = len((self.database_path / "wal.cv").read_bytes())
        self.append_set("after", "2")
        wal_path = self.database_path / "wal.cv"
        tampered = bytearray(wal_path.read_bytes())
        tampered[first_size - 1] ^= 1
        wal_path.write_bytes(tampered)
        with self.assertRaisesRegex(WALCorruptionError, "checksum does not match"):
            CrashVault(self.database_path)

    def test_restart_is_idempotent_and_database_remains_writable(self) -> None:
        self.append_set("A", "10")
        self.assertEqual(CrashVault(self.database_path).get("A"), "10")
        reopened = CrashVault(self.database_path)
        self.assertEqual(reopened.get("A"), "10")
        reopened.set("B", "20")
        self.assertEqual(CrashVault(self.database_path).get("B"), "20")

    def test_subprocess_crash_after_wal_fsync_recovers_value(self) -> None:
        crash_script = (
            "import os; from crashvault.database import CrashVault; "
            f"db = CrashVault({str(self.database_path)!r}); "
            "db._save = lambda: os._exit(17); db.set('crashed', 'value')"
        )
        result = subprocess.run(
            [sys.executable, "-c", crash_script], cwd=Path.cwd(), capture_output=True
        )
        self.assertEqual(result.returncode, 17)
        recovered = CrashVault(self.database_path)
        self.assertEqual(recovered.get("crashed"), "value")
