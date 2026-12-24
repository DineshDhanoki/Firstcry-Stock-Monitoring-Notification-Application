"""Atomic local watchlist transactions with optimistic revision checks."""

import copy
import hashlib
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from config_validation import parse_config_bytes, save_config_file


class WatchlistConflictError(RuntimeError):
    """The caller attempted to write an obsolete watchlist revision."""


class WatchlistLockTimeout(RuntimeError):
    """The local watchlist lock could not be acquired before its deadline."""


@dataclass(frozen=True)
class WatchlistSnapshot:
    config: dict
    revision: str


_THREAD_LOCKS = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock(path):
    resolved = str(Path(path).resolve())
    with _THREAD_LOCKS_GUARD:
        return _THREAD_LOCKS.setdefault(resolved, threading.Lock())


def _revision(raw):
    return hashlib.sha256(raw).hexdigest()


def _lock_file(handle, deadline):
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows fallback
        import msvcrt

        while True:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return "windows"
            except OSError:
                if time.monotonic() >= deadline:
                    raise WatchlistLockTimeout("Timed out waiting for watchlist lock")
                time.sleep(0.01)

    while True:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return "posix"
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise WatchlistLockTimeout("Timed out waiting for watchlist lock")
            time.sleep(0.01)


def _unlock_file(handle, platform):
    if platform == "posix":
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    else:  # pragma: no cover - Windows fallback
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


class LocalWatchlistStore:
    """Serialize local read-modify-write operations across threads/processes."""

    def __init__(self, path, lock_timeout=5):
        self.path = Path(path)
        self.lock_path = self.path.with_name(f".{self.path.name}.lock")
        self.lock_timeout = lock_timeout
        self._thread_lock = _thread_lock(self.lock_path)

    def read(self):
        raw = self.path.read_bytes()
        config, _migrated = parse_config_bytes(raw)
        return WatchlistSnapshot(config, _revision(raw))

    def apply_if_revision(self, expected_revision, operation):
        """Run a short local operation only while the config revision matches.

        This uses the same cross-process lock as update(), so a cooperating
        writer cannot change the config between the check and the operation.
        """
        with self._locked():
            snapshot = self.read()
            if snapshot.revision != expected_revision:
                return False, snapshot.revision
            return bool(operation()), snapshot.revision

    @contextmanager
    def _locked(self):
        deadline = time.monotonic() + self.lock_timeout
        remaining = max(0, deadline - time.monotonic())
        if not self._thread_lock.acquire(timeout=remaining):
            raise WatchlistLockTimeout("Timed out waiting for in-process watchlist lock")
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(descriptor, "r+b", closefd=True) as handle:
                if os.fstat(handle.fileno()).st_size == 0:
                    handle.write(b"0")
                    handle.flush()
                platform = _lock_file(handle, deadline)
                try:
                    yield
                finally:
                    _unlock_file(handle, platform)
        finally:
            self._thread_lock.release()

    def update(self, mutator, *, expected_revision=None):
        """Atomically apply ``mutator(config)`` and return snapshot plus result."""
        with self._locked():
            current = self.read()
            if (
                expected_revision is not None
                and current.revision != expected_revision
            ):
                raise WatchlistConflictError(
                    "Watchlist changed since it was read; reload and retry"
                )
            candidate = copy.deepcopy(current.config)
            result = mutator(candidate)
            if candidate == current.config:
                return current, result
            save_config_file(candidate, self.path)
            return self.read(), result
