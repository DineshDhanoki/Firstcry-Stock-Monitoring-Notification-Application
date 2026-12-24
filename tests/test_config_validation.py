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
    MAX_CONFIG_BYTES,
    MAX_PRODUCTS,
    ConfigValidationError,
    configuration_errors,
    migrate_config,
    parse_config_bytes,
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

        self.assertEqual(
            "schema_version: 1\nproducts: []\ndelay_between_requests: 3\n",
            text,
        )
        self.assertEqual([], config["products"])
        self.assertEqual(1, validate_config(config)["schema_version"])

    def test_example_product_is_explicitly_commented_and_inactive(self):
        text = (APP / "config.example.yaml").read_text(encoding="utf-8")
        active_lines = [
            line for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]

        self.assertEqual(
            ["schema_version: 1", "products: []", "delay_between_requests: 3"],
            active_lines,
        )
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

    def test_legacy_config_migrates_to_version_one_without_mutating_input(self):
        legacy = {"products": [], "delay_between_requests": 3}

        migrated, changed = migrate_config(legacy)

        self.assertTrue(changed)
        self.assertNotIn("schema_version", legacy)
        self.assertEqual(1, migrated["schema_version"])

    def test_duplicate_ids_and_targets_are_rejected(self):
        url = "https://www.firstcry.com/hot-wheels/test/1/product-detail"
        config = {
            "schema_version": 1,
            "products": [
                {"id": "same", "title": "One", "url": url, "pincode": "400001"},
                {"id": "same", "title": "Two", "url": url, "pincode": "400001"},
            ],
        }

        errors = configuration_errors(config)

        self.assertTrue(any("duplicates products[0].id" in error for error in errors))
        self.assertTrue(any("duplicates the URL and pincode" in error for error in errors))

    def test_state_version_is_optional_but_strictly_bounded(self):
        product = {
            "id": "one",
            "title": "One",
            "url": "https://www.firstcry.com/hot-wheels/one/1/product-detail",
            "pincode": "400001",
        }

        self.assertEqual([], configuration_errors({"products": [product]}))
        self.assertEqual(
            [],
            configuration_errors(
                {"products": [{**product, "state_version": 1}]}
            ),
        )
        for invalid in (True, -1, 1_000_001, "1"):
            with self.subTest(invalid=invalid):
                errors = configuration_errors(
                    {"products": [{**product, "state_version": invalid}]}
                )
                self.assertTrue(any("state_version" in error for error in errors))

    def test_empty_wrong_shape_oversized_and_too_many_products_are_explicit(self):
        with patch(
            "config_validation._load_yaml_with_unique_keys", return_value=None
        ):
            with self.assertRaisesRegex(ConfigValidationError, "root"):
                parse_config_bytes(b"")
        with self.assertRaisesRegex(ConfigValidationError, "safety limit"):
            parse_config_bytes(b"x" * (MAX_CONFIG_BYTES + 1))
        errors = configuration_errors(
            {"schema_version": 1, "products": [None] * (MAX_PRODUCTS + 1)}
        )
        self.assertTrue(any("at most" in error for error in errors))
        self.assertTrue(any("expected a mapping" in error for error in errors))

    def test_check_command_returns_failure_for_all_invalid_rows(self):
        invalid = {
            "products": [
                {"id": "one", "title": "One", "url": "", "pincode": "1"},
                {"id": "two", "title": "Two", "url": "bad", "pincode": "2"},
            ]
        }
        output = io.StringIO()
        failure = ConfigValidationError(
            (
                "products[0].url: invalid",
                "products[0].pincode: invalid",
                "products[1].url: invalid",
                "products[1].pincode: invalid",
            )
        )
        with patch.object(checker, "load_config_file", side_effect=failure):
            with redirect_stderr(output):
                result = checker.main(["config.yaml"])

        self.assertEqual(1, result)
        self.assertIn("4 error(s)", output.getvalue())
        self.assertIn("products[1].pincode", output.getvalue())

    def test_ci_runs_the_committed_configuration_check(self):
        workflow = (ROOT / ".github" / "workflows" / "secret-scan.yml").read_text()
        self.assertIn("python -m pip install --require-hashes -r requirements.lock", workflow)
        self.assertIn("python scripts/check_config.py", workflow)

    def test_check_command_migrate_writes_versioned_config(self):
        legacy = {"products": [], "delay_between_requests": 3}
        migrated = {**legacy, "schema_version": 1}
        with patch.object(
            checker, "load_config_file", return_value=(migrated, True)
        ):
            with patch.object(checker, "save_config_file") as save:
                result = checker.main(["config.yaml", "--migrate"])

        self.assertEqual(0, result)
        save.assert_called_once_with(migrated, Path("config.yaml"))


if __name__ == "__main__":
    unittest.main()
