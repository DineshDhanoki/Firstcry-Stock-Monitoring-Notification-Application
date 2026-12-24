"""Keep installed-requests checks isolated from legacy requests module stubs."""

import subprocess
import sys
import unittest
from pathlib import Path


class IsolatedRequestsTests(unittest.TestCase):
    def test_installed_requests_types(self):
        runner = Path(__file__).with_name("monitor_real_requests_runner.py")
        result = subprocess.run(
            [sys.executable, str(runner)], cwd=runner.parent.parent,
            capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("Ran 6 tests", result.stderr)


if __name__ == "__main__":
    unittest.main()
