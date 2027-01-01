import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP))

from stock_status import (  # noqa: E402
    StockStatus,
    classify_stock_html,
    classify_stock_text,
    stock_emoji,
    stock_label,
)
from config_validation import ConfigValidationError  # noqa: E402
import config_validation  # noqa: E402


class StockClassifierTests(unittest.TestCase):
    def test_positive_purchase_signal_is_in_stock(self):
        result = classify_stock_html("<main><button>Add to cart</button></main>")
        self.assertEqual(StockStatus.IN_STOCK, result.status)
        self.assertEqual("in_stock_signal", result.reason)

    def test_explicit_unavailable_signal_is_out_of_stock(self):
        result = classify_stock_html("<main>Currently unavailable — Notify me</main>")
        self.assertEqual(StockStatus.OUT_OF_STOCK, result.status)
        self.assertEqual("out_of_stock_signal", result.reason)

    def test_challenge_page_is_unknown_even_if_hidden_script_contains_buy_text(self):
        html = (
            "<main>Verify you are human</main>"
            "<script>const label = 'Add to cart';</script>"
        )
        result = classify_stock_html(html)
        self.assertEqual(StockStatus.UNKNOWN, result.status)
        self.assertEqual("blocked_or_error_page", result.reason)

    def test_block_marker_wins_over_visible_purchase_signal(self):
        result = classify_stock_text("Access denied. Add to cart")
        self.assertEqual(StockStatus.UNKNOWN, result.status)

    def test_out_of_stock_marker_wins_over_purchase_signal(self):
        result = classify_stock_text("Out of stock. Related item: Add to cart")
        self.assertEqual(StockStatus.OUT_OF_STOCK, result.status)

    def test_maintenance_generic_and_empty_pages_are_unknown(self):
        fixtures = [
            ("<h1>Service unavailable</h1>", "blocked_or_error_page"),
            ("<h1>Hot Wheels product details</h1>", "no_known_stock_signal"),
            ("", "empty_page"),
        ]
        for html, reason in fixtures:
            with self.subTest(reason=reason):
                result = classify_stock_html(html)
                self.assertEqual(StockStatus.UNKNOWN, result.status)
                self.assertEqual(reason, result.reason)

    def test_unknown_has_honest_user_facing_label(self):
        self.assertEqual("❔", stock_emoji("unknown"))
        self.assertEqual("Unknown — could not verify", stock_label("unexpected-value"))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


requests_stub = sys.modules.get("requests") or types.ModuleType("requests")
requests_stub.get = getattr(requests_stub, "get", lambda *_args, **_kwargs: None)
requests_stub.post = getattr(requests_stub, "post", lambda *_args, **_kwargs: None)
sys.modules.setdefault("requests", requests_stub)

yaml_stub = sys.modules.get("yaml") or types.ModuleType("yaml")
yaml_stub.safe_load = getattr(yaml_stub, "safe_load", lambda _handle: {})
yaml_stub.safe_dump = getattr(yaml_stub, "safe_dump", lambda *_args, **_kwargs: None)
sys.modules.setdefault("yaml", yaml_stub)

dotenv_stub = sys.modules.get("dotenv") or types.ModuleType("dotenv")
dotenv_stub.load_dotenv = getattr(dotenv_stub, "load_dotenv", lambda **_kwargs: None)
sys.modules.setdefault("dotenv", dotenv_stub)

monitor_module = load_module("monitor_under_test", APP / "monitor.py")


class MonitorRequestBoundaryTests(unittest.TestCase):
    def test_invalid_config_exits_nonzero_before_monitoring(self):
        error = monitor_module.ConfigValidationError(("products: invalid",))
        with patch.object(sys, "argv", ["monitor.py", "--ci"]):
            with patch.object(monitor_module, "run_monitor", side_effect=error):
                self.assertEqual(2, monitor_module.main())

    def test_startup_config_load_reports_all_semantic_errors(self):
        invalid = {
            "products": [
                {"id": "one", "title": "One", "url": "", "pincode": "1"},
                {"id": "two", "title": "Two", "url": "bad", "pincode": "2"},
            ]
        }
        with tempfile.NamedTemporaryFile() as config_file:
            with patch.object(
                config_validation, "_load_yaml_with_unique_keys", return_value=invalid
            ):
                with self.assertRaisesRegex(ConfigValidationError, "4 error") as raised:
                    monitor_module.load_yaml(config_file.name)

        message = str(raised.exception)
        self.assertIn("products[0].url", message)
        self.assertIn("products[1].pincode", message)

    def test_invalid_config_url_never_reaches_requests(self):
        with patch.object(monitor_module.requests, "get") as request:
            result = monitor_module.fetch_html("http://127.0.0.1/admin", "400001")

        self.assertIsNone(result)
        request.assert_not_called()

    def test_final_fetch_disables_automatic_redirects(self):
        response = Mock(status_code=200, text="ok", headers={})
        response.raise_for_status = Mock()
        with patch.object(monitor_module.requests, "get", return_value=response) as request:
            result = monitor_module.fetch_html(
                "https://www.firstcry.com/hot-wheels/test/1/product-detail",
                "400001",
            )

        self.assertEqual("ok", result)
        self.assertFalse(request.call_args.kwargs["allow_redirects"])


class MonitorUnknownStateTests(unittest.TestCase):
    def test_unknown_page_preserves_last_known_state_and_sends_nothing(self):
        state = {"p1_400001": {"stock_status": "out_of_stock"}}
        saved_states = []
        monitor_module.load_yaml = Mock(
            return_value={
                "products": [
                    {
                        "id": "p1",
                        "title": "Test product",
                        "url": "https://www.firstcry.com/product/1",
                        "pincode": "400001",
                    }
                ],
                "delay_between_requests": 0,
            }
        )
        monitor_module.load_state = Mock(return_value=state)
        monitor_module.save_state = Mock(side_effect=lambda value: saved_states.append(value.copy()))
        monitor_module.fetch_html = Mock(return_value="<h1>Verify you are human</h1>")
        monitor_module.send_telegram = Mock()
        monitor_module.send_email = Mock()
        monitor_module.send_whatsapp = Mock()
        monitor_module.time.sleep = Mock()

        with patch.dict(os.environ, {}, clear=True):
            monitor_module.run_monitor()

        self.assertEqual(
            {"p1_400001": {"stock_status": "out_of_stock"}},
            state,
        )
        self.assertEqual([state], saved_states)
        monitor_module.send_telegram.assert_not_called()
        monitor_module.send_email.assert_not_called()
        monitor_module.send_whatsapp.assert_not_called()

    def test_legacy_boolean_state_is_migrated_for_comparison(self):
        self.assertEqual(
            StockStatus.IN_STOCK,
            monitor_module.previous_stock_status({"in_stock": True}),
        )
        self.assertEqual(
            StockStatus.OUT_OF_STOCK,
            monitor_module.previous_stock_status({"in_stock": False}),
        )


if __name__ == "__main__":
    unittest.main()
