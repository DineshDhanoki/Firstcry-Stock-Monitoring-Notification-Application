"""Full-discovery regression: test codecs must not replace production PyYAML."""

import json
import sys
import unittest
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP))
import config_validation
import yaml


class YamlIsolationTests(unittest.TestCase):
    def test_real_pyyaml_parses_valid_config_after_other_test_modules_load(self):
        self.assertTrue(hasattr(yaml, "SafeLoader"))
        self.assertIsNot(config_validation._load_yaml_with_unique_keys, json.loads)
        config, migrated = config_validation.parse_config_bytes(
            b"products: []\ndelay_between_requests: 3\n"
        )
        self.assertTrue(migrated)
        self.assertEqual([], config["products"])
        self.assertEqual(3, config["delay_between_requests"])

    def test_duplicate_yaml_keys_fail_closed_after_full_discovery(self):
        with self.assertRaisesRegex(config_validation.ConfigValidationError,
                                    "duplicate YAML key"):
            config_validation.parse_config_bytes(
                b"products: []\nproducts: []\n"
            )

    def test_configuration_error_allows_normal_traceback_handling(self):
        error = config_validation.ConfigValidationError(("invalid",))
        error.__traceback__ = None
        self.assertIsNone(error.__traceback__)


if __name__ == "__main__":
    unittest.main()
