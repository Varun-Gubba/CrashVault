"""Phase 6 single-process concurrency tests."""

import queue
import tempfile
import threading
import unittest
from pathlib import Path

from crashvault.cli import initialize_database
from crashvault.database import CrashVault
from crashvault.wal import WriteAheadLog


class ConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.database_path = Path(self.temporary_directory.name) / "database"
        initialize_database(str(self.database_path))

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def run_workers(self, workers: list[threading.Thread]) -> None:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=15)
        self.assertFalse(any(worker.is_alive() for worker in workers), "worker deadlocked")

    def test_concurrent_writers_keep_wal_valid(self) -> None:
        database = CrashVault(self.database_path)
        errors: queue.Queue[BaseException] = queue.Queue()

        def writer(worker_id: int) -> None:
            try:
                for index in range(20):
                    database.set(f"worker:{worker_id}:{index}", str(index))
            except BaseException as error:
                errors.put(error)

        workers = [threading.Thread(target=writer, args=(index,)) for index in range(8)]
        self.run_workers(workers)
        self.assertTrue(errors.empty())
        self.assertEqual(len(database.keys()), 160)
        self.assertEqual(len(WriteAheadLog(self.database_path).records()), 160)

    def test_concurrent_overwrites_and_gets_are_consistent(self) -> None:
        database = CrashVault(self.database_path)
        database.set("shared", "initial")
        errors: queue.Queue[BaseException] = queue.Queue()
        values = {f"value:{worker}:{index}" for worker in range(6) for index in range(20)}
        values.add("initial")

        def writer(worker_id: int) -> None:
            try:
                for index in range(20):
                    database.set("shared", f"value:{worker_id}:{index}")
            except BaseException as error:
                errors.put(error)

        def reader() -> None:
            try:
                for _ in range(150):
                    self.assertIn(database.get("shared"), values)
            except BaseException as error:
                errors.put(error)

        workers = [threading.Thread(target=writer, args=(index,)) for index in range(6)]
        workers.extend(threading.Thread(target=reader) for _ in range(4))
        self.run_workers(workers)
        self.assertTrue(errors.empty())
        self.assertIn(database.get("shared"), values)

    def test_concurrent_gets_return_complete_values(self) -> None:
        database = CrashVault(self.database_path)
        for index in range(20):
            database.set(f"key:{index}", f"value:{index}")
        errors: queue.Queue[BaseException] = queue.Queue()

        def reader() -> None:
            try:
                for _ in range(100):
                    for index in range(20):
                        self.assertEqual(database.get(f"key:{index}"), f"value:{index}")
            except BaseException as error:
                errors.put(error)

        self.run_workers([threading.Thread(target=reader) for _ in range(8)])
        self.assertTrue(errors.empty())

    def test_concurrent_set_and_delete_do_not_corrupt_state_or_wal(self) -> None:
        database = CrashVault(self.database_path)
        database.set("shared", "initial")
        errors: queue.Queue[BaseException] = queue.Queue()

        def setter() -> None:
            try:
                for index in range(30):
                    database.set("shared", str(index))
            except BaseException as error:
                errors.put(error)

        def deleter() -> None:
            try:
                for _ in range(30):
                    database.delete("shared")
            except BaseException as error:
                errors.put(error)

        workers = [threading.Thread(target=setter) for _ in range(3)]
        workers.extend(threading.Thread(target=deleter) for _ in range(3))
        self.run_workers(workers)
        self.assertTrue(errors.empty())
        records = WriteAheadLog(self.database_path).records()
        self.assertTrue(records)
        self.assertEqual(records[-1].key, "shared")
        reopened = CrashVault(self.database_path)
        self.assertEqual(reopened.exists("shared"), database.exists("shared"))
        if database.exists("shared"):
            self.assertIn(database.get("shared"), {str(index) for index in range(30)})
            self.assertEqual(reopened.get("shared"), database.get("shared"))

    def test_in_memory_stress_has_no_deadlocks_or_unexpected_errors(self) -> None:
        database = CrashVault()
        errors: queue.Queue[BaseException] = queue.Queue()

        def worker(worker_id: int) -> None:
            key = f"worker:{worker_id}"
            try:
                for index in range(1_000):
                    value = str(index)
                    database.set(key, value)
                    if database.get(key) != value:
                        raise AssertionError("thread read a partial mutation")
            except BaseException as error:
                errors.put(error)

        workers = [threading.Thread(target=worker, args=(index,)) for index in range(20)]
        self.run_workers(workers)
        self.assertTrue(errors.empty())
        self.assertEqual(len(database.keys("worker:")), 20)
