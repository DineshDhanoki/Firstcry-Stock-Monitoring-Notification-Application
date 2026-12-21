#!/usr/bin/env python3
"""Validate a monitor configuration and report all bad rows together."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
APP_DIRECTORY = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP_DIRECTORY))

from config_validation import ConfigValidationError, validate_config  # noqa: E402


def load_config(path):
    text = path.read_text(encoding="utf-8")
    try:
        import yaml
    except ImportError:
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise RuntimeError(
                "PyYAML is required to check non-JSON YAML files. Install requirements first."
            ) from error
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise RuntimeError(f"YAML syntax error: {error}") from error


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
    args = parser.parse_args(argv)
    try:
        validate_config(load_config(args.path))
    except (OSError, RuntimeError, ConfigValidationError) as error:
        print(f"❌ {error}", file=sys.stderr)
        return 1
    print(f"✅ Configuration is valid: {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
