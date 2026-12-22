"""Crash-resistant local file replacement with a last-known-good backup."""

import os
from pathlib import Path
import tempfile


def backup_path(path):
    path = Path(path)
    return path.with_name(f"{path.name}.bak")


def _write_temporary(directory, prefix, data):
    descriptor, temporary = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return Path(temporary)


def _fsync_directory(directory):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_write_bytes(path, data, *, preserve_previous=True):
    """Replace ``path`` atomically and optionally retain its previous bytes."""
    if not isinstance(data, bytes):
        raise TypeError("atomic_write_bytes requires bytes")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _write_temporary(path.parent, f".{path.name}.", data)
    backup_temporary = None
    try:
        if preserve_previous and path.exists():
            previous = path.read_bytes()
            backup = backup_path(path)
            backup_temporary = _write_temporary(
                path.parent, f".{backup.name}.", previous
            )
            os.replace(backup_temporary, backup)
            backup_temporary = None
            _fsync_directory(path.parent)
        os.replace(temporary, path)
        temporary = None
        _fsync_directory(path.parent)
    finally:
        for candidate in (temporary, backup_temporary):
            if candidate is not None:
                try:
                    Path(candidate).unlink()
                except FileNotFoundError:
                    pass
