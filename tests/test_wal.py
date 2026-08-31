"""Write-ahead-log format and integrity tests."""

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from crashvault.cli import initialize_database
from crashvault.database import CrashVault
from crashvault.errors import CommittedStorageError, StorageError, WALError, WALCorruptionError
from crashvault.wal import Operation, WriteAheadLog

HEADER = struct.Struct(">4sBBI")
DIGEST_SIZE = hashlib.sha256().digest_size


class WriteAheadLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.database_path = Path(self.temporary_directory.name) / "database"
        initialize_database(str(self.database_path))

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def read_records(self):
        wal = WriteAheadLog(self.database_path)
        try:
            return wal.records()
        finally:
            wal.close()

    def test_set_creates_a_decodable_wal_record(self) -> None:
        database = CrashVault(self.database_path)
        database.set("user:1", "Alice")
        database.close()
        records = self.read_records()
        self.assertEqual(records[0].operation, Operation.SET)
        self.assertEqual(records[0].key, "user:1")
        self.assertEqual(records[0].value, "Alice")

    def test_new_set_uses_v2_header_and_checksum(self) -> None:
        database = CrashVault(self.database_path)
        database.set("user:1", "Alice")
        record = (self.database_path / "wal.cv").read_bytes()
        magic, version, operation, payload_size = HEADER.unpack_from(record)
        payload = record[HEADER.size : HEADER.size + payload_size]
        digest = record[HEADER.size + payload_size :]
        self.assertEqual((magic, version, operation), (b"CVWL", 2, Operation.SET))
        self.assertEqual(len(digest), DIGEST_SIZE)
        self.assertEqual(digest, hashlib.sha256(record[: HEADER.size] + payload).digest())

    def test_delete_creates_a_decodable_wal_record(self) -> None:
        database = CrashVault(self.database_path)
        database.set("user:1", "Alice")
        database.delete("user:1")
        database.close()
        record = self.read_records()[-1]
        self.assertEqual(record.operation, Operation.DELETE)
        self.assertEqual(record.key, "user:1")
        self.assertIsNone(record.value)

    def test_new_delete_uses_v2_checksum(self) -> None:
        database = CrashVault(self.database_path)
        database.set("user:1", "Alice")
        database.delete("user:1")
        records = (self.database_path / "wal.cv").read_bytes()
        first_payload_size = HEADER.unpack_from(records)[3]
        delete_offset = HEADER.size + first_payload_size + DIGEST_SIZE
        _, version, operation, payload_size = HEADER.unpack_from(records, delete_offset)
        delete_end = delete_offset + HEADER.size + payload_size
        self.assertEqual((version, operation), (2, Operation.DELETE))
        self.assertEqual(
            records[delete_end : delete_end + DIGEST_SIZE],
            hashlib.sha256(records[delete_offset:delete_end]).digest(),
        )

    def test_multiple_operations_create_multiple_records_after_reopen(self) -> None:
        database = CrashVault(self.database_path)
        database.set("one", "1")
        database.set("two", "2")
        database.delete("one")
        database.close()
        self.assertEqual(len(self.read_records()), 3)

    def test_empty_wal_has_no_records(self) -> None:
        self.assertEqual(self.read_records(), [])

    def test_truncated_wal_is_detected(self) -> None:
        wal_path = self.database_path / "wal.cv"
        wal_path.write_bytes(b"CVWL\x01")
        with self.assertRaisesRegex(WALCorruptionError, "incomplete record header"):
            self.read_records()

    def test_v1_record_remains_readable(self) -> None:
        key = b"legacy"
        value = b"value"
        payload = struct.pack(">II", len(key), len(value)) + key + value
        (self.database_path / "wal.cv").write_bytes(
            HEADER.pack(b"CVWL", 1, Operation.SET, len(payload)) + payload
        )
        self.assertEqual(CrashVault(self.database_path).get("legacy"), "value")

    def test_wal_fsync_is_called_for_v2_append(self) -> None:
        wal = WriteAheadLog(self.database_path)
        with patch("crashvault.wal.os.fsync") as fsync:
            wal.append_set("user:1", "Alice")
        fsync.assert_called_once()

    def test_wal_failure_does_not_update_memory_or_storage(self) -> None:
        database = CrashVault(self.database_path)
        with patch.object(database._wal, "append_set", side_effect=WALError("disk full")):
            with self.assertRaisesRegex(WALError, "disk full"):
                database.set("user:1", "Alice")
        self.assertFalse(database.exists("user:1"))
        database.close()
        self.assertFalse(CrashVault(self.database_path).exists("user:1"))

    def test_storage_failure_after_wal_commit_recovers_after_reopen(self) -> None:
        database = CrashVault(self.database_path)
        with patch.object(database._storage, "save", side_effect=StorageError("disk full")):
            with self.assertRaisesRegex(CommittedStorageError, "committed to WAL"):
                database.set("user:1", "Alice")
        self.assertTrue(database.exists("user:1"))
        self.assertEqual(CrashVault(self.database_path).get("user:1"), "Alice")
