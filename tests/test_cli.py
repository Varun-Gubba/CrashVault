"""CLI tests."""

import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from crashvault.cli import main
from crashvault.constants import DATA_FILENAME, SNAPSHOT_FILENAME, WAL_FILENAME


class CliTests(unittest.TestCase):
    def test_init_creates_database_files(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary_directory:
            path = Path(temporary_directory) / "demo"
            with redirect_stdout(StringIO()):
                result = main(["init", str(path)])

            self.assertEqual(result, 0)
            self.assertTrue(path.is_dir())
            for filename in (DATA_FILENAME, WAL_FILENAME, SNAPSHOT_FILENAME):
                self.assertTrue((path / filename).is_file())

    def test_future_command_returns_human_readable_error(self) -> None:
        stderr = StringIO()
        with redirect_stderr(stderr):
            result = main(["stats"])

        self.assertEqual(result, 1)
        self.assertIn("planned for a later implementation phase", stderr.getvalue())
