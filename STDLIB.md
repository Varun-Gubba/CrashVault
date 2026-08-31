# Standard Library Dependencies

CrashVault uses only the Python standard library.

| Problem | Typical third-party solution | CrashVault standard-library solution |
| --- | --- | --- |
| CLI | Click/Typer | `argparse` |
| Testing | pytest | `unittest` |
| File paths | path utilities | `pathlib` |
| Temporary test storage | test fixtures | `tempfile` |
| Binary encoding | serializer library | `struct` for deterministic WAL records |
| Locking | filelock | `threading` (planned) |
| Logging | loguru | `logging` (planned) |
| Durable file writes | database driver | `os.fsync` and `os.replace` |
| Crash recovery | database recovery engine | `pathlib`, `struct`, and ordered WAL replay |
| WAL integrity | checksum library | `hashlib.sha256` record checksums and `hmac.compare_digest` |
| Thread safety | synchronization library | `threading.RLock` around one database instance |
| Snapshot writing | checkpoint library | `json`, `os.fsync`, and `os.replace` |

Runtime dependencies: 0.

Development-only dependencies: 0.
