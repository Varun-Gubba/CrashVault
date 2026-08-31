# CrashVault

CrashVault is a zero-dependency embedded key-value store for Python 3. It is
being built incrementally for a hackathon, with write-ahead-log recovery as its
central reliability feature.

## Current Status

CrashVault provides persistent key-value storage, write-ahead logging, and WAL
recovery. `data.cv` contains a deterministic UTF-8 JSON document and is safely
replaced after each mutation.

## Run

```bash
python -m crashvault --help
```

Create a database directory:

```bash
python -m crashvault init ./data
python -m crashvault set ./data user:1 Alice
python -m crashvault get ./data user:1
```

`data.cv` is a structured JSON document containing a format version and the
stored key/value entries. It is written to a temporary file, flushed and
fsynced, then replaced atomically. This reduces the risk of a partial data file
from an interrupted write.

## Write-Ahead Log

Each persistent `set` and successful `delete` first appends a binary operation
record to `wal.cv`, flushes it, and calls `os.fsync`. Only then does CrashVault
change memory and write `data.cv`. WAL records use a big-endian `struct` header
with a magic value, format version, operation code, and payload length; the
payload stores UTF-8 key and value bytes with explicit lengths.

An API operation is committed when its WAL `fsync()` succeeds and the method
can proceed. If `data.cv` fails after that point, the method raises a clear
storage-degraded error: the operation remains in `wal.cv` and reopening the
database recovers it. A caller must not treat that error as an aborted write.

## Crash Recovery

On opening a persistent database, CrashVault loads `data.cv` and then replays
valid WAL records in order. A successful API call requires that its WAL append
was flushed and `fsync()` returned successfully. After an unclean process or
machine crash, the on-disk WAL cannot prove whether the prior process observed
the return from `fsync()`: recovery therefore replays structurally complete
records found on disk. This small ambiguity is a limitation of the current
single-record format, not a claim that every complete record was confirmed by
the prior process.

If the final WAL record is incomplete, as can happen when a process stops
during a write, the preceding complete records are applied and the incomplete
bytes are discarded before later WAL writes. A malformed complete record is
rejected with an error rather than guessed at. WAL records have structural
validation but no checksum, so valid-looking payload tampering is not detected.

Recovery replays the whole WAL, so repeated restarts are safe: `SET` overwrites
the same key and `DELETE` remains absent. WAL checkpointing and truncation are
not implemented yet, so the log continues to grow.

## WAL Integrity

CrashVault reads legacy WAL v1 records with structural validation. New WAL v2
records add a SHA-256 digest over the complete serialized header and payload,
which detects accidental corruption or unverified modification before replay.
SHA-256 here does not encrypt data or authenticate an attacker who can rewrite
both a record and its digest.

An incomplete final v2 record, including a partial digest, is treated as an
interrupted write and can be tail-repaired. A complete v2 record with a digest
mismatch is corruption: recovery fails and does not replay that record or later
ones. Older CrashVault releases that only understand v1 cannot read WAL files
after v2 records have been appended.

## Thread Safety

A single `CrashVault` instance is safe to use from multiple threads. It uses a
re-entrant lock to serialize each public operation. A writer holds that lock
across WAL append, flush, `fsync`, in-memory update, and `data.cv` persistence;
readers therefore see either the state before a mutation or the state after it
finishes. This guarantee does not provide multi-process locking or coordinate
separate `CrashVault` instances that open the same directory.

## Snapshots

A snapshot is a versioned, deterministic JSON file containing a complete state
copy and the exclusive WAL byte offset immediately after the records represented
by that state. Snapshot creation runs under the database lock and writes
`snapshot.tmp`, flushes and fsyncs it, then atomically replaces `snapshot.cv`.

On startup, CrashVault uses a valid snapshot only when its stored offset is a
WAL record boundary, then replays records after that offset. A missing, corrupt,
truncated, or invalid snapshot is ignored and recovery falls back to `data.cv`
plus the complete WAL. `wal.cv` is never truncated or compacted by snapshots.

## Planned Architecture

```text
Application -> CrashVault API -> WAL (fsync) -> in-memory index -> data files
                                      |
                                  restart recovery
```

## Exit Codes

`0` success; `1` general error; `2` invalid arguments; `3` database error;
`4` recovery error; `5` locking error.

## License

See `LICENSE`.
