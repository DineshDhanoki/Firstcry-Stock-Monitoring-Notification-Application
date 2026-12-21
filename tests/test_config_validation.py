import importlib.util
import io
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP))

from config_validation import (  # noqa: E402
    ConfigValidationError,
    configuration_errors,
    validate_config,
)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


checker = load_module("config_checker_under_test", ROOT / "scripts" / "check_config.py")


class ConfigValidationTests(unittest.TestCase):
    def test_committed_default_is_empty_and_valid(self):
        text = (APP / "config.yaml").read_text(encoding="utf-8")
        config = {"products": [], "delay_between_requests": 3}

        self.assertEqual("products: []\ndelay_between_requests: 3\n", text)
        self.assertEqual([], config["products"])
        self.assertIs(config, validate_config(config))

    def test_example_product_is_explicitly_commented_and_inactive(self):
        text = (APP / "config.example.yaml").read_text(encoding="utf-8")
        active_lines = [
            line for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]

        self.assertEqual(["products: []", "delay_between_requests: 3"], active_lines)
        self.assertIn("COPY-ONLY EXAMPLE", text)

    def test_every_bad_row_and_field_is_reported_together(self):
        config = {
            "products": [
                {"id": "", "title": "", "url": "", "pincode": "12"},
                {
                    "id": "two",
                    "title": "Valid title",
                    "url": "http://127.0.0.1/admin",
                    "pincode": "ABCDEF",
                },
            ],
            "delay_between_requests": -1,
        }

        errors = configuration_errors(config)

        self.assertEqual(7, len(errors))
        self.assertTrue(any("products[0].url" in error for error in errors))
        self.assertTrue(any("products[0].pincode" in error for error in errors))
        self.assertTrue(any("products[1].url" in error for error in errors))
        self.assertTrue(any("products[1].pincode" in error for error in errors))
        with self.assertRaises(ConfigValidationError) as raised:
            validate_config(config)
        self.assertIn("7 error(s)", str(raised.exception))

    def test_check_command_returns_failure_for_all_invalid_rows(self):
        invalid = {
            "products": [
                {"id": "one", "title": "One", "url": "", "pincode": "1"},
                {"id": "two", "title": "Two", "url": "bad", "pincode": "2"},
            ]
        }
        output = io.StringIO()
        with patch.object(checker, "load_config", return_value=invalid):
            with redirect_stderr(output):
                result = checker.main(["config.yaml"])

        self.assertEqual(1, result)
        self.assertIn("4 error(s)", output.getvalue())
        self.assertIn("products[1].pincode", output.getvalue())

    def test_ci_runs_the_committed_configuration_check(self):
        workflow = (ROOT / ".github" / "workflows" / "secret-scan.yml").read_text()
        self.assertIn("python -m pip install PyYAML==6.0.5", workflow)
        self.assertIn("python scripts/check_config.py", workflow)


if __name__ == "__main__":
    unittest.main()
