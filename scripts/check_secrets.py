#!/usr/bin/env python3
"""Fail when tracked or staged files contain common credential material.

This is a small repository-local safety net, not a replacement for provider-side
secret scanning. It intentionally checks the credentials used by this project
plus a few common high-impact token formats.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


MAX_FILE_BYTES = 2 * 1024 * 1024

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Telegram bot token", re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b")),
    ("Twilio Account SID", re.compile(r"\bAC[0-9a-fA-F]{32}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
)

SENSITIVE_ASSIGNMENT = re.compile(
    r"(?im)^\s*(?:export\s+)?"
    r"(TELEGRAM_BOT_TOKEN|SMTP_PASSWORD|TWILIO_AUTH_TOKEN|TWILIO_ACCOUNT_SID|GITHUB_TOKEN)"
    r"\s*[:=]\s*['\"]?([^\s'\"#]+)"
)

PLACEHOLDER_MARKERS = (
    "your_",
    "example",
    "placeholder",
    "changeme",
    "replace_me",
    "dummy",
    "test_",
    "${",
    "<",
)


def is_forbidden_env_path(path: str) -> bool:
    """Return True for real dotenv files while allowing committed examples."""
    name = Path(path).name.lower()
    if name in {".env.example", "env.example"}:
        return False
    return name == ".env" or name.startswith(".env.")


def is_placeholder(value: str) -> bool:
    normalized = value.strip().lower()
    return not normalized or any(marker in normalized for marker in PLACEHOLDER_MARKERS)


def scan_text(path: str, text: str) -> list[str]:
    findings: list[str] = []
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            findings.append(f"{path}: possible {label}")

    for match in SENSITIVE_ASSIGNMENT.finditer(text):
        variable, value = match.groups()
        if not is_placeholder(value):
            findings.append(f"{path}: {variable} has a non-placeholder value")

    return findings


def git_lines(*args: str) -> list[str]:
    result = subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def tracked_files() -> list[str]:
    return git_lines("ls-files")


def staged_files() -> list[str]:
    return git_lines("diff", "--cached", "--name-only", "--diff-filter=ACMR")


def read_worktree_file(path: str) -> str | None:
    try:
        data = Path(path).read_bytes()
    except (FileNotFoundError, OSError):
        return None
    if len(data) > MAX_FILE_BYTES or b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def read_staged_file(path: str) -> str | None:
    result = subprocess.run(
        ["git", "show", f":{path}"],
        check=False,
        capture_output=True,
    )
    if result.returncode != 0 or len(result.stdout) > MAX_FILE_BYTES or b"\0" in result.stdout:
        return None
    return result.stdout.decode("utf-8", errors="replace")


def scan(paths: list[str], *, staged: bool) -> list[str]:
    findings: list[str] = []
    reader = read_staged_file if staged else read_worktree_file
    for path in sorted(set(paths)):
        if is_forbidden_env_path(path):
            findings.append(f"{path}: dotenv credential file must not be committed")
            continue
        text = reader(path)
        if text is not None:
            findings.extend(scan_text(path, text))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Check repository files for likely secrets")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--tracked", action="store_true", help="scan all tracked files (default)")
    scope.add_argument("--staged", action="store_true", help="scan the staged Git index")
    args = parser.parse_args()

    use_staged = args.staged
    paths = staged_files() if use_staged else tracked_files()
    findings = scan(paths, staged=use_staged)
    if findings:
        print("Secret scan failed:", file=sys.stderr)
        for finding in findings:
            print(f"- {finding}", file=sys.stderr)
        print("Remove the credential from Git and rotate it if it was real.", file=sys.stderr)
        return 1

    label = "staged" if use_staged else "tracked"
    print(f"Secret scan passed ({len(paths)} {label} files checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
