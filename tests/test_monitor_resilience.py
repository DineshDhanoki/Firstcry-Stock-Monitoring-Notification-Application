"""Offline deterministic checks for monitoring retries and run health."""

import os
import sys
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


APP = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP))
import monitor


URL = "https://www.firstcry.com/hot-wheels/car/1/product-detail"


class Response:
    headers = {}

    def __init__(self, status, text="<p>Out of stock</p>", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FetchRetryTests(unittest.TestCase):
    def fetch(self, responses):
        session = Mock()
        session.get.side_effect = responses
        sleeps = []
        with patch.object(monitor.time, "monotonic", return_value=100):
            html = monitor.fetch_html(URL, "400001", session=session,
                                      deadline=200, sleep=sleeps.append,
                                      jitter=lambda: 0)
        return html, session, sleeps

    def test_retry_after_429_then_success(self):
        html, session, sleeps = self.fetch([
            Response(429, headers={"Retry-After": "3"}), Response(200),
        ])
        self.assertIn("Out of stock", html)
        self.assertEqual([3], sleeps)
        self.assertEqual(2, session.get.call_count)

    def test_502_503_and_timeout_retry_within_three_attempts(self):
        for responses in (
            [Response(502), Response(503), Response(200)],
            [TimeoutError("slow"), Response(200)],
        ):
            with self.subTest(responses=responses):
                html, session, sleeps = self.fetch(responses)
                self.assertIsNotNone(html)
                self.assertEqual(len(responses), session.get.call_count)
                self.assertEqual(len(responses) - 1, len(sleeps))

    def test_permanent_4xx_does_not_retry(self):
        html, session, sleeps = self.fetch([Response(404), Response(200)])
        self.assertIsNone(html)
        self.assertEqual(1, session.get.call_count)
        self.assertEqual([], sleeps)

    def test_exhaustion_and_jitter_bounds(self):
        html, session, sleeps = self.fetch([Response(503)] * 3)
        self.assertIsNone(html)
        self.assertEqual(3, session.get.call_count)
        self.assertEqual([1, 2], sleeps)
        self.assertEqual(1.0, monitor.fetch_retry_delay(0, jitter=lambda: -1))
        self.assertEqual(1.25, monitor.fetch_retry_delay(0, jitter=lambda: 9))
        self.assertEqual(10, monitor.fetch_retry_delay(9, "999", jitter=lambda: 1))
        self.assertIsNone(monitor.retry_after_seconds("nan"))
        self.assertEqual(2, monitor.retry_after_seconds(
            "Wed, 01 Jan 2025 00:00:02 GMT",
            now=datetime(2025, 1, 1, tzinfo=timezone.utc),
        ))

    def test_expired_deadline_makes_no_request(self):
        session = Mock()
        with patch.object(monitor.time, "monotonic", return_value=100):
            self.assertIsNone(monitor.fetch_html(URL, "400001", session=session,
                                                  deadline=100))
        session.get.assert_not_called()

    def test_unhonorable_retry_after_stops_this_fetch_without_sleep(self):
        session = Mock()
        session.get.side_effect = [Response(429, headers={"Retry-After": "60"}), Response(200)]
        sleeps = []
        with patch.object(monitor.time, "monotonic", return_value=100):
            with self.assertRaises(monitor.RetailerBackoffRequired):
                monitor.fetch_html(URL, "400001", session=session,
                                   deadline=200, sleep=sleeps.append)
        self.assertEqual(1, session.get.call_count)
        self.assertEqual([], sleeps)

    def test_retry_after_exceeding_remaining_budget_is_deferred(self):
        session = Mock()
        session.get.return_value = Response(503, headers={"Retry-After": "5"})
        with patch.object(monitor.time, "monotonic", return_value=100):
            with self.assertRaises(monitor.RetailerBackoffRequired):
                monitor.fetch_html(URL, "400001", session=session, deadline=103)
        self.assertEqual(1, session.get.call_count)

    def test_overflowing_valid_retry_after_never_retries_or_sleeps(self):
        huge = "9" * 400
        self.assertEqual(float("inf"), monitor.retry_after_seconds(huge))
        self.assertIsNone(monitor.retry_after_seconds("Infinity"))
        session = Mock()
        session.get.side_effect = [Response(429, headers={"Retry-After": huge}),
                                   Response(200)]
        sleeps = []
        with patch.object(monitor.time, "monotonic", return_value=100):
            with self.assertRaises(monitor.RetailerBackoffRequired):
                monitor.fetch_html(URL, "400001", session=session,
                                   deadline=200, sleep=sleeps.append)
        self.assertEqual(1, session.get.call_count)
        self.assertEqual([], sleeps)


class MonitorHealthTests(unittest.TestCase):
    def setUp(self):
        self.config = {"products": [
            {"id": str(i), "title": f"Car {i}", "url": URL, "pincode": "400001"}
            for i in range(3)
        ], "delay_between_requests": 0}

    def run_with_pages(self, pages):
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor, "fetch_html", side_effect=pages) as fetch, \
             patch.object(monitor.requests, "Session") as session, \
             patch.object(monitor, "load_dotenv"), \
             patch.object(monitor.time, "sleep"), \
             patch.dict(os.environ, {}, clear=True):
            health = monitor.run_monitor()
        return health, fetch, session

    def test_counts_and_single_session_per_run(self):
        health, fetch, session = self.run_with_pages([
            "<p>Out of stock</p>", "<h1>Unknown page</h1>",
            "<p>Out of stock</p>",
        ])
        self.assertEqual((3, 2, 1, 0, True),
                         (health.checked, health.succeeded, health.unknown,
                          health.not_checked, health.healthy))
        session.assert_called_once()
        clients = [call.kwargs["session"] for call in fetch.call_args_list]
        self.assertTrue(all(client is clients[0] for client in clients))

    def test_empty_watchlist_fails_ci_without_changing_saved_state(self):
        self.config["products"] = []
        state = {"p1_400001": {"stock_status": "in_stock", "delivery": {
            "telegram": {"delivered": False, "attempts": 2}}}}
        original = {key: dict(value) for key, value in state.items()}
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value=state) as load_state, \
             patch.object(monitor, "save_state") as save, \
             patch.object(monitor.requests, "Session") as session, \
             patch.object(monitor, "load_dotenv"), \
             patch.dict(os.environ, {}, clear=True), \
             self.assertLogs(level="INFO") as logs:
            health = monitor.run_monitor()
            with patch.object(sys, "argv", ["monitor.py", "--ci"]):
                self.assertEqual(3, monitor.main())
        self.assertEqual(original, state)
        load_state.assert_not_called()
        save.assert_not_called()
        session.assert_not_called()
        self.assertEqual((0, 0, 0, 0, 0, 0, False),
                         (health.checked, health.in_stock, health.out_of_stock,
                          health.unknown, health.unattempted, health.succeeded,
                          health.healthy))
        self.assertIn("add at least one validated product", "\n".join(logs.output))

    def test_test_notification_mode_works_with_empty_watchlist(self):
        self.config["products"] = []
        self.config["telegram"] = {"bot_token": "test-token", "chat_id": "test-chat"}
        state = {"p1_400001": {"stock_status": "in_stock"}}
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value=state), \
             patch.object(monitor, "save_state") as save, \
             patch.object(monitor, "send_telegram", return_value=True) as send, \
             patch.object(monitor.requests, "Session") as session, \
             patch.object(monitor, "load_dotenv"), \
             patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(monitor.run_monitor(test_mode=True))
            with patch.object(sys, "argv", ["monitor.py", "--test"]):
                self.assertEqual(0, monitor.main())
        self.assertEqual(2, send.call_count)
        self.assertIn("p1_400001", state)
        save.assert_not_called()
        session.assert_not_called()

    def test_mixed_known_and_unknown_counts_preserve_threshold(self):
        with self.assertLogs(level="INFO") as logs:
            health, _, _ = self.run_with_pages([
                "<button>Add to cart</button>", "<p>Out of stock</p>", None,
            ])
        self.assertEqual((3, 1, 1, 1, 0, 2, True),
                         (health.checked, health.in_stock, health.out_of_stock,
                          health.unknown, health.unattempted, health.succeeded,
                          health.healthy))
        self.assertIn("in_stock=1 out_of_stock=1 unknown=1 unattempted=0 classified=2",
                      "\n".join(logs.output))

    def test_all_checks_fail_is_unhealthy_and_ci_exits_nonzero(self):
        health, _, _ = self.run_with_pages([None, None, None])
        self.assertEqual((3, 0, 0, 0, 3, 0, False),
                         (health.checked, health.succeeded, health.in_stock,
                          health.out_of_stock, health.unknown, health.unattempted,
                          health.healthy))
        with patch.object(sys, "argv", ["monitor.py", "--ci"]), \
             patch.object(monitor, "run_monitor", return_value=health):
            self.assertEqual(3, monitor.main())

    def test_run_deadline_counts_unattempted_products(self):
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor, "fetch_html", return_value="<p>Out of stock</p>"), \
             patch.object(monitor.requests, "Session"), \
             patch.object(monitor.time, "sleep"), \
             patch.object(monitor.time, "monotonic", side_effect=[0, 0, 999, 999]), \
             patch.dict(os.environ, {}, clear=True):
            health = monitor.run_monitor()
        self.assertEqual((1, 1, 0, 2, False),
                         (health.checked, health.succeeded, health.unknown,
                          health.not_checked, health.healthy))
        self.assertEqual((0, 1, 2),
                         (health.in_stock, health.out_of_stock, health.unattempted))

    def test_deadline_before_first_check_is_unhealthy_and_actionable(self):
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor, "fetch_html") as fetch, \
             patch.object(monitor.requests, "Session"), \
             patch.object(monitor, "load_dotenv"), \
             patch.object(monitor.time, "monotonic", side_effect=[0, 999]), \
             patch.dict(os.environ, {}, clear=True), \
             self.assertLogs(level="INFO") as logs:
            health = monitor.run_monitor()
        fetch.assert_not_called()
        self.assertEqual((0, 0, 0, 0, 3, False),
                         (health.checked, health.in_stock, health.out_of_stock,
                          health.unknown, health.unattempted, health.healthy))
        self.assertIn("No product checks ran before the monitor deadline",
                      "\n".join(logs.output))

    def test_failed_check_still_observes_inter_product_pacing(self):
        self.config["delay_between_requests"] = 7
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor, "fetch_html", side_effect=[None, None, None]), \
             patch.object(monitor.requests, "Session"), \
             patch.object(monitor.time, "sleep") as sleep, \
             patch.dict(os.environ, {}, clear=True):
            monitor.run_monitor()
        self.assertEqual([7, 7, 7], [call.args[0] for call in sleep.call_args_list])

    def test_unhonorable_server_delay_stops_later_products_and_fails_health(self):
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor, "fetch_html",
                          side_effect=monitor.RetailerBackoffRequired("wait")) as fetch, \
             patch.object(monitor.requests, "Session"), \
             patch.object(monitor.time, "sleep") as sleep, \
             patch.dict(os.environ, {}, clear=True):
            health = monitor.run_monitor()
        self.assertEqual(1, fetch.call_count)
        self.assertEqual((1, 0, 1, 2, False, True),
                         (health.checked, health.succeeded, health.unknown,
                          health.not_checked, health.healthy, health.deferred))
        sleep.assert_not_called()

    def test_overflowing_retry_after_stops_next_product(self):
        self.config["products"] = self.config["products"][:2]
        huge = "9" * 400
        client = Mock()
        client.get.side_effect = [Response(429, headers={"Retry-After": huge}),
                                  Response(200)]
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor.requests, "Session", return_value=client), \
             patch.object(monitor, "load_dotenv"), \
             patch.object(monitor.time, "sleep") as sleep, \
             patch.dict(os.environ, {}, clear=True):
            health = monitor.run_monitor()
        self.assertEqual(1, client.get.call_count)
        sleep.assert_not_called()
        self.assertEqual((1, 0, 0, 0, 1, 1, False, True),
                         (health.checked, health.succeeded, health.in_stock,
                          health.out_of_stock, health.unknown, health.unattempted,
                          health.healthy, health.deferred))

    def run_with_final_retry_after(self, retry_after, *, budget=480, date_now=None):
        self.config["products"] = self.config["products"][:2]
        self.config["delay_between_requests"] = 3
        clock = FakeClock()
        request_times = []
        responses = iter([Response(503), Response(503),
                          Response(429, headers={"Retry-After": retry_after}),
                          Response(200)])
        client = Mock()

        def get(*_args, **_kwargs):
            request_times.append(clock.now)
            return next(responses)

        client.get.side_effect = get
        date_context = (patch.object(
            monitor, "utc_now", side_effect=lambda: date_now + timedelta(seconds=clock.now)
        ) if date_now else nullcontext())
        with patch.object(monitor, "load_yaml", return_value=self.config), \
             patch.object(monitor, "load_state", return_value={}), \
             patch.object(monitor, "save_state"), \
             patch.object(monitor.requests, "Session", return_value=client), \
             patch.object(monitor.time, "monotonic", clock.monotonic), \
             patch.object(monitor.time, "sleep", clock.sleep), \
             patch.object(monitor.random, "random", return_value=0), \
             patch.object(monitor, "RUN_DEADLINE_SECONDS", budget), \
             date_context, \
             patch.dict(os.environ, {}, clear=True):
            health = monitor.run_monitor()
        return health, request_times, clock.sleeps, client

    def test_final_429_seconds_waits_before_next_product(self):
        health, times, sleeps, client = self.run_with_final_retry_after("9")
        self.assertEqual([0, 1, 3, 15], times)
        self.assertEqual([1, 2, 9, 3, 3], sleeps)
        self.assertEqual((2, 1, 1, 0, True, False),
                         (health.checked, health.succeeded, health.unknown,
                          health.not_checked, health.healthy, health.deferred))
        self.assertEqual(4, client.get.call_count)

    def test_final_429_http_date_waits_before_next_product(self):
        date_now = datetime(2025, 1, 1, tzinfo=timezone.utc)
        health, times, sleeps, _ = self.run_with_final_retry_after(
            "Wed, 01 Jan 2025 00:00:12 GMT", date_now=date_now)
        self.assertEqual([0, 1, 3, 15], times)
        self.assertIn(9, sleeps)
        self.assertEqual((1, 1, True),
                         (health.succeeded, health.unknown, health.healthy))

    def test_final_429_above_cap_or_deadline_stops_other_products(self):
        date_now = datetime(2025, 1, 1, tzinfo=timezone.utc)
        for retry_after, budget, now in (
            ("11", 480, None), ("9", 10, None),
            ("Wed, 01 Jan 2025 00:00:15 GMT", 480, date_now),
            ("Wed, 01 Jan 2025 00:00:12 GMT", 10, date_now),
        ):
            with self.subTest(retry_after=retry_after, budget=budget):
                health, times, sleeps, client = self.run_with_final_retry_after(
                    retry_after, budget=budget, date_now=now)
                self.assertEqual([0, 1, 3], times)
                self.assertEqual([1, 2], sleeps)
                self.assertEqual(3, client.get.call_count)
                self.assertEqual((1, 0, 1, 1, False, True),
                                 (health.checked, health.succeeded, health.unknown,
                                  health.not_checked, health.healthy, health.deferred))


if __name__ == "__main__":
    unittest.main()
