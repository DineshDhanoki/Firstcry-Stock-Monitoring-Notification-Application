#!/usr/bin/env python3
"""Exercise the documented local setup in an isolated, local clone.

The example watchlist is intentionally empty. A CI monitor run must report that
no products were checked rather than contact FirstCry or notification providers.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
REPO_NAME = "Firstcry-Stock-Monitoring-Notification-Application"
QUICKSTART = (ROOT / "README.md").read_text(encoding="utf-8").split(
    "## 🚀 Five-minute local setup", 1
)[1].split("\n---", 1)[0]
BASH_BLOCKS = "\n".join(re.findall(r"```bash\n(.*?)\n```", QUICKSTART, re.DOTALL))
POWERSHELL_BLOCKS = "\n".join(re.findall(r"```powershell\n(.*?)\n```", QUICKSTART, re.DOTALL))
DOCUMENTED_COMMANDS = (
    f"git clone https://github.com/DineshDhanoki/{REPO_NAME}.git",
    f"cd {REPO_NAME}/hotwheels-monitor",
    "python3 -m venv .venv",
    "source .venv/bin/activate",
    "python -m pip install --require-hashes -r requirements.txt",
    "cp env.example .env",
    "cp config.example.yaml config.yaml",
    "python ../scripts/check_config.py config.yaml",
    "python monitor.py --test",
    "python monitor.py --ci",
    "python monitor.py",
)
WINDOWS_COMMANDS = (
    "py -m venv .venv",
    r".venv\Scripts\Activate.ps1",
    "Copy-Item env.example .env",
)


def run(*args, cwd, env=None):
    result = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(
            f"Quickstart step failed: {' '.join(str(arg) for arg in args)}\n"
            f"exit={result.returncode}\n{result.stdout}{result.stderr}"
        )
    return result


def main():
    bash_lines = BASH_BLOCKS.splitlines()
    previous = -1
    for command in DOCUMENTED_COMMANDS:
        if command not in bash_lines:
            raise RuntimeError(f"README quickstart command changed or disappeared: {command}")
        position = bash_lines.index(command)
        if position <= previous:
            raise RuntimeError(f"README quickstart command is out of order: {command}")
        previous = position
    for command in WINDOWS_COMMANDS:
        if command not in POWERSHELL_BLOCKS.splitlines():
            raise RuntimeError(f"README Windows quickstart command changed or disappeared: {command}")

    with tempfile.TemporaryDirectory(prefix="firstcry-quickstart-") as temporary:
        clone = Path(temporary) / REPO_NAME
        run("git", "clone", "--quiet", "--local", str(ROOT), str(clone), cwd=temporary)
        app = clone / "hotwheels-monitor"
        run(sys.executable, "-m", "venv", ".venv", cwd=app)
        python = app / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(str(python), "-m", "pip", "install", "--require-hashes", "-r", "requirements.txt", cwd=app)
        shutil.copyfile(app / "env.example", app / ".env")
        shutil.copyfile(app / "config.example.yaml", app / "config.yaml")
        run(str(python), "../scripts/check_config.py", "config.yaml", cwd=app)
        # Reproduce Windows' legacy console encoding on every CI platform.
        run(
            str(python), "../scripts/check_config.py", "config.yaml", cwd=app,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        )

        # No live product or provider calls: an empty watchlist must fail health
        # explicitly. This still proves the documented monitor path runs.
        safe_env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": temporary,
            "PYTHONIOENCODING": "utf-8",
        }
        for key in ("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE"):
            if key in os.environ:
                safe_env[key] = os.environ[key]
        monitor = subprocess.run(
            [str(python), "monitor.py", "--ci"], cwd=app, env=safe_env,
            text=True, capture_output=True, check=False,
        )
        output = monitor.stdout + monitor.stderr
        if monitor.returncode != 3 or "No products configured" not in output:
            raise RuntimeError(
                "Quickstart monitor did not report the expected empty-watchlist health failure:\n"
                f"exit={monitor.returncode}\n{output}"
            )
    print("README quickstart paths, locked install, config check, and safe monitor invocation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
