"""Exercise monitor retry logic with installed requests types, without network."""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests

APP = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP))
import monitor

URL = "https://www.firstcry.com/hot-wheels/car/1/product-detail"


def response(status, retry_after=None):
    item = requests.Response()
    item.status_code = status
    item._content = b"<p>Out of stock</p>"
    if retry_after is not None:
        item.headers["Retry-After"] = retry_after
    return item


class InstalledRequestsTests(unittest.TestCase):
    def test_real_response_429_retry_after_then_success(self):
        client = Mock()
        client.get.side_effect = [response(429, "2"), response(200)]
        sleeps = []
        with patch.object(monitor.time, "monotonic", return_value=100):
            html = monitor.fetch_html(URL, "400001", session=client,
                                      deadline=200, sleep=sleeps.append,
                                      jitter=lambda: 0)
        self.assertIn("Out of stock", html)
        self.assertEqual([2], sleeps)
        self.assertEqual(2, client.get.call_count)

    def test_real_requests_timeout_and_permanent_4xx(self):
        client = Mock()
        client.get.side_effect = [requests.exceptions.Timeout("simulated"), response(200)]
        with patch.object(monitor.time, "monotonic", return_value=100):
            html = monitor.fetch_html(URL, "400001", session=client,
                                      deadline=200, sleep=lambda _delay: None,
                                      jitter=lambda: 0)
        self.assertIsNotNone(html)
        self.assertEqual(2, client.get.call_count)
        client.get.reset_mock(side_effect=True)
        client.get.side_effect = [response(404), response(200)]
        with patch.object(monitor.time, "monotonic", return_value=100):
            self.assertIsNone(monitor.fetch_html(URL, "400001", session=client,
                                                  deadline=200))
        self.assertEqual(1, client.get.call_count)

    def test_real_requests_connection_error_retries_with_same_session(self):
        client = Mock()
        client.get.side_effect = [requests.exceptions.ConnectionError("simulated"),
                                  response(200)]
        sleeps = []
        with patch.object(monitor.time, "monotonic", return_value=100):
            html = monitor.fetch_html(URL, "400001", session=client,
                                      deadline=200, sleep=sleeps.append,
                                      jitter=lambda: 0)
        self.assertIn("Out of stock", html)
        self.assertEqual([1], sleeps)
        self.assertEqual(2, client.get.call_count)
        self.assertTrue(all(call.kwargs["allow_redirects"] is False
                            for call in client.get.call_args_list))

    def test_real_response_long_retry_after_defers_without_followup(self):
        client = Mock()
        client.get.side_effect = [response(429, "120"), response(200)]
        with patch.object(monitor.time, "monotonic", return_value=100):
            with self.assertRaises(monitor.RetailerBackoffRequired):
                monitor.fetch_html(URL, "400001", session=client, deadline=200)
        self.assertEqual(1, client.get.call_count)

    def run_final_real_429(self, retry_after, budget=480):
        clock = [0.0]
        request_times = []
        sleeps = []
        responses = iter([response(503), response(503),
                          response(429, retry_after),
                          response(200)])
        client = Mock()

        def get(*_args, **_kwargs):
            request_times.append(clock[0])
            return next(responses)

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        client.get.side_effect = get
        products = [{"id": str(i), "title": f"Car {i}", "url": URL,
                     "pincode": "400001"} for i in range(2)]
        with patch.object(monitor, "load_yaml", return_value={
                 "products": products, "delay_between_requests": 3}), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor.requests, "Session", return_value=client), \
             patch.object(monitor.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(monitor.time, "sleep", side_effect=sleep), \
             patch.object(monitor.random, "random", return_value=0), \
             patch.object(monitor, "RUN_DEADLINE_SECONDS", budget), \
             patch.object(monitor, "load_dotenv"), \
             patch.object(monitor, "utc_now", side_effect=lambda:
                          datetime(2025, 1, 1, tzinfo=timezone.utc) +
                          timedelta(seconds=clock[0])), \
             patch.dict(os.environ, {}, clear=True):
            health = monitor.run_monitor()
        return health, request_times, sleeps, client

    def test_final_real_429_seconds_and_date_delay_next_product(self):
        for retry_after in ("9", "Wed, 01 Jan 2025 00:00:12 GMT"):
            with self.subTest(retry_after=retry_after):
                health, times, sleeps, client = self.run_final_real_429(retry_after)
                self.assertEqual([0, 1, 3, 15], times)
                self.assertEqual([1, 2, 9, 3, 3], sleeps)
                self.assertEqual(4, client.get.call_count)
                self.assertEqual((2, 1, 1, 0, True, False),
                                 (health.checked, health.succeeded, health.unknown,
                                  health.not_checked, health.healthy, health.deferred))

    def test_final_real_429_unhonorable_delay_defers_other_product(self):
        for retry_after, budget in (
            ("11", 480), ("9", 10),
            ("Wed, 01 Jan 2025 00:00:15 GMT", 480),
            ("Wed, 01 Jan 2025 00:00:12 GMT", 10),
        ):
            with self.subTest(retry_after=retry_after, budget=budget):
                health, times, sleeps, client = self.run_final_real_429(
                    retry_after, budget)
                self.assertEqual([0, 1, 3], times)
                self.assertEqual([1, 2], sleeps)
                self.assertEqual(3, client.get.call_count)
                self.assertEqual((1, 0, 1, 1, False, True),
                                 (health.checked, health.succeeded, health.unknown,
                                  health.not_checked, health.healthy, health.deferred))


if __name__ == "__main__":
    unittest.main()
