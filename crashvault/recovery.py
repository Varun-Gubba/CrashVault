"""Replay validated WAL records onto a loaded CrashVault data state."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import SnapshotError
from .snapshot import SnapshotStore
from .wal import Operation, WriteAheadLog


@dataclass(frozen=True)
class RecoveryReport:
    """Facts about one deterministic WAL recovery pass."""

    records_scanned: int
    records_replayed: int
    incomplete_final_record: bool
    state_changed: bool
    snapshot_used: bool


def recover_from_wal(
    entries: dict[str, str], wal: WriteAheadLog, snapshots: SnapshotStore | None = None
) -> RecoveryReport:
    """Replay valid WAL records in order, mutating and returning ``entries``."""
    before_recovery = dict(entries)
    start_offset = 0
    snapshot_used = False
    if snapshots is not None:
        try:
            snapshot = snapshots.load()
        except SnapshotError:
            snapshot = None
        if snapshot is not None and wal.is_record_boundary(snapshot.wal_offset):
            entries.clear()
            entries.update(snapshot.state)
            start_offset = snapshot.wal_offset
            snapshot_used = True
    result = wal.recoverable_records(start_offset=start_offset)
    if result.incomplete_final_record:
        wal.discard_incomplete_tail(result.valid_bytes)
    for record in result.records:
        if record.operation is Operation.SET:
            entries[record.key] = record.value  # SET records always include a value.
        elif record.operation is Operation.DELETE:
            entries.pop(record.key, None)
    return RecoveryReport(
        records_scanned=len(result.records),
        records_replayed=len(result.records),
        incomplete_final_record=result.incomplete_final_record,
        state_changed=entries != before_recovery,
        snapshot_used=snapshot_used,
    )
