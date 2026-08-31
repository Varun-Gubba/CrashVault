"""CrashVault's public key-value database API."""

from __future__ import annotations

import threading
from pathlib import Path

from .errors import (
    CommittedStorageError,
    InvalidKeyError,
    InvalidValueError,
    KeyNotFoundError,
    StorageError,
)
from .recovery import RecoveryReport, recover_from_wal
from .snapshot import Snapshot, SnapshotStore
from .storage import Storage
from .wal import WriteAheadLog


class CrashVault:
    """A key-value database, optionally backed by a persistent directory."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self._storage = Storage(path) if path is not None else None
        self._wal = WriteAheadLog(path) if path is not None else None
        self._snapshots = SnapshotStore(path) if path is not None else None
        self._entries: dict[str, str] = self._storage.load() if self._storage else {}
        self.recovery_report = self.recover()

    def set(self, key: str, value: str) -> None:
        """Store ``value`` under ``key``, replacing an existing value."""
        with self._lock:
            self._validate_key(key)
            self._validate_value(value)
            self._append_set(key, value)
            self._entries[key] = value
            self._persist_committed_change()

    def get(self, key: str) -> str:
        """Return the value for ``key`` or raise ``KeyNotFoundError``."""
        with self._lock:
            self._validate_key(key)
            try:
                return self._entries[key]
            except KeyError as error:
                raise KeyNotFoundError(f"key '{key}' does not exist.") from error

    def delete(self, key: str) -> bool:
        """Delete ``key`` and return whether it existed."""
        with self._lock:
            self._validate_key(key)
            if key not in self._entries:
                return False
            self._append_delete(key)
            del self._entries[key]
            self._persist_committed_change()
            return True

    def exists(self, key: str) -> bool:
        """Return whether ``key`` exists."""
        with self._lock:
            self._validate_key(key)
            return key in self._entries

    def keys(self, prefix: str | None = None) -> list[str]:
        """Return stored keys, optionally filtered by a string prefix."""
        with self._lock:
            if prefix is not None and not isinstance(prefix, str):
                raise InvalidKeyError("key prefix must be a string.")
            return sorted(
                key for key in self._entries if prefix is None or key.startswith(prefix)
            )

    @staticmethod
    def _validate_key(key: str) -> None:
        if not isinstance(key, str) or not key:
            raise InvalidKeyError("key must be a non-empty string.")

    @staticmethod
    def _validate_value(value: str) -> None:
        if not isinstance(value, str):
            raise InvalidValueError("value must be a string.")

    def _save(self) -> None:
        if self._storage is not None:
            self._storage.save(self._entries)

    def _persist_committed_change(self) -> None:
        """Persist a WAL-committed change or report that recovery is required."""
        try:
            self._save()
        except StorageError as error:
            raise CommittedStorageError(
                "operation was committed to WAL, but data storage failed; "
                "reopening the database will recover it."
            ) from error

    def close(self) -> None:
        """Close persistent resources held by this database."""
        with self._lock:
            if self._wal is not None:
                self._wal.close()

    def recover(self) -> RecoveryReport:
        """Replay valid WAL records and persist a recovered state when needed."""
        with self._lock:
            if self._wal is None:
                return RecoveryReport(0, 0, False, False, False)
            report = recover_from_wal(self._entries, self._wal, self._snapshots)
            if report.state_changed:
                self._save()
            return report

    def snapshot(self) -> Snapshot:
        """Atomically capture state with the exclusive WAL replay offset."""
        with self._lock:
            if self._wal is None or self._snapshots is None:
                raise SnapshotError("snapshots require a persistent database.")
            state = dict(self._entries)
            return self._snapshots.save(state, self._wal.current_offset())

    def _append_set(self, key: str, value: str) -> None:
        if self._wal is not None:
            self._wal.append_set(key, value)

    def _append_delete(self, key: str) -> None:
        if self._wal is not None:
            self._wal.append_delete(key)
