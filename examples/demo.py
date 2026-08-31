"""Phase 1 CrashVault CLI setup demonstration."""

from pathlib import Path
from tempfile import TemporaryDirectory

from crashvault.cli import main


with TemporaryDirectory() as directory:
    main(["init", str(Path(directory) / "demo-db")])
