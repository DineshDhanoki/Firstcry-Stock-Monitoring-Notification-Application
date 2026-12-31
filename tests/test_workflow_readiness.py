"""A clean fork must not scrape with an empty or invalid watchlist."""

import contextlib
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "check_watchlist_ready", ROOT / "scripts" / "check_watchlist_ready.py"
)
readiness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(readiness)


class WorkflowReadinessTests(unittest.TestCase):
    def test_committed_empty_watchlist_skips_schedule_but_fails_manual_run(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            config = ROOT / "hotwheels-monitor" / "config.yaml"
            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule", "GITHUB_OUTPUT": str(output)}, clear=True), \
                 contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(0, readiness.main([str(config)]))
            self.assertIn("skipped", stdout.getvalue())
            self.assertEqual("ready=false\n", output.read_text(encoding="utf-8"))

            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_OUTPUT": str(output)}, clear=True), \
                 contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(3, readiness.main([str(config)]))
            self.assertIn("No products configured", stderr.getvalue())

    def test_valid_product_enables_monitor_without_network_request(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.yaml"
            config.write_text(
                "schema_version: 1\nproducts:\n"
                "  - id: toy-123456\n"
                "    title: Hot Wheels Test Car\n"
                "    url: https://www.firstcry.com/hot-wheels/test-car/123456/product-detail\n"
                "    pincode: '400001'\n"
                "delay_between_requests: 3\n", encoding="utf-8"
            )
            output = Path(directory) / "output"
            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule", "GITHUB_OUTPUT": str(output)}, clear=True), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, readiness.main([str(config)]))
            self.assertEqual("ready=true\n", output.read_text(encoding="utf-8"))

            with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "schedule", "GITHUB_OUTPUT": str(output)}, clear=True), \
                 contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(1, readiness.main([str(config)]))
            self.assertIn("No complete notification channel", stderr.getvalue())

            with patch.dict(os.environ, {
                "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "schedule",
                "GITHUB_OUTPUT": str(output), "TELEGRAM_BOT_TOKEN": "example-token",
                "TELEGRAM_CHAT_ID": "example-chat",
            }, clear=True), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, readiness.main([str(config)]))
            self.assertTrue(output.read_text(encoding="utf-8").endswith("ready=true\n"))

    def test_invalid_watchlist_fails_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.yaml"
            config.write_text("schema_version: 1\nproducts: [broken]\n", encoding="utf-8")
            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule"}, clear=True), \
                 contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(1, readiness.main([str(config)]))
            self.assertIn("Invalid watchlist", stderr.getvalue())

    def test_workflows_have_triggers_gates_and_bounded_execution(self):
        monitor = (ROOT / ".github/workflows/monitor.yml").read_text(encoding="utf-8")
        commands = (ROOT / ".github/workflows/config-manager.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "*/15 * * * *"', monitor)
        self.assertIn("workflow_dispatch:", monitor)
        self.assertIn("timeout-minutes: 10", monitor)
        self.assertIn("group: hotwheels-monitor-state", monitor)
        self.assertIn("id: watchlist", monitor)
        self.assertIn("if: steps.watchlist.outputs.ready == 'true'", monitor)
        self.assertIn("run: python monitor.py --ci", monitor)
        self.assertIn("types: [opened, edited]", commands)
        self.assertIn("ISSUE_COMMAND_ALLOWED_ACTORS", commands)
        self.assertIn("group: hotwheels-monitor-config", commands)
        self.assertIn("timeout-minutes: 10", commands)


if __name__ == "__main__":
    unittest.main()
