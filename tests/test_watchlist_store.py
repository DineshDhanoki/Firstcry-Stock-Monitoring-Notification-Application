import json
import multiprocessing
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP))

import config_validation  # noqa: E402
import yaml  # noqa: E402


config_validation._load_yaml_with_unique_keys = json.loads
yaml.safe_dump = lambda value, sort_keys=False: json.dumps(
    value, indent=2, sort_keys=sort_keys
)

from watchlist_identity import product_state_key  # noqa: E402
from watchlist_mutations import (  # noqa: E402
    add_product,
    remove_product_by_id,
)
from watchlist_store import (  # noqa: E402
    LocalWatchlistStore,
    WatchlistConflictError,
    WatchlistLockTimeout,
)


def initial_config():
    return {"schema_version": 1, "products": [], "delay_between_requests": 3}


def process_add(arguments):
    path, index = arguments
    store = LocalWatchlistStore(path)
    return store.update(
        lambda config: add_product(
            config,
            f"Process car {index}",
            f"https://www.firstcry.com/hot-wheels/process-{index}/{index}/product-detail",
            "400001",
        )
    )[1].product["id"]


class WatchlistStoreTests(unittest.TestCase):
    def make_store(self, directory):
        path = Path(directory) / "config.yaml"
        path.write_text(json.dumps(initial_config()), encoding="utf-8")
        return path, LocalWatchlistStore(path)

    def test_concurrent_store_instances_preserve_every_add_and_unique_id(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _store = self.make_store(directory)

            def add(index):
                store = LocalWatchlistStore(path)
                return store.update(
                    lambda config: add_product(
                        config,
                        f"Car {index}",
                        f"https://www.firstcry.com/hot-wheels/car-{index}/{index}/product-detail",
                        "400001",
                    )
                )[1]

            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(add, range(24)))

            final = LocalWatchlistStore(path).read().config["products"]
            self.assertEqual(24, len(final))
            self.assertEqual(24, len({product["id"] for product in final}))
            self.assertTrue(all(result.status == "added" for result in results))

    @unittest.skipUnless(
        "fork" in multiprocessing.get_all_start_methods(),
        "cross-process lock test requires fork",
    )
    def test_separate_processes_cannot_overwrite_each_others_adds(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _store = self.make_store(directory)
            context = multiprocessing.get_context("fork")

            with context.Pool(processes=6) as pool:
                ids = pool.map(process_add, [(path, index) for index in range(12)])

            final = LocalWatchlistStore(path).read().config["products"]
            self.assertEqual(12, len(final))
            self.assertEqual(12, len(set(ids)))

    def test_delete_and_readd_cannot_inherit_previous_state_key(self):
        with tempfile.TemporaryDirectory() as directory:
            _path, store = self.make_store(directory)
            _snapshot, added = store.update(
                lambda config: add_product(
                    config,
                    "Collector Car",
                    "https://www.firstcry.com/hot-wheels/collector/1/product-detail",
                    "400001",
                )
            )
            old_id = added.product["id"]
            old_key = product_state_key(added.product)
            store.update(lambda config: remove_product_by_id(config, old_id))

            _snapshot, readded = store.update(
                lambda config: add_product(
                    config,
                    "Collector Car",
                    "https://www.firstcry.com/hot-wheels/collector/1/product-detail",
                    "400001",
                )
            )

            self.assertNotEqual(old_id, readded.product["id"])
            self.assertNotEqual(old_key, product_state_key(readded.product))

    def test_stale_revision_is_rejected_without_overwriting_newer_data(self):
        with tempfile.TemporaryDirectory() as directory:
            _path, store = self.make_store(directory)
            stale = store.read()
            store.update(
                lambda config: add_product(
                    config,
                    "First",
                    "https://www.firstcry.com/hot-wheels/first/1/product-detail",
                    "400001",
                )
            )

            with self.assertRaisesRegex(WatchlistConflictError, "reload and retry"):
                store.update(
                    lambda config: add_product(
                        config,
                        "Stale",
                        "https://www.firstcry.com/hot-wheels/stale/2/product-detail",
                        "400001",
                    ),
                    expected_revision=stale.revision,
                )

            products = store.read().config["products"]
            self.assertEqual(["First"], [product["title"] for product in products])

    def test_noop_transaction_does_not_change_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            _path, store = self.make_store(directory)
            before = store.read()

            after, result = store.update(lambda _config: "no change")

            self.assertEqual("no change", result)
            self.assertEqual(before.revision, after.revision)

    def test_lock_deadline_surfaces_retryable_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path, holder = self.make_store(directory)
            entered = threading.Event()
            release = threading.Event()

            def hold_lock():
                with holder._locked():
                    entered.set()
                    release.wait(timeout=2)

            thread = threading.Thread(target=hold_lock)
            thread.start()
            self.assertTrue(entered.wait(timeout=1))
            contender = LocalWatchlistStore(path, lock_timeout=0.01)
            try:
                with self.assertRaisesRegex(WatchlistLockTimeout, "Timed out"):
                    contender.update(lambda config: config["products"].clear())
            finally:
                release.set()
                thread.join(timeout=1)


if __name__ == "__main__":
    unittest.main()
