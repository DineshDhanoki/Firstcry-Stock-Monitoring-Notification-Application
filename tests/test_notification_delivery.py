import importlib.util
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "hotwheels-monitor"
sys.path.insert(0, str(APP))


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

monitor = load_module("monitor_delivery_under_test", APP / "monitor.py")


class NotificationDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        self.state = {"p1_400001": {"stock_status": "out_of_stock", "delivery": {}}}
        self.config = {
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
        monitor.load_yaml = Mock(side_effect=lambda: self.config)
        monitor.load_state = Mock(side_effect=lambda: self.state)
        monitor.save_state = Mock()
        monitor.fetch_html = Mock(return_value="<button>Add to cart</button>")
        monitor.send_telegram = Mock(return_value=True)
        monitor.send_email = Mock(return_value=True)
        monitor.send_whatsapp = Mock(return_value=True)
        monitor.utc_now = Mock(side_effect=lambda: self.now)
        monitor.time.sleep = Mock()

    def run_monitor(self):
        with patch.dict(os.environ, {}, clear=True):
            monitor.run_monitor()

    def enable_telegram(self):
        self.config["telegram"] = {"bot_token": "token", "chat_id": "chat"}

    def enable_email(self):
        self.config["smtp"] = {
            "host": "smtp.example.com",
            "port": 587,
            "username": "user",
            "password": "password",
            "from_email": "from@example.com",
            "to_emails": ["to@example.com"],
        }

    def enable_whatsapp(self):
        self.config["whatsapp"] = {
            "account_sid": "account",
            "auth_token": "token",
            "from_number": "whatsapp:+10000000000",
            "to_number": "whatsapp:+911234567890",
        }

    def test_total_failure_remains_pending_and_is_not_logged_as_sent(self):
        self.enable_telegram()
        monitor.send_telegram.return_value = False

        with self.assertLogs(level="INFO") as logs:
            self.run_monitor()

        record = self.state["p1_400001"]["delivery"]["telegram"]
        self.assertFalse(record["delivered"])
        self.assertEqual(1, record["attempts"])
        self.assertEqual("provider_rejected_or_unreachable", record["last_error"])
        self.assertIn("retry scheduled", "\n".join(logs.output))
        self.assertNotIn("Notification sent for", "\n".join(logs.output))
        monitor.save_state.assert_called()

    def test_successful_channel_is_not_repeated_while_failed_channel_recovers(self):
        self.enable_telegram()
        self.enable_email()
        monitor.send_telegram.return_value = True
        monitor.send_email.return_value = False

        self.run_monitor()

        self.assertTrue(self.state["p1_400001"]["delivery"]["telegram"]["delivered"])
        self.assertFalse(self.state["p1_400001"]["delivery"]["email"]["delivered"])
        monitor.send_telegram.reset_mock()
        monitor.send_email.reset_mock(return_value=True)
        monitor.send_email.return_value = True
        self.now += timedelta(seconds=monitor.RETRY_BASE_SECONDS)

        self.run_monitor()

        monitor.send_telegram.assert_not_called()
        monitor.send_email.assert_called_once()
        self.assertTrue(self.state["p1_400001"]["delivery"]["email"]["delivered"])
        self.assertEqual(2, self.state["p1_400001"]["delivery"]["email"]["attempts"])

    def test_backoff_skips_early_retry_and_retries_when_due(self):
        self.enable_telegram()
        monitor.send_telegram.return_value = False
        self.run_monitor()
        monitor.send_telegram.reset_mock()

        self.now += timedelta(seconds=monitor.RETRY_BASE_SECONDS - 1)
        self.run_monitor()
        monitor.send_telegram.assert_not_called()

        self.now += timedelta(seconds=1)
        monitor.send_telegram.return_value = True
        self.run_monitor()
        monitor.send_telegram.assert_called_once()
        self.assertTrue(self.state["p1_400001"]["delivery"]["telegram"]["delivered"])

    def test_no_channels_keeps_alert_pending_until_channel_is_configured(self):
        with self.assertLogs(level="ERROR") as logs:
            self.run_monitor()

        self.assertEqual({}, self.state["p1_400001"]["delivery"])
        self.assertIn("alert remains pending", "\n".join(logs.output))

        self.enable_telegram()
        self.run_monitor()

        monitor.send_telegram.assert_called_once()
        self.assertTrue(self.state["p1_400001"]["delivery"]["telegram"]["delivered"])

    def test_each_configured_channel_records_its_own_result(self):
        self.enable_telegram()
        self.enable_email()
        self.enable_whatsapp()
        monitor.send_email.return_value = False

        self.run_monitor()

        delivery = self.state["p1_400001"]["delivery"]
        self.assertTrue(delivery["telegram"]["delivered"])
        self.assertFalse(delivery["email"]["delivered"])
        self.assertTrue(delivery["whatsapp"]["delivered"])

    def test_provider_timeout_is_persisted_as_a_failure(self):
        self.enable_telegram()
        monitor.send_telegram.side_effect = TimeoutError("provider timed out")

        with self.assertLogs(level="ERROR") as logs:
            self.run_monitor()

        record = self.state["p1_400001"]["delivery"]["telegram"]
        self.assertFalse(record["delivered"])
        self.assertEqual(1, record["attempts"])
        self.assertIn("Unexpected notification sender failure", "\n".join(logs.output))

    def test_corrupt_attempt_counter_recovers_safely(self):
        record = {"attempts": "not-a-number", "delivered": False}

        updated, success = monitor.attempt_channel_delivery(
            lambda: False,
            record,
            self.now,
        )

        self.assertFalse(success)
        self.assertEqual(1, updated["attempts"])

    def test_out_of_stock_resets_delivery_for_next_restock_event(self):
        self.enable_telegram()
        self.run_monitor()
        self.assertTrue(self.state["p1_400001"]["delivery"]["telegram"]["delivered"])

        monitor.send_telegram.reset_mock()
        monitor.fetch_html.return_value = "<p>Out of stock</p>"
        self.run_monitor()
        self.assertEqual("out_of_stock", self.state["p1_400001"]["stock_status"])
        self.assertEqual({}, self.state["p1_400001"]["delivery"])

        monitor.fetch_html.return_value = "<button>Add to cart</button>"
        self.run_monitor()
        monitor.send_telegram.assert_called_once()

    def test_retry_delay_is_exponential_and_capped(self):
        self.assertEqual(60, monitor.retry_delay_seconds(1))
        self.assertEqual(120, monitor.retry_delay_seconds(2))
        self.assertEqual(3600, monitor.retry_delay_seconds(20))


if __name__ == "__main__":
    unittest.main()
