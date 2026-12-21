import asyncio
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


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
    def __init__(self, text="EMPTY"):
        self.text = text
        self.status_code = 200
        self.headers = {}

    def raise_for_status(self):
        return None


class FakeLink:
    def get(self, name, default=""):
        return "/hotwheels/real-product/123/product-detail" if name == "href" else default

    def get_text(self, strip=False):
        return "Hot Wheels Real Product"


class FakeSoup:
    def __init__(self, text):
        self.text = text

    def select(self, _selector):
        return []

    def find_all(self, name, href=False):
        if self.text == "LINK" and name == "a" and href:
            return [FakeLink()]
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

    def test_loaded_empty_page_is_distinct_from_unavailable(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("EMPTY"))

        result = scraper.search_hotwheels(max_pages=1)

        self.assertEqual(scraper_module.CatalogSearchStatus.EMPTY, result.status)
        self.assertEqual([], result.products)
        self.assertIsNone(result.error)

    def test_real_page_link_is_returned_without_sample_substitution(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.get = Mock(return_value=FakeResponse("LINK"))

        result = scraper.search_hotwheels(max_pages=1)

        self.assertEqual(scraper_module.CatalogSearchStatus.SUCCESS, result.status)
        self.assertEqual(1, len(result.products))
        self.assertEqual("https://www.firstcry.com/hotwheels/real-product/123/product-detail", result.products[0]["url"])
        self.assertFalse(result.products[0]["id"].startswith("sample"))
        self.assertEqual("unknown", result.products[0]["stock_status"])

    def test_setup_failure_returns_unavailable_without_products(self):
        scraper = scraper_module.FirstCryScraper()
        scraper.session.cookies.set = Mock(side_effect=RuntimeError("cookie failure"))

        result = scraper.search_hotwheels(max_pages=1)

        self.assertEqual(scraper_module.CatalogSearchStatus.UNAVAILABLE, result.status)
        self.assertEqual([], result.products)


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
dotenv_stub.load_dotenv = lambda: None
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
        self.assertIn("temporarily unavailable", final_edit["text"])
        retry_button = final_edit["reply_markup"].inline_keyboard[0][0]
        self.assertEqual("pincode_400001", retry_button.callback_data)

    def test_successful_empty_catalog_is_reported_as_empty_not_failure(self):
        bot = telegram_bot_module.HotWheelsBot()
        bot.scraper = SimpleNamespace(
            search_hotwheels=lambda **_kwargs: scraper_module.CatalogSearchResult(
                scraper_module.CatalogSearchStatus.EMPTY
            )
        )
        query = FakeQuery()

        asyncio.run(bot.show_hotwheels_list(query, "400001"))

        self.assertEqual({}, bot.products_cache)
        self.assertIn("catalog loaded successfully", query.edits[-1]["text"])


if __name__ == "__main__":
    unittest.main()
