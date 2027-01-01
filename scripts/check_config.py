#!/usr/bin/env python3
"""Validate a monitor configuration and report all bad rows together."""

import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
APP_DIRECTORY = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP_DIRECTORY))

from config_validation import (  # noqa: E402
    ConfigValidationError,
    load_config_file,
    restore_config_backup,
    save_config_file,
)


def terminal_text(message, stream):
    """Keep CLI diagnostics printable with Windows legacy console encodings."""
    encoding = getattr(stream, "encoding", None) or "utf-8"
    return str(message).encode(encoding, errors="backslashreplace").decode(encoding)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Validate all watchlist rows without making network requests."
    )
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=APP_DIRECTORY / "config.yaml",
        help="configuration file to check (default: hotwheels-monitor/config.yaml)",
    )
    parser.add_argument(
        "--migrate",
        action="store_true",
        help="atomically write the current versioned schema and retain a .bak",
    )
    parser.add_argument(
        "--restore-backup",
        action="store_true",
        help="explicitly restore a validated PATH.bak before checking",
    )
    args = parser.parse_args(argv)
    try:
        if args.restore_backup:
            restore_config_backup(args.path)
        config, migrated = load_config_file(args.path, with_metadata=True)
        if args.migrate:
            save_config_file(config, args.path)
            migrated = False
    except ConfigValidationError as error:
        print(terminal_text(f"ERROR: {error}", sys.stderr), file=sys.stderr)
        return 1
    if migrated:
        print(
            "WARNING: Configuration uses the legacy unversioned schema; "
            "run again with --migrate to upgrade it atomically."
        )
    print(terminal_text(f"OK: Configuration is valid: {args.path}", sys.stdout))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
