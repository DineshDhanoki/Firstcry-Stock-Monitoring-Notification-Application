"""Prove that every shipped Python entry point imports after runtime install."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
APPLICATION_DIRECTORY = REPOSITORY_ROOT / "hotwheels-monitor"
EXCLUDED_MODULES: set[str] = set()


def application_modules() -> list[str]:
    return sorted(
        path.stem
        for path in APPLICATION_DIRECTORY.glob("*.py")
        if path.stem not in EXCLUDED_MODULES
    )


def main() -> int:
    sys.path.insert(0, str(APPLICATION_DIRECTORY))
    failures: list[tuple[str, Exception]] = []

    for module_name in application_modules():
        try:
            importlib.import_module(module_name)
        except Exception as error:  # noqa: BLE001 - report every import failure
            failures.append((module_name, error))
            print(f"FAIL {module_name}: {type(error).__name__}: {error}")
        else:
            print(f"OK   {module_name}")

    if failures:
        print(f"\n{len(failures)} runtime module(s) failed to import.")
        return 1

    print(f"\nImported all {len(application_modules())} runtime modules successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
