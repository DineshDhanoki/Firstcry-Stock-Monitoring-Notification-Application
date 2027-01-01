import asyncio
import contextlib
import importlib.util
import io
import sys
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP))


class FakeCookies:
    def set(self, *_args, **_kwargs):
        return None


class FakeSession:
    def __init__(self):
        self.headers = {}
        self.cookies = FakeCookies()

    def get(self, *_args, **_kwargs):
        raise AssertionError("Test must configure the HTTP response")


class FakeResponse:
    def __init__(self, text="EMPTY", status=200, headers=None):
        self.text = text
        self.status_code = status
        self.headers = headers or {}

    def raise_for_status(self):
        return None


class FakeLink:
    def __init__(self, product_id="123", slug="real-product"):
        self.product_id = product_id
        self.slug = slug
        self.parents = ()

    def get(self, name, default=""):
        return f"/hotwheels/{self.slug}/{self.product_id}/product-detail" if name == "href" else default

    def get_text(self, strip=False):
        return "Hot Wheels Real Product"


class FakeSoup:
    def __init__(self, text):
        self.text = text

    def select(self, _selector):
        if self.text == "MIXED" and _selector == 'div[class*="li_cont"]':
            return [object(), object()]
        if self.text == "SPLIT" and _selector in (
            'div[class*="li_cont"]', 'div[class*="product"]'
        ):
            return [object()]
        return []

    def find_all(self, name, href=False):
        if "LINK:" in self.text and name == "a" and href:
            return [FakeLink(*item.split("/")) for item in self.text.split("LINK:", 1)[1].split(",")]
        return []

    def get_text(self, _separator=" ", strip=False):
        return self.text.strip() if strip else self.text


requests_stub = types.ModuleType("requests")
requests_stub.Session = FakeSession
bs4_stub = types.ModuleType("bs4")
bs4_stub.BeautifulSoup = lambda text, _parser: FakeSoup(text)
sys.modules.setdefault("requests", requests_stub)
sys.modules.setdefault("bs4", bs4_stub)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


scraper_module = load_module("firstcry_scraper", APP / "firstcry_scraper.py")


class CatalogSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_sleep = scraper_module.time.sleep
        scraper_module.time.sleep = lambda _seconds: None

    @classmethod
    def tearDownClass(cls):
        scraper_module.time.sleep = cls.original_sleep

    def test_request_failures_return_unavailable_without_products(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(side_effect=RuntimeError("simulated outage"))

        result = scraper.search_hotwheels(max_pages=2)

        self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
        self.assertEqual([], result.products)
        self.assertEqual(scraper_module.CATALOG_UNAVAILABLE_MESSAGE, result.error)
        self.assertEqual(1, scraper.session.get.call_count)
        self.assertFalse(hasattr(scraper, "_create_sample_products"))

    def test_parser_failure_returns_unavailable_without_products(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("BROKEN"))
        original_parser = scraper_module.BeautifulSoup
        scraper_module.BeautifulSoup = Mock(side_effect=ValueError("selector drift"))
        try:
            result = scraper.search_hotwheels(max_pages=1)
        finally:
            scraper_module.BeautifulSoup = original_parser

        self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
        self.assertEqual([], result.products)
        self.assertEqual(1, scraper.session.get.call_count)

    def test_generic_empty_marker_does_not_verify_catalog_coverage(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("No products found"))

        result = scraper.search_hotwheels(max_pages=1)

        self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual([], result.products)
        self.assertEqual("reported_empty_page", result.stop_reason)
        self.assertIsNotNone(result.error)
        self.assertEqual(1, scraper.session.get.call_count)

    def test_real_page_link_is_returned_without_sample_substitution(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("LINK:123"))

        result = scraper.search_hotwheels(max_pages=1)

        self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual(1, len(result.products))
        self.assertEqual("https://www.firstcry.com/hotwheels/real-product/123/product-detail", result.products[0]["url"])
        self.assertFalse(result.products[0]["id"].startswith("sample"))
        self.assertEqual("unknown", result.products[0]["stock_status"])
        self.assertEqual("123", result.products[0]["id"])

    def test_default_and_large_page_limit_make_only_one_initial_request(self):
        for options in ({}, {"max_pages": 999}):
            with self.subTest(options=options):
                scraper = scraper_module.FirstCryScraper()
                scraper.session.get = Mock(side_effect=[FakeResponse("LINK:123"),
                                                        FakeResponse("LINK:456")])
                result = scraper.search_hotwheels(**options)
                self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
                self.assertEqual(["123"], [item["id"] for item in result.products])
                self.assertEqual(1, result.pages_scanned)
                self.assertEqual("page_limit", result.stop_reason)
                self.assertEqual(1, scraper.session.get.call_count)
                self.assertNotIn("&page=", scraper.session.get.call_args.args[0])

    def test_one_sample_deduplicates_numeric_ids(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("LINK:123/first,123/renamed,456/new"))

        result = scraper.search_hotwheels()

        self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual(["123", "456"], [item["id"] for item in result.products])
        self.assertEqual(1, scraper.session.get.call_count)

    def test_permanent_4xx_and_programming_errors_do_not_retry(self):
        for response in (FakeResponse("forbidden", status=403),
                         RuntimeError("programming error")):
            with self.subTest(response=response):
                scraper = scraper_module.FirstCryScraper()
                scraper.session.get = Mock(side_effect=[response, FakeResponse("LINK:123")])
                result = scraper.search_hotwheels(max_pages=5)
                self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
                self.assertEqual(1, scraper.session.get.call_count)

    def test_transient_transport_failure_retries_once(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(side_effect=[
            TimeoutError("timeout"), FakeResponse("LINK:123"),
        ])
        with patch.object(scraper_module.time, "sleep") as sleep:
            result = scraper.search_hotwheels()
        self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual(["123"], [item["id"] for item in result.products])
        self.assertEqual(2, scraper.session.get.call_count)
        sleep.assert_called_once_with(0.5)

    def test_transient_transport_exhaustion_stops_after_two_attempts(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(side_effect=[TimeoutError("first"),
                                                ConnectionError("second"),
                                                FakeResponse("LINK:123")])
        with patch.object(scraper_module.time, "sleep") as sleep:
            result = scraper.search_hotwheels()
        self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
        self.assertEqual(2, scraper.session.get.call_count)
        sleep.assert_called_once_with(0.5)

    def test_transient_status_is_bounded_and_retry_after_blocks_early_call(self):
        scraper = scraper_module.FirstCryScraper()
        now = [100.0]
        sleeps = []
        scraper.session.get = Mock(side_effect=[
            FakeResponse("busy", status=429, headers={"Retry-After": "9"}),
            FakeResponse("LINK:123"),
        ])
        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds
        with patch.object(scraper_module.time, "monotonic", side_effect=lambda: now[0]), \
             patch.object(scraper_module.time, "sleep", side_effect=sleep):
            result = scraper.search_hotwheels()
        self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual([9], sleeps)
        self.assertEqual(2, scraper.session.get.call_count)
        scraper.session.get.reset_mock(side_effect=True)
        scraper.session.get.side_effect = [FakeResponse("busy", status=429,
                                                        headers={"Retry-After": "60"}),
                                           FakeResponse("LINK:456")]
        with patch.object(scraper_module.time, "monotonic", side_effect=lambda: now[0]):
            result = scraper.search_hotwheels()
            self.assertEqual("server_backoff", result.stop_reason)
            self.assertEqual(1, scraper.session.get.call_count)
            self.assertEqual("server_backoff", scraper.search_hotwheels().stop_reason)
            self.assertEqual(1, scraper.session.get.call_count)

    def test_concurrent_retry_after_keeps_longest_deadline_for_later_call(self):
        scraper = scraper_module.FirstCryScraper()
        now = [100.0]
        barrier = threading.Barrier(2)
        guard = threading.Lock()
        issued = [0]

        def get(*_args, **_kwargs):
            with guard:
                index = issued[0]
                issued[0] += 1
            barrier.wait(timeout=1)
            return FakeResponse("busy", status=(429 if index == 0 else 503),
                                headers={"Retry-After": ("5" if index == 0 else "9")})

        scraper.session.get = Mock(side_effect=get)
        with patch.object(scraper_module.time, "monotonic", side_effect=lambda: now[0]):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(scraper.search_hotwheels) for _ in range(2)]
                self.assertTrue(all(future.result(timeout=2).status ==
                                    scraper_module.CatalogSearchStatus.UNAVAILABLE
                                    for future in futures))
            self.assertEqual(2, issued[0])
            self.assertEqual(109, scraper._catalog_retry_not_before)
            now[0] = 106
            self.assertEqual("server_backoff", scraper.search_hotwheels().stop_reason)
            self.assertEqual(2, issued[0])
            now[0] = 109
            scraper.session.get = Mock(return_value=FakeResponse("LINK:789"))
            self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL,
                             scraper.search_hotwheels().status)
            self.assertEqual(1, scraper.session.get.call_count)

    def test_http_date_retry_after_is_minimum_and_above_cap_defers(self):
        fixed = datetime(2025, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(9, scraper_module.catalog_retry_after_seconds(
            "Wed, 01 Jan 2025 00:00:09 GMT", now=fixed))
        for header, expected_calls, expected_sleeps in (
            ("Wed, 01 Jan 2025 00:00:09 GMT", 2, [9]),
            ("Wed, 01 Jan 2025 00:00:11 GMT", 1, []),
        ):
            with self.subTest(header=header):
                scraper = scraper_module.FirstCryScraper()
                now = [100.0]
                sleeps = []
                scraper.session.get = Mock(side_effect=[
                    FakeResponse("busy", status=503, headers={"Retry-After": header}),
                    FakeResponse("LINK:123"),
                ])
                def sleep(seconds):
                    sleeps.append(seconds)
                    now[0] += seconds
                with patch.object(scraper_module, "datetime",
                                  SimpleNamespace(now=lambda _tz: fixed)), \
                     patch.object(scraper_module.time, "monotonic",
                                  side_effect=lambda: now[0]), \
                     patch.object(scraper_module.time, "sleep", side_effect=sleep):
                    result = scraper.search_hotwheels()
                self.assertEqual(expected_calls, scraper.session.get.call_count)
                self.assertEqual(expected_sleeps, sleeps)
                self.assertEqual(
                    scraper_module.CatalogSearchStatus.PARTIAL if expected_calls == 2
                    else scraper_module.CatalogSearchStatus.UNAVAILABLE,
                    result.status,
                )

    def test_overflowing_valid_retry_after_blocks_later_calls_without_sleep(self):
        scraper = scraper_module.FirstCryScraper()
        huge = "9" * 400
        self.assertEqual(float("inf"),
                         scraper_module.catalog_retry_after_seconds(huge))
        self.assertIsNone(scraper_module.catalog_retry_after_seconds("Infinity"))
        scraper.session.get = Mock(side_effect=[
            FakeResponse("busy", status=429, headers={"Retry-After": huge}),
            FakeResponse("LINK:123"),
        ])
        with patch.object(scraper_module.time, "monotonic", return_value=100), \
             patch.object(scraper_module.time, "sleep") as sleep:
            first = scraper.search_hotwheels()
            second = scraper.search_hotwheels()
        self.assertEqual("server_backoff", first.stop_reason)
        self.assertEqual("server_backoff", second.stop_reason)
        self.assertEqual(1, scraper.session.get.call_count)
        sleep.assert_not_called()

    def test_mixed_valid_and_malformed_containers_remain_partial(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("MIXED"))
        valid = {
            "id": "123", "title": "Hot Wheels Car",
            "url": "https://www.firstcry.com/hot-wheels/car/123/product-detail",
        }
        scraper._extract_product_info = Mock(side_effect=[valid, None])

        result = scraper.search_hotwheels()

        self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual(["123"], [item["id"] for item in result.products])
        self.assertTrue(result.skipped_candidates)
        self.assertEqual(1, scraper.session.get.call_count)

    def test_candidate_groups_are_both_inspected(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(side_effect=[
            FakeResponse("SPLIT"),
        ])
        valid = {
            "id": "123", "title": "Hot Wheels Car",
            "url": "https://www.firstcry.com/hot-wheels/car/123/product-detail",
        }
        scraper._extract_product_info = Mock(side_effect=[valid, None])

        result = scraper.search_hotwheels()

        self.assertEqual(scraper_module.CatalogSearchStatus.PARTIAL, result.status)
        self.assertTrue(result.skipped_candidates)
        self.assertEqual(2, scraper._extract_product_info.call_count)

    def test_unexpected_or_challenge_html_is_not_verified_empty(self):
        for html in ("<h1>Unexpected layout</h1>",
                     "<h1>Verify you are human</h1>",
                     "Verify you are human LINK:123"):
            with self.subTest(html=html):
                scraper = scraper_module.FirstCryScraper()
                scraper.session.get = Mock(return_value=FakeResponse(html))
                result = scraper.search_hotwheels(max_pages=3)
                self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
                self.assertEqual("unrecognized_page", result.stop_reason)
                self.assertEqual(1, scraper.session.get.call_count)

    def test_sample_extraction_failure_is_unknown_without_retry(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(side_effect=[FakeResponse("BROKEN"), FakeResponse("LINK:123")])
        scraper._extract_catalog_page = Mock(side_effect=ValueError("selector drift"))

        result = scraper.search_hotwheels(max_pages=2)

        self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
        self.assertEqual([], result.products)
        self.assertEqual(1, scraper.session.get.call_count)

    def test_invalid_page_limit_makes_no_request(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock()

        for limit in (0, -1, True, "3"):
            with self.subTest(limit=limit):
                result = scraper.search_hotwheels(max_pages=limit)
                self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
        scraper.session.get.assert_not_called()

    def test_invalid_pincode_returns_unavailable_without_request(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock()

        result = scraper.search_hotwheels(pincode="bad")

        self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
        self.assertEqual([], result.products)
        scraper.session.get.assert_not_called()

    def test_scraper_and_pincode_demo_call_single_sample_default(self):
        partial = scraper_module.CatalogSearchResult(
            scraper_module.CatalogSearchStatus.PARTIAL, [],
            scraper_module.CATALOG_PARTIAL_MESSAGE, 1, "reported_empty_page")
        with patch.object(scraper_module, "FirstCryScraper") as scraper_class, \
             contextlib.redirect_stdout(io.StringIO()):
            scraper_class.return_value.search_hotwheels.return_value = partial
            scraper_module.main()
            scraper_class.return_value.search_hotwheels.assert_called_once_with(
                pincode="400001")
        demo = load_module("test_pincode_single_sample_under_test", APP / "test_pincode.py")
        with patch.object(demo, "FirstCryScraper") as scraper_class, \
             contextlib.redirect_stdout(io.StringIO()):
            scraper_class.return_value.search_hotwheels.return_value = partial
            demo.test_pincode()
            scraper_class.return_value.search_hotwheels.assert_called_once_with(
                pincode="401209")


class ProductDetailStockTests(unittest.TestCase):
    def test_positive_product_page_uses_shared_in_stock_status(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("<button>Add to cart</button>"))

        details = scraper.get_product_details("https://www.firstcry.com/hot-wheels/test/1/product-detail")

        self.assertEqual("in_stock", details["stock_status"])
        self.assertEqual("in_stock_signal", details["stock_reason"])

    def test_challenge_product_page_is_unknown(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("<h1>Verify you are human</h1>"))

        details = scraper.get_product_details("https://www.firstcry.com/hot-wheels/test/1/product-detail")

        self.assertEqual("unknown", details["stock_status"])
        self.assertEqual("blocked_or_error_page", details["stock_reason"])

    def test_product_request_failure_is_unknown_not_out_of_stock(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(side_effect=RuntimeError("simulated timeout"))

        details = scraper.get_product_details("https://www.firstcry.com/hot-wheels/test/1/product-detail")

        self.assertEqual("unknown", details["stock_status"])
        self.assertEqual("request_failed", details["stock_reason"])


class FakeButton:
    def __init__(self, text, callback_data):
        self.text = text
        self.callback_data = callback_data


class FakeMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


telegram_stub = types.ModuleType("telegram")
telegram_stub.Update = object
telegram_stub.InlineKeyboardButton = FakeButton
telegram_stub.InlineKeyboardMarkup = FakeMarkup

telegram_ext_stub = types.ModuleType("telegram.ext")
telegram_ext_stub.Application = object
telegram_ext_stub.CommandHandler = object
telegram_ext_stub.CallbackQueryHandler = object
telegram_ext_stub.MessageHandler = object
telegram_ext_stub.filters = SimpleNamespace()
telegram_ext_stub.ContextTypes = SimpleNamespace(DEFAULT_TYPE=object)

dotenv_stub = types.ModuleType("dotenv")
dotenv_stub.load_dotenv = lambda **_kwargs: None
try:
    import yaml as yaml_stub
except ImportError:
    yaml_stub = types.ModuleType("yaml")
    yaml_stub.safe_load = lambda _handle: {}
    yaml_stub.safe_dump = lambda *_args, **_kwargs: None

sys.modules.setdefault("telegram", telegram_stub)
sys.modules.setdefault("telegram.ext", telegram_ext_stub)
sys.modules.setdefault("dotenv", dotenv_stub)
sys.modules.setdefault("yaml", yaml_stub)

telegram_bot_module = load_module("telegram_bot_under_test", APP / "telegram_bot.py")


class FakeQuery:
    def __init__(self):
        self.from_user = SimpleNamespace(id=42)
        self.edits = []

    async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
        self.edits.append(
            {"text": text, "reply_markup": reply_markup, "parse_mode": parse_mode}
        )


class TelegramCatalogFailureTests(unittest.TestCase):
    def test_unavailable_catalog_is_not_cached_and_offers_retry(self):
        bot = telegram_bot_module.HotWheelsBot()
        bot.watchlist_store = SimpleNamespace(path=None)  # Synthetic, in-memory catalog case.
        bot.scraper = SimpleNamespace(
            search_hotwheels=lambda **_kwargs: scraper_module.CatalogSearchResult(
                scraper_module.CatalogSearchStatus.UNAVAILABLE,
                error=scraper_module.CATALOG_UNAVAILABLE_MESSAGE,
            )
        )
        query = FakeQuery()

        asyncio.run(bot.show_hotwheels_list(query, "400001"))

        self.assertEqual({}, bot.products_cache)
        final_edit = query.edits[-1]
        self.assertIn("could not be verified", final_edit["text"])
        retry_button = final_edit["reply_markup"].inline_keyboard[0][0]
        self.assertEqual("catalog-retry:400001", retry_button.callback_data)

    def test_empty_result_does_not_claim_full_coverage(self):
        bot = telegram_bot_module.HotWheelsBot()
        bot.watchlist_store = SimpleNamespace(path=None)  # Synthetic, in-memory catalog case.
        bot.scraper = SimpleNamespace(
            search_hotwheels=lambda **_kwargs: scraper_module.CatalogSearchResult(
                scraper_module.CatalogSearchStatus.EMPTY
            )
        )
        query = FakeQuery()

        asyncio.run(bot.show_hotwheels_list(query, "400001"))

        self.assertEqual({}, bot.products_cache)
        self.assertIn("Catalog metadata unavailable", query.edits[-1]["text"])


if __name__ == "__main__":
    unittest.main()
