"""Binary write-ahead log encoding and durable append support."""

from __future__ import annotations

import hashlib
import hmac
import os
import struct
import threading
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

from .constants import WAL_FILENAME
from .errors import WALCorruptionError, WALError

_MAGIC = b"CVWL"
_VERSION_V1 = 1
_VERSION_V2 = 2
_HEADER = struct.Struct(">4sBBI")
_LENGTH = struct.Struct(">I")
_SHA256_DIGEST_SIZE = hashlib.sha256().digest_size


class Operation(IntEnum):
    """Operations recorded in the write-ahead log."""

    SET = 1
    DELETE = 2


@dataclass(frozen=True)
class WALRecord:
    """A decoded WAL operation."""

    operation: Operation
    key: str
    value: str | None = None


@dataclass(frozen=True)
class WALReadResult:
    """Records read from a WAL, plus interrupted-final-record status."""

    records: list[WALRecord]
    incomplete_final_record: bool
    valid_bytes: int
    record_end_offsets: tuple[int, ...]


class WriteAheadLog:
    """Append durable operation records to a database's ``wal.cv`` file.

    Version 1 records contain a big-endian header and payload. Version 2 adds a
    SHA-256 digest over the serialized header and payload. New appends use v2;
    the reader supports both versions. SET payloads are ``I key length``,
    ``I value length``, key UTF-8 bytes, then value UTF-8 bytes. DELETE payloads
    omit the value length and value bytes.
    """

    def __init__(self, database_path: str | Path) -> None:
        self._lock = threading.RLock()
        path = Path(database_path)
        self.path = path / WAL_FILENAME
        if not path.is_dir():
            raise WALError(f"database directory does not exist: {path}")
        if not self.path.is_file():
            raise WALError(f"database WAL file does not exist: {self.path}")

    def append_set(self, key: str, value: str) -> None:
        """Durably append a SET operation."""
        key_bytes = key.encode("utf-8")
        value_bytes = value.encode("utf-8")
        payload = _LENGTH.pack(len(key_bytes)) + _LENGTH.pack(len(value_bytes))
        self._append(Operation.SET, payload + key_bytes + value_bytes)

    def append_delete(self, key: str) -> None:
        """Durably append a DELETE operation."""
        key_bytes = key.encode("utf-8")
        self._append(Operation.DELETE, _LENGTH.pack(len(key_bytes)) + key_bytes)

    def records(self) -> list[WALRecord]:
        """Read and validate every complete WAL record without replaying it."""
        with self._lock:
            return self._read_records(allow_incomplete_final=False).records

    def recoverable_records(self, start_offset: int = 0) -> WALReadResult:
        """Read valid records while safely ignoring an incomplete final record."""
        with self._lock:
            return self._read_records(allow_incomplete_final=True, start_offset=start_offset)

    def current_offset(self) -> int:
        """Return the exclusive byte offset after the last WAL record."""
        with self._lock:
            try:
                return self.path.stat().st_size
            except OSError as error:
                raise WALError(f"could not read WAL size: {error}") from error

    def is_record_boundary(self, offset: int) -> bool:
        """Return whether ``offset`` is the beginning of a record or WAL end."""
        with self._lock:
            if not isinstance(offset, int) or offset < 0:
                return False
            result = self._read_records(allow_incomplete_final=True, start_offset=0)
            return offset == 0 or offset in result.record_end_offsets

    def discard_incomplete_tail(self, valid_bytes: int) -> None:
        """Remove only an interrupted final record after it has been detected."""
        with self._lock:
            try:
                with self.path.open("r+b") as wal_file:
                    wal_file.truncate(valid_bytes)
                    wal_file.flush()
                    os.fsync(wal_file.fileno())
            except OSError as error:
                raise WALError(f"could not repair incomplete WAL tail: {error}") from error

    def _read_records(self, allow_incomplete_final: bool, start_offset: int = 0) -> WALReadResult:
        try:
            data = self.path.read_bytes()
        except OSError as error:
            raise WALError(f"could not read WAL: {error}") from error
        if start_offset < 0 or start_offset > len(data):
            raise WALCorruptionError("WAL start offset is outside the file.")
        records: list[WALRecord] = []
        record_end_offsets: list[int] = []
        offset = start_offset
        while offset < len(data):
            record_offset = offset
            if len(data) - offset < _HEADER.size:
                if allow_incomplete_final:
                    return WALReadResult(
                        records, incomplete_final_record=True, valid_bytes=record_offset,
                        record_end_offsets=tuple(record_end_offsets),
                    )
                raise WALCorruptionError("WAL ends with an incomplete record header.")
            magic, version, operation_value, payload_size = _HEADER.unpack_from(data, offset)
            offset += _HEADER.size
            if magic != _MAGIC:
                raise WALCorruptionError("WAL record has an invalid magic value.")
            if version not in (_VERSION_V1, _VERSION_V2):
                raise WALCorruptionError("WAL record has an unsupported version.")
            try:
                operation = Operation(operation_value)
            except ValueError as error:
                raise WALCorruptionError("WAL record has an unknown operation.") from error
            digest_size = _SHA256_DIGEST_SIZE if version == _VERSION_V2 else 0
            if len(data) - offset < payload_size + digest_size:
                if allow_incomplete_final:
                    return WALReadResult(
                        records, incomplete_final_record=True, valid_bytes=record_offset,
                        record_end_offsets=tuple(record_end_offsets),
                    )
                raise WALCorruptionError("WAL ends with an incomplete record payload.")
            payload = data[offset : offset + payload_size]
            offset += payload_size
            if version == _VERSION_V2:
                digest = data[offset : offset + _SHA256_DIGEST_SIZE]
                offset += _SHA256_DIGEST_SIZE
                expected_digest = hashlib.sha256(
                    data[record_offset : record_offset + _HEADER.size] + payload
                ).digest()
                if not hmac.compare_digest(digest, expected_digest):
                    raise WALCorruptionError("WAL record checksum does not match.")
            records.append(self._decode_payload(operation, payload))
            record_end_offsets.append(offset)
        return WALReadResult(
            records, incomplete_final_record=False, valid_bytes=len(data),
            record_end_offsets=tuple(record_end_offsets),
        )

    def close(self) -> None:
        """Release WAL resources.

        Appends use a short-lived file handle, so there is nothing to close.
        The method keeps the database lifecycle API explicit for future phases.
        """

    def _append(self, operation: Operation, payload: bytes) -> None:
        header = _HEADER.pack(_MAGIC, _VERSION_V2, operation, len(payload))
        digest = hashlib.sha256(header + payload).digest()
        record = header + payload + digest
        with self._lock:
            try:
                with self.path.open("ab") as wal_file:
                    wal_file.write(record)
                    wal_file.flush()
                    os.fsync(wal_file.fileno())
            except OSError as error:
                raise WALError(f"could not durably append WAL record: {error}") from error

    @staticmethod
    def _decode_payload(operation: Operation, payload: bytes) -> WALRecord:
        try:
            key_size = _LENGTH.unpack_from(payload)[0]
            if operation is Operation.SET:
                value_size = _LENGTH.unpack_from(payload, _LENGTH.size)[0]
                start = _LENGTH.size * 2
                if len(payload) != start + key_size + value_size:
                    raise ValueError
                key = payload[start : start + key_size].decode("utf-8")
                value = payload[start + key_size :].decode("utf-8")
                return WALRecord(operation, key, value)
            start = _LENGTH.size
            if len(payload) != start + key_size:
                raise ValueError
            key = payload[start:].decode("utf-8")
            return WALRecord(operation, key)
        except (UnicodeDecodeError, ValueError, struct.error) as error:
            raise WALCorruptionError("WAL record has an invalid payload.") from error
