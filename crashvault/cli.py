"""Command-line interface for CrashVault."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .constants import (
    DATA_FILENAME,
    EXIT_GENERAL_ERROR,
    EXIT_SUCCESS,
    SNAPSHOT_FILENAME,
    WAL_FILENAME,
)
from .database import CrashVault
from .errors import CommandNotImplementedError, CrashVaultError


def build_parser() -> argparse.ArgumentParser:
    """Build the Phase 1 command-line parser."""
    parser = argparse.ArgumentParser(
        prog="crashvault",
        description="CrashVault: a zero-dependency embedded key-value store.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init_parser = commands.add_parser("init", help="Create a database directory.")
    init_parser.add_argument("path", help="Directory that will contain database files.")

    set_parser = commands.add_parser("set", help="Store a key/value pair.")
    set_parser.add_argument("database", help="Initialized database directory.")
    set_parser.add_argument("key")
    set_parser.add_argument("value")
    set_parser.add_argument("--ttl", type=float, help="Expiration time in seconds.")

    for name, help_text in (
        ("get", "Read a value by key."),
        ("delete", "Delete a key."),
        ("exists", "Check whether a key exists."),
    ):
        command_parser = commands.add_parser(name, help=help_text)
        command_parser.add_argument("database", help="Initialized database directory.")
        command_parser.add_argument("key")

    keys_parser = commands.add_parser("keys", help="List keys, optionally by prefix.")
    keys_parser.add_argument("database", help="Initialized database directory.")
    keys_parser.add_argument("prefix", nargs="?", help="Optional key prefix.")
    commands.add_parser("stats", help="Show database statistics.")
    snapshot_parser = commands.add_parser("snapshot", help="Create a database snapshot.")
    snapshot_parser.add_argument("database", help="Initialized database directory.")
    recover_parser = commands.add_parser("recover", help="Recover data from the write-ahead log.")
    recover_parser.add_argument("database", help="Initialized database directory.")
    return parser


def initialize_database(path: str) -> None:
    """Create the directory and empty database files for a new database."""
    database_path = Path(path)
    if database_path.exists() and not database_path.is_dir():
        raise ValueError(f"database path is not a directory: {database_path}")
    database_path.mkdir(parents=True, exist_ok=True)
    for filename in (DATA_FILENAME, WAL_FILENAME, SNAPSHOT_FILENAME):
        (database_path / filename).touch(exist_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CrashVault CLI and return a documented exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            initialize_database(args.path)
            print(f"Initialized CrashVault database at {Path(args.path)}")
            return EXIT_SUCCESS
        if args.command == "set":
            if args.ttl is not None:
                raise CommandNotImplementedError("TTL support is planned for Phase 8.")
            CrashVault(args.database).set(args.key, args.value)
            print("OK")
            return EXIT_SUCCESS
        if args.command == "get":
            print(CrashVault(args.database).get(args.key))
            return EXIT_SUCCESS
        if args.command == "delete":
            print(str(CrashVault(args.database).delete(args.key)).lower())
            return EXIT_SUCCESS
        if args.command == "exists":
            print(str(CrashVault(args.database).exists(args.key)).lower())
            return EXIT_SUCCESS
        if args.command == "keys":
            print("\n".join(CrashVault(args.database).keys(args.prefix)))
            return EXIT_SUCCESS
        if args.command == "snapshot":
            snapshot = CrashVault(args.database).snapshot()
            print("Snapshot complete.")
            print(f"Keys: {len(snapshot.state)}")
            print(f"WAL offset: {snapshot.wal_offset}")
            return EXIT_SUCCESS
        if args.command == "recover":
            database = CrashVault(args.database)
            report = database.recovery_report
            print("Recovery complete.")
            print(f"WAL records scanned: {report.records_scanned}")
            print(f"Records replayed: {report.records_replayed}")
            print(
                "Incomplete final record: "
                f"{1 if report.incomplete_final_record else 0}"
            )
            return EXIT_SUCCESS
        raise CommandNotImplementedError(
            f"'{args.command}' is planned for a later implementation phase."
        )
    except (CrashVaultError, OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return EXIT_GENERAL_ERROR
