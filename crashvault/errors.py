"""CrashVault exception hierarchy."""


class CrashVaultError(Exception):
    """Base exception for expected CrashVault errors."""


class CommandNotImplementedError(CrashVaultError):
    """Raised by CLI commands reserved for a later development phase."""


class InvalidKeyError(CrashVaultError):
    """Raised when a key is not a non-empty string."""


class KeyNotFoundError(CrashVaultError):
    """Raised when a requested key does not exist."""


class InvalidValueError(CrashVaultError):
    """Raised when a value is not a string."""


class StorageError(CrashVaultError):
    """Raised when persistent database storage cannot be read or written."""


class CommittedStorageError(StorageError):
    """Raised when a WAL-committed change could not update ``data.cv``."""


class SnapshotError(StorageError):
    """Raised when a snapshot cannot be created or decoded."""


class WALError(StorageError):
    """Raised when the write-ahead log cannot be written or opened."""


class WALCorruptionError(WALError):
    """Raised when a WAL record cannot be decoded safely."""
