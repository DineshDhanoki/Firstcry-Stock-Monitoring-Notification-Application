import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP))

import atomic_file  # noqa: E402


class AtomicFileTests(unittest.TestCase):
    def test_write_replaces_primary_and_retains_previous_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_bytes(b"old-valid")

            atomic_file.atomic_write_bytes(path, b"new-valid")

            self.assertEqual(b"new-valid", path.read_bytes())
            self.assertEqual(b"old-valid", atomic_file.backup_path(path).read_bytes())

    def test_interruption_before_primary_replace_leaves_old_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_bytes(b"old-valid")
            real_replace = atomic_file.os.replace

            def fail_primary_replace(source, destination):
                if Path(destination) == path:
                    raise OSError("simulated interruption")
                return real_replace(source, destination)

            with patch.object(
                atomic_file.os, "replace", side_effect=fail_primary_replace
            ):
                with self.assertRaisesRegex(OSError, "simulated interruption"):
                    atomic_file.atomic_write_bytes(path, b"never-visible")

            self.assertEqual(b"old-valid", path.read_bytes())
            self.assertEqual(b"old-valid", atomic_file.backup_path(path).read_bytes())
            self.assertEqual([], list(path.parent.glob(".*.tmp")))


if __name__ == "__main__":
    unittest.main()
