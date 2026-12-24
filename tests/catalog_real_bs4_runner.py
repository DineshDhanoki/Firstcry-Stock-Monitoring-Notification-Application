"""Run real BeautifulSoup catalog fixtures in a process isolated from test stubs."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
import requests


APP = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP))
from firstcry_scraper import CatalogSearchStatus, FirstCryScraper


class Response:
    status_code = 200
    headers = {}

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def card(product_id, slug="comet", title="Hot Wheels Comet", *, malformed=False,
         image_src="/toy.png"):
    """Sanitized structure based on the observed card shape, not retailer HTML."""
    url = f"/hotwheels/{slug}/{product_id}/product-detail"
    title_link = "" if malformed else f'<div class="li_txt1"><a href="{url}">{title}</a></div>'
    return (
        '<div class="list_block"><div class="li_inner_block">'
        f'<a href="{url}"><img alt="Toy car" src="{image_src}"></a>'
        f'<a href="{url}" style="display:none">Added to Cart</a>'
        f'{title_link}'
        '<span class="price" hidden>₹999</span>'
        '<span class="price">₹149</span>'
        '</div></div>'
    )


class RealBeautifulSoupCatalogTests(unittest.TestCase):
    def setUp(self):
        self.scraper = FirstCryScraper()
        self.sleep = patch("firstcry_scraper.time.sleep", return_value=None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def search(self, *pages):
        self.scraper.session.get = Mock(side_effect=[Response(page) for page in pages])
        return self.scraper.search_hotwheels(max_pages=max(1, len(pages)))

    def test_installed_parser_and_observed_card_shape(self):
        self.assertEqual("bs4", BeautifulSoup.__module__.split(".")[0])
        result = self.search(card(101), "<main>No products found</main>")
        self.assertEqual(CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual("page_limit", result.stop_reason)
        self.assertEqual(["101"], [product["id"] for product in result.products])
        self.assertEqual("Hot Wheels Comet", result.products[0]["title"])
        self.assertEqual("₹149", result.products[0]["price"])
        self.assertEqual("unknown", result.products[0]["stock_status"])
        self.assertFalse(result.skipped_candidates)
        self.assertEqual(1, self.scraper.session.get.call_count)
        self.assertNotIn("&page=", self.scraper.session.get.call_args.args[0])

    def test_one_sample_deduplicates_numeric_id_across_slugs(self):
        result = self.search(
            card(101) + card(101, "renamed") + card(202, "racer", "Hot Wheels Racer"),
            "<main>No products found</main>",
        )
        self.assertEqual(CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual(["101", "202"], [product["id"] for product in result.products])
        self.assertEqual(1, self.scraper.session.get.call_count)

    def test_malformed_container_keeps_sample_partial(self):
        result = self.search(card(101) + card(303, malformed=True))
        self.assertEqual(CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual(["101"], [product["id"] for product in result.products])
        self.assertTrue(result.skipped_candidates)
        self.assertEqual("page_limit", result.stop_reason)

    def test_plain_link_fallback_uses_visible_title(self):
        result = self.search(
            '<main><a href="/hotwheels/fallback/404/product-detail">'
            'Hot Wheels Fallback</a></main>',
            "<main>No products found</main>",
        )
        self.assertEqual(CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual(["404"], [product["id"] for product in result.products])
        self.assertEqual("Hot Wheels Fallback", result.products[0]["title"])
        self.assertEqual(1, self.scraper.session.get.call_count)

    def test_generic_empty_marker_is_partial_and_one_request(self):
        result = self.search("<main>No products found</main>", card(202))
        self.assertEqual(CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual([], result.products)
        self.assertEqual("reported_empty_page", result.stop_reason)
        self.assertEqual(1, self.scraper.session.get.call_count)

    def test_protocol_relative_and_external_image_urls(self):
        result = self.search(
            card(101, image_src="//cdn.firstcry.com/a.jpg") +
            card(202, "other", "Hot Wheels Other", image_src="//evil.example/a.jpg") +
            card(303, "third", "Hot Wheels Third", image_src="/safe.jpg") +
            card(404, "fourth", "Hot Wheels Fourth",
                 image_src="https://www.firstcry.com.evil.example/bad.jpg")
        )
        self.assertEqual(CatalogSearchStatus.PARTIAL, result.status)
        self.assertEqual([
            "https://cdn.firstcry.com/a.jpg", "",
            "https://www.firstcry.com/safe.jpg", "",
        ], [product["image_url"] for product in result.products])
        self.assertEqual(1, self.scraper.session.get.call_count)

    def test_installed_requests_transport_exceptions_retry_once(self):
        for error in (requests.exceptions.Timeout("slow"),
                      requests.exceptions.ConnectionError("offline")):
            with self.subTest(error=type(error).__name__):
                self.scraper = FirstCryScraper()
                self.scraper.session.get = Mock(side_effect=[error, Response(card(101))])
                result = self.scraper.search_hotwheels()
                self.assertEqual(CatalogSearchStatus.PARTIAL, result.status)
                self.assertEqual(["101"], [product["id"] for product in result.products])
                self.assertEqual(2, self.scraper.session.get.call_count)


if __name__ == "__main__":
    unittest.main()
