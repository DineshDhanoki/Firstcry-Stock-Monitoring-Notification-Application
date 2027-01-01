"""Application entry points must not depend on the caller's working directory."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "hotwheels-monitor"


class EntrypointPathTests(unittest.TestCase):
    def test_monitor_and_bot_use_app_local_config_state_and_env(self):
        code = (
            "from pathlib import Path\n"
            "import monitor, telegram_bot\n"
            "for module in (monitor, telegram_bot):\n"
            "    app = Path(module.__file__).resolve().parent\n"
            "    assert Path(module.CONFIG_FILE) == app / 'config.yaml'\n"
            "    assert Path(module.STATE_FILE) == app / 'state.json'\n"
            "assert isinstance(monitor.load_yaml(), dict)\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "config.yaml").write_text("invalid: cwd decoy\n", encoding="utf-8")
            environment = {**os.environ, "PYTHONPATH": str(APP)}
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=directory, env=environment,
                text=True, capture_output=True, check=False,
            )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
