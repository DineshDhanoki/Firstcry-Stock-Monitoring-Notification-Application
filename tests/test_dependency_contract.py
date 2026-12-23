from __future__ import annotations

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DependencyContractTests(unittest.TestCase):
    def test_supported_python_range_and_psutil_are_declared(self) -> None:
        with (ROOT / "pyproject.toml").open("rb") as file:
            project = tomllib.load(file)["project"]

        self.assertEqual(project["requires-python"], ">=3.11,<3.14")
        self.assertTrue(
            any(requirement.lower().startswith("psutil") for requirement in project["dependencies"])
        )

    def test_runtime_and_development_locks_are_hash_pinned(self) -> None:
        for filename in ("requirements.lock", "requirements-dev.lock"):
            lock = (ROOT / filename).read_text(encoding="utf-8")
            requirement_starts = list(
                re.finditer(r"(?m)^(?![ #\-])(?P<requirement>[^\n]+)==[^\n]+", lock)
            )
            self.assertGreater(len(requirement_starts), 10, filename)

            for index, match in enumerate(requirement_starts):
                block_end = (
                    requirement_starts[index + 1].start()
                    if index + 1 < len(requirement_starts)
                    else len(lock)
                )
                requirement_block = lock[match.start() : block_end]
                self.assertIn(
                    "--hash=sha256:",
                    requirement_block,
                    f"{match.group('requirement')} is not hash-locked in {filename}",
                )

    def test_legacy_requirements_file_delegates_to_runtime_lock(self) -> None:
        contents = (ROOT / "hotwheels-monitor" / "requirements.txt").read_text(
            encoding="utf-8"
        )
        active_lines = [
            line.strip()
            for line in contents.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertEqual(active_lines, ["-r ../requirements.lock"])

    def test_compatibility_workflow_covers_every_supported_minor(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "quality.yml").read_text(
            encoding="utf-8"
        )
        for version in ("3.11", "3.12", "3.13"):
            self.assertIn(f'"{version}"', workflow)
        self.assertIn("--require-hashes -r requirements-dev.lock", workflow)
        self.assertIn("scripts/check_runtime_imports.py", workflow)
        self.assertIn("Dependency locks match manifest", workflow)
        self.assertIn("diff -u requirements.lock", workflow)

    def test_every_application_module_is_selected_by_import_check(self) -> None:
        script = (ROOT / "scripts" / "check_runtime_imports.py").read_text(
            encoding="utf-8"
        )
        self.assertRegex(script, re.compile(r'glob\("\*\.py"\)'))
        self.assertIn("importlib.import_module", script)
        self.assertIn("stop_bot", [path.stem for path in (ROOT / "hotwheels-monitor").glob("*.py")])


if __name__ == "__main__":
    unittest.main()
