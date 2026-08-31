"""Phase 7 snapshot baseline tests."""

import queue
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from crashvault.cli import initialize_database
from crashvault.database import CrashVault
from crashvault.errors import SnapshotError
from crashvault.snapshot import SnapshotStore
from crashvault.wal import WriteAheadLog

HEADER = struct.Struct(">4sBBI")


class SnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.database_path = Path(self.temporary_directory.name) / "database"
        initialize_database(str(self.database_path))

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_empty_database_snapshot_is_loadable(self) -> None:
        snapshot = CrashVault(self.database_path).snapshot()
        self.assertEqual(snapshot.state, {})
        self.assertEqual(snapshot.wal_offset, 0)
        self.assertEqual(SnapshotStore(self.database_path).load(), snapshot)

    def test_snapshot_preserves_many_unicode_and_special_values(self) -> None:
        database = CrashVault(self.database_path)
        for index in range(20):
            database.set(f"key:{index}", f"value:{index} @#$%")
        database.set("greeting:こんにちは", "Hello, world!")
        snapshot = database.snapshot()
        self.assertEqual(snapshot.state["greeting:こんにちは"], "Hello, world!")
        self.assertEqual(len(snapshot.state), 21)
        self.assertTrue(WriteAheadLog(self.database_path).is_record_boundary(snapshot.wal_offset))

    def test_recovery_uses_snapshot_and_replays_only_later_records(self) -> None:
        database = CrashVault(self.database_path)
        database.set("A", "1")
        database.set("B", "2")
        snapshot = database.snapshot()
        database.set("C", "3")
        database.delete("A")

        reopened = CrashVault(self.database_path)
        self.assertTrue(reopened.recovery_report.snapshot_used)
        self.assertEqual(reopened.recovery_report.records_replayed, 2)
        self.assertEqual(snapshot.state, {"A": "1", "B": "2"})
        self.assertFalse(reopened.exists("A"))
        self.assertEqual(reopened.get("B"), "2")
        self.assertEqual(reopened.get("C"), "3")

    def test_no_snapshot_falls_back_to_full_wal_replay(self) -> None:
        wal = WriteAheadLog(self.database_path)
        wal.append_set("A", "1")
        wal.append_set("B", "2")
        reopened = CrashVault(self.database_path)
        self.assertFalse(reopened.recovery_report.snapshot_used)
        self.assertEqual(reopened.recovery_report.records_replayed, 2)
        self.assertEqual(reopened.keys(), ["A", "B"])

    def test_corrupt_or_truncated_snapshot_falls_back_safely(self) -> None:
        database = CrashVault(self.database_path)
        database.set("A", "1")
        database.snapshot()
        WriteAheadLog(self.database_path).append_set("B", "2")
        snapshot_path = self.database_path / "snapshot.cv"
        for contents in (b"not json", b'{"magic":"CVSN"'):
            snapshot_path.write_bytes(contents)
            reopened = CrashVault(self.database_path)
            self.assertFalse(reopened.recovery_report.snapshot_used)
            self.assertEqual(reopened.get("A"), "1")
            self.assertEqual(reopened.get("B"), "2")

    def test_snapshot_write_failure_preserves_existing_snapshot_and_wal(self) -> None:
        database = CrashVault(self.database_path)
        database.set("A", "1")
        original = database.snapshot()
        original_wal = (self.database_path / "wal.cv").read_bytes()
        with patch.object(database._snapshots, "save", side_effect=SnapshotError("disk full")):
            with self.assertRaisesRegex(SnapshotError, "disk full"):
                database.snapshot()
        self.assertEqual(SnapshotStore(self.database_path).load(), original)
        self.assertEqual((self.database_path / "wal.cv").read_bytes(), original_wal)

    def test_interrupted_snapshot_replace_preserves_previous_snapshot(self) -> None:
        database = CrashVault(self.database_path)
        database.set("A", "1")
        original = database.snapshot()
        database.set("B", "2")
        with patch("crashvault.snapshot.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(SnapshotError, "replace failed"):
                database.snapshot()
        self.assertEqual(SnapshotStore(self.database_path).load(), original)
        self.assertEqual(CrashVault(self.database_path).get("B"), "2")

    def test_concurrent_mutations_and_snapshots_remain_consistent(self) -> None:
        database = CrashVault(self.database_path)
        errors: queue.Queue[BaseException] = queue.Queue()

        def writer(worker_id: int) -> None:
            try:
                for index in range(15):
                    database.set(f"worker:{worker_id}:{index}", str(index))
            except BaseException as error:
                errors.put(error)

        def snapshotter() -> None:
            try:
                for _ in range(8):
                    snapshot = database.snapshot()
                    if not WriteAheadLog(self.database_path).is_record_boundary(snapshot.wal_offset):
                        raise AssertionError("snapshot offset is not a WAL boundary")
            except BaseException as error:
                errors.put(error)

        workers = [threading.Thread(target=writer, args=(index,)) for index in range(4)]
        workers.append(threading.Thread(target=snapshotter))
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=15)
        self.assertFalse(any(worker.is_alive() for worker in workers), "worker deadlocked")
        self.assertTrue(errors.empty())
        reopened = CrashVault(self.database_path)
        self.assertEqual(len(reopened.keys("worker:")), 60)

    def test_snapshot_baseline_replays_later_v2_records_after_v1_history(self) -> None:
        key = b"legacy"
        value = b"one"
        payload = struct.pack(">II", len(key), len(value)) + key + value
        (self.database_path / "wal.cv").write_bytes(
            HEADER.pack(b"CVWL", 1, 1, len(payload)) + payload
        )
        database = CrashVault(self.database_path)
        self.assertEqual(database.get("legacy"), "one")
        database.snapshot()
        database.set("modern", "two")
        reopened = CrashVault(self.database_path)
        self.assertTrue(reopened.recovery_report.snapshot_used)
        self.assertEqual(reopened.recovery_report.records_replayed, 1)
        self.assertEqual(reopened.get("legacy"), "one")
        self.assertEqual(reopened.get("modern"), "two")
