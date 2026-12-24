"""Deterministic, no-network tests for catalog metadata cache behavior."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


APP = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP))
from catalog_cache import CatalogMetadataCache


def result(identity):
    return SimpleNamespace(products=[{"id": identity, "title": identity}], status="partial")


class CatalogMetadataCacheTests(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        self.wall = [1_700_000_000.0]
        self.products = {}
        self.coverage = {}
        self.cache = CatalogMetadataCache(
            self.products, self.coverage, clock=lambda: self.now[0],
            wall_clock=lambda: self.wall[0], ttl=120, cooldown=30, max_pincodes=2,
        )

    def fill(self, pincode, identity):
        token, rejection = self.cache.start(pincode)
        self.assertIsNone(rejection)
        self.assertTrue(self.cache.finish(pincode, token, result(identity)))

    def test_hit_expiry_and_last_updated_are_independent_of_wall_clock_jump(self):
        self.fill("400001", "a")
        self.assertFalse(self.cache.view("400001").stale)
        self.assertEqual(1_700_000_000, self.cache.view("400001").entry.updated_at)
        self.wall[0] += 10_000
        self.now[0] += 119
        self.assertFalse(self.cache.view("400001").stale)
        self.now[0] += 1
        self.assertTrue(self.cache.view("400001").stale)

    def test_manual_refresh_cooldown_and_failure_preserve_stale_last_good(self):
        self.fill("400001", "a")
        self.assertEqual((None, "rate_limited"), self.cache.start("400001"))
        self.now[0] += 30
        token, rejection = self.cache.start("400001")
        self.assertIsNone(rejection)
        self.assertEqual((None, "busy"), self.cache.start("400001"))
        self.cache.finish("400001", token)
        view = self.cache.view("400001")
        self.assertTrue(view.stale)
        self.assertEqual("a", view.entry.products[0]["id"])
        self.assertEqual(1_700_000_000, view.entry.updated_at)

    def test_lru_eviction_is_bounded_and_pincode_isolated(self):
        self.fill("400001", "a")
        self.fill("110001", "b")
        self.cache.view("400001")
        self.fill("560001", "c")
        self.assertIsNone(self.cache.view("110001"))
        self.assertNotIn("products_110001", self.products)
        self.assertEqual("a", self.cache.view("400001").entry.products[0]["id"])
        self.assertEqual("c", self.cache.view("560001").entry.products[0]["id"])
        self.assertEqual(2, len(self.cache._states))

    def test_invalidation_and_late_result_cannot_restore_old_entry(self):
        self.fill("400001", "a")
        self.fill("110001", "b")
        self.now[0] += 30
        old_token, _ = self.cache.start("400001")
        self.cache.invalidate("400001")
        self.assertEqual((None, "busy"), self.cache.start("400001"))
        self.assertFalse(self.cache.finish("400001", old_token, result("old")))
        self.now[0] += 30
        new_token, reason = self.cache.start("400001")
        self.assertIsNone(reason)
        self.assertTrue(self.cache.finish("400001", new_token, result("new")))
        self.assertEqual("new", self.cache.view("400001").entry.products[0]["id"])
        self.assertEqual("b", self.cache.view("110001").entry.products[0]["id"])

    def test_failed_refresh_does_not_change_other_pincode(self):
        self.fill("400001", "a")
        self.fill("110001", "b")
        self.now[0] += 31
        token, _ = self.cache.start("400001")
        self.cache.finish("400001", token)
        self.assertTrue(self.cache.view("400001").stale)
        self.assertFalse(self.cache.view("110001").stale)

    def test_per_pincode_product_limit_and_no_cached_stock_claim(self):
        self.cache.max_products = 2
        token, _ = self.cache.start("400001")
        response = SimpleNamespace(products=[
            {"id": str(i), "title": "Car", "stock_status": "in_stock"}
            for i in range(3)
        ], status="success")
        self.cache.finish("400001", token, response)
        view = self.cache.view("400001")
        self.assertEqual(2, len(view.entry.products))
        self.assertTrue(view.entry.result.truncated)
        self.assertNotIn("stock_status", view.entry.products[0])
        self.assertEqual(2, len(self.products["products_400001"]))

    def test_aggregate_limit_survives_pincode_eviction(self):
        for index in range(6):
            token, reason = self.cache.start(f"{index:06d}")
            self.assertIsNone(reason)
            self.cache.finish(f"{index:06d}", token)
        self.assertEqual((None, "global_rate_limited"), self.cache.start("999999"))
        self.now[0] += 60
        token, reason = self.cache.start("999999")
        self.assertIsNone(reason)
        self.cache.finish("999999", token)

    def test_active_lease_survives_eviction_and_invalidation(self):
        active, _ = self.cache.start("400001")
        self.fill("110001", "b")
        other, _ = self.cache.start("560001")
        self.assertEqual((None, "busy"), self.cache.start("400001"))
        self.assertIsNone(self.cache.view("110001"))
        self.cache.invalidate("400001")
        self.now[0] += 31
        self.assertEqual((None, "busy"), self.cache.start("400001"))
        self.assertFalse(self.cache.finish("400001", active, result("late")))
        self.assertIsNone(self.cache.view("400001"))
        self.cache.finish("560001", other)
        replacement, reason = self.cache.start("400001")
        self.assertIsNone(reason)
        self.cache.finish("400001", replacement, result("new"))
        self.assertEqual("new", self.cache.view("400001").entry.products[0]["id"])

    def test_all_active_leases_reject_new_pincode_with_bounded_state(self):
        first, _ = self.cache.start("400001")
        second, _ = self.cache.start("110001")
        self.assertEqual((None, "busy"), self.cache.start("560001"))
        self.assertEqual(2, len(self.cache._states))
        self.cache.finish("400001", first)
        self.cache.finish("110001", second)

    def test_absent_token_cannot_commit_or_clear_idle_state(self):
        self.fill("400001", "good")
        self.assertFalse(self.cache.finish("400001", None, result("bad")))
        self.assertFalse(self.cache.finish("missing", None, result("bad")))
        self.assertEqual("good", self.cache.view("400001").entry.products[0]["id"])

    def test_zero_product_partial_sample_is_cached_as_uncertain_metadata(self):
        token, reason = self.cache.start("400001")
        self.assertIsNone(reason)
        partial = SimpleNamespace(products=[], status="partial", pages_scanned=1)
        self.assertTrue(self.cache.finish("400001", token, partial))
        view = self.cache.view("400001")
        self.assertIsNotNone(view)
        self.assertEqual((), view.entry.products)
        self.assertEqual("partial", view.entry.result.status)
        self.assertEqual([], self.products["products_400001"])

    def test_invalidation_does_not_reset_frozen_clock_cooldown(self):
        self.fill("400001", "old")
        self.cache.invalidate("400001")
        self.assertIsNone(self.cache.view("400001"))
        self.assertEqual((None, "rate_limited"), self.cache.start("400001"))
        self.cache.invalidate_all()
        self.assertEqual((None, "rate_limited"), self.cache.start("400001"))
        self.now[0] += 30
        replacement, reason = self.cache.start("400001")
        self.assertIsNone(reason)
        self.assertTrue(self.cache.finish("400001", replacement, result("new")))

    def test_eviction_does_not_reset_frozen_clock_cooldown(self):
        self.fill("400001", "old")
        self.fill("110001", "other")
        self.fill("560001", "third")
        self.assertIsNone(self.cache.view("400001"))
        self.assertEqual((None, "rate_limited"), self.cache.start("400001"))
        self.assertEqual(2, len(self.cache._states))
        self.now[0] += 30
        replacement, reason = self.cache.start("400001")
        self.assertIsNone(reason)
        self.cache.finish("400001", replacement, result("new"))

    def test_cooldown_history_stays_bounded_across_many_evictions(self):
        for window in range(20):
            for index in range(6):
                pincode = f"{window * 6 + index:06d}"
                token, reason = self.cache.start(pincode)
                self.assertIsNone(reason)
                self.cache.finish(pincode, token)
                self.assertLessEqual(len(self.cache._states), 2)
                self.assertLessEqual(len(self.cache._cooldown_attempts), 6)
            self.assertEqual((None, "global_rate_limited"),
                             self.cache.start("999999"))
            self.now[0] += 60
        self.assertLessEqual(len(self.cache._cooldown_attempts), 6)
        self.assertLessEqual(len(self.cache._recent_attempts), 6)


if __name__ == "__main__":
    unittest.main()
