"""JSON-file persistence for CrashVault Phase 3."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .constants import DATA_FILENAME
from .errors import StorageError

_FORMAT_VERSION = 1


class Storage:
    """Load and atomically write the persistent key/value state in ``data.cv``.

    The JSON document is ``{"format_version": 1, "entries": {key: value}}``.
    """

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.data_path = self.database_path / DATA_FILENAME
        if not self.database_path.is_dir():
            raise StorageError(f"database directory does not exist: {self.database_path}")
        if not self.data_path.is_file():
            raise StorageError(f"database data file does not exist: {self.data_path}")

    def load(self) -> dict[str, str]:
        """Load and validate entries from ``data.cv``."""
        try:
            contents = self.data_path.read_text(encoding="utf-8")
        except OSError as error:
            raise StorageError(f"could not read database data: {error}") from error
        if not contents.strip():
            return {}
        try:
            document = json.loads(contents)
        except json.JSONDecodeError as error:
            raise StorageError(f"database data is corrupt: {error.msg}") from error
        return self._validate_document(document)

    def save(self, entries: dict[str, str]) -> None:
        """Atomically replace ``data.cv`` with the supplied key/value entries."""
        document = {"format_version": _FORMAT_VERSION, "entries": entries}
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.database_path, delete=False
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(encoded)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, self.data_path)
        except OSError as error:
            if temporary_path is not None:
                self._remove_temporary_file(temporary_path)
            raise StorageError(f"could not write database data: {error}") from error

    @staticmethod
    def _validate_document(document: object) -> dict[str, str]:
        if not isinstance(document, dict) or document.get("format_version") != _FORMAT_VERSION:
            raise StorageError("database data has an unsupported format.")
        entries = document.get("entries")
        if not isinstance(entries, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in entries.items()
        ):
            raise StorageError("database data contains invalid entries.")
        return dict(entries)

    @staticmethod
    def _remove_temporary_file(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
