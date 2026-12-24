"""Run installed-parser tests separately from test_catalog_search's module stubs."""

import subprocess
import sys
import unittest
from pathlib import Path


class IsolatedRealBeautifulSoupTests(unittest.TestCase):
    def test_real_beautifulsoup_fixtures(self):
        runner = Path(__file__).with_name("catalog_real_bs4_runner.py")
        result = subprocess.run(
            [sys.executable, str(runner)],
            cwd=runner.parent.parent,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("Ran 7 tests", result.stderr)


if __name__ == "__main__":
    unittest.main()
