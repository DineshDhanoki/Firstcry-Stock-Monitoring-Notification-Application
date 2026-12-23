import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


APP = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP))

from watchlist_identity import (  # noqa: E402
    management_token,
    new_product_id,
    product_state_key,
    resolve_management_token,
)


class WatchlistIdentityTests(unittest.TestCase):
    def test_management_token_is_stable_across_reordering(self):
        products = [{"id": "one"}, {"id": "two"}]
        token = management_token("two")

        self.assertEqual("two", resolve_management_token(products, token)["id"])
        self.assertEqual("two", resolve_management_token(list(reversed(products)), token)["id"])

    def test_ambiguous_duplicate_identity_fails_closed(self):
        products = [{"id": "duplicate"}, {"id": "duplicate"}]

        self.assertIsNone(
            resolve_management_token(products, management_token("duplicate"))
        )

    def test_state_version_preserves_legacy_key_and_isolates_new_generation(self):
        base = {"id": "product", "pincode": "400001"}

        self.assertEqual("product_400001", product_state_key(base))
        self.assertEqual(
            "product_560001_v1",
            product_state_key({**base, "pincode": "560001", "state_version": 1}),
        )

    def test_new_product_ids_do_not_reuse_list_positions(self):
        ids = {new_product_id() for _ in range(100)}

        self.assertEqual(100, len(ids))
        self.assertTrue(all(value.startswith("prod_") for value in ids))
        self.assertTrue(all(len(value) == 37 for value in ids))

    def test_uuid_collision_is_retried_against_locked_snapshot(self):
        duplicate = SimpleNamespace(hex="a" * 32)
        unique = SimpleNamespace(hex="b" * 32)

        with patch("watchlist_identity.uuid.uuid4", side_effect=[duplicate, unique]):
            generated = new_product_id({f"prod_{duplicate.hex}"})

        self.assertEqual(f"prod_{unique.hex}", generated)


if __name__ == "__main__":
    unittest.main()
