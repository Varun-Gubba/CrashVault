"""Atomic snapshot storage for CrashVault recovery baselines."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .constants import SNAPSHOT_FILENAME
from .errors import SnapshotError

_MAGIC = "CVSN"
_VERSION = 1


@dataclass(frozen=True)
class Snapshot:
    """A validated database-state baseline at a WAL record boundary."""

    state: dict[str, str]
    wal_offset: int


class SnapshotStore:
    """Read and atomically replace a database's ``snapshot.cv`` file."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.path = self.database_path / SNAPSHOT_FILENAME
        self.temporary_path = self.database_path / "snapshot.tmp"
        if not self.database_path.is_dir():
            raise SnapshotError(f"database directory does not exist: {self.database_path}")

    def save(self, state: dict[str, str], wal_offset: int) -> Snapshot:
        """Atomically persist a state copy and its exclusive WAL replay offset."""
        snapshot = Snapshot(dict(state), wal_offset)
        document = {
            "magic": _MAGIC,
            "state": snapshot.state,
            "version": _VERSION,
            "wal_offset": snapshot.wal_offset,
        }
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with self.temporary_path.open("w", encoding="utf-8") as temporary_file:
                temporary_file.write(encoded)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(self.temporary_path, self.path)
        except OSError as error:
            raise SnapshotError(f"could not write snapshot: {error}") from error
        return snapshot

    def load(self) -> Snapshot | None:
        """Return a validated snapshot, or ``None`` when no snapshot exists yet."""
        if not self.path.exists():
            return None
        try:
            contents = self.path.read_text(encoding="utf-8")
        except OSError as error:
            raise SnapshotError(f"could not read snapshot: {error}") from error
        if not contents.strip():
            return None
        try:
            document = json.loads(contents)
        except json.JSONDecodeError as error:
            raise SnapshotError(f"snapshot is corrupt: {error.msg}") from error
        return self._validate_document(document)

    @staticmethod
    def _validate_document(document: object) -> Snapshot:
        if not isinstance(document, dict) or document.get("magic") != _MAGIC:
            raise SnapshotError("snapshot has an invalid magic value.")
        if document.get("version") != _VERSION:
            raise SnapshotError("snapshot has an unsupported version.")
        offset = document.get("wal_offset")
        state = document.get("state")
        if not isinstance(offset, int) or offset < 0:
            raise SnapshotError("snapshot has an invalid WAL offset.")
        if not isinstance(state, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in state.items()
        ):
            raise SnapshotError("snapshot contains invalid state.")
        return Snapshot(dict(state), offset)
