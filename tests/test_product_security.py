import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP))

from product_validation import (  # noqa: E402
    ProductInputError,
    normalize_title,
    safe_firstcry_get,
    validate_firstcry_url,
    validate_pincode,
    validate_product,
)


VALID_URL = "https://www.firstcry.com/hot-wheels/test-car/123/product-detail"


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class ProductValidationTests(unittest.TestCase):
    def test_valid_product_is_normalized(self):
        product = validate_product("  Hot   Wheels  Car ", VALID_URL + "?utm=test", "400001")
        self.assertEqual("Hot Wheels Car", product.title)
        self.assertEqual(VALID_URL, product.url)

    def test_title_and_pincode_limits_are_strict(self):
        self.assertEqual("A B", normalize_title("  A   B  "))
        for title in ("", "x" * 121, "bad\nheader"):
            with self.subTest(title=title):
                with self.assertRaises(ProductInputError):
                    normalize_title(title)
        for pincode in ("40001", "4000011", "\u0664\u0660\u0660\u0660\u0660\u0661", "40A001"):
            with self.subTest(pincode=pincode):
                with self.assertRaises(ProductInputError):
                    validate_pincode(pincode)

    def test_ssrf_and_parser_bypass_urls_are_rejected(self):
        unsafe = [
            "http://www.firstcry.com/hot-wheels/x/1/product-detail",
            "https://user@www.firstcry.com/hot-wheels/x/1/product-detail",
            "https://firstcry.com/hot-wheels/x/1/product-detail",
            "https://www.firstcry.com.evil.test/hot-wheels/x/1/product-detail",
            "https://127.0.0.1/hot-wheels/x/1/product-detail",
            "https://169.254.169.254/latest/meta-data",
            "https://[::1]/hot-wheels/x/1/product-detail",
            "file:///etc/passwd",
            "https://www.firstcry.com:443/hot-wheels/x/1/product-detail",
            "https://www.firstcry.com/hot-wheels/x/1/product-detail#fragment",
            "https://www.firstcry.com/hot-wheels/%2f%2fevil.test/1/product-detail",
            "https://www.firstcry.com\\@evil.test/hot-wheels/x/1/product-detail",
            "https://www.firstcry.com/hot-wheels/x/1/not-a-product",
            "https://www.firstcry.com/hot-wheels//x/1/product-detail",
        ]
        for url in unsafe:
            with self.subTest(url=url):
                with self.assertRaises(ProductInputError):
                    validate_firstcry_url(url)

    def test_safe_get_follows_only_validated_firstcry_redirects(self):
        redirect = SimpleNamespace(
            status_code=302,
            headers={"Location": "/hot-wheels/new-car/456/product-detail"},
        )
        final = SimpleNamespace(status_code=200, headers={}, text="ok")
        client = FakeClient([redirect, final])

        response = safe_firstcry_get(client, VALID_URL, timeout=5)

        self.assertIs(final, response)
        self.assertEqual(2, len(client.calls))
        self.assertTrue(all(call[1]["allow_redirects"] is False for call in client.calls))

    def test_safe_get_blocks_redirect_before_external_request(self):
        for location in (
            "http://127.0.0.1/admin",
            "https://evil.test/collect",
            "https://169.254.169.254/latest/meta-data",
        ):
            client = FakeClient([
                SimpleNamespace(status_code=302, headers={"Location": location})
            ])
            with self.subTest(location=location):
                with self.assertRaises(ProductInputError):
                    safe_firstcry_get(client, VALID_URL)
                self.assertEqual(1, len(client.calls))

    def test_issue_workflow_exposes_actor_and_least_privilege_permissions(self):
        workflow = (ROOT / ".github" / "workflows" / "config-manager.yml").read_text()
        self.assertIn("ISSUE_ACTOR: ${{ github.event.sender.login }}", workflow)
        self.assertIn("REPOSITORY_OWNER: ${{ github.repository_owner }}", workflow)
        self.assertIn("contents: write", workflow)
        self.assertIn("issues: write", workflow)


if __name__ == "__main__":
    unittest.main()
