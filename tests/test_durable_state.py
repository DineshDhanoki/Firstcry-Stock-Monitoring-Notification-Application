import base64
import importlib.util
import json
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
dotenv_stub.load_dotenv = getattr(dotenv_stub, "load_dotenv", lambda: None)
sys.modules.setdefault("dotenv", dotenv_stub)

state_store = load_module("state_store", APP / "state_store.py")
monitor = load_module("monitor_durable_state_under_test", APP / "monitor.py")


class FakeGitHubRepository:
    """Small Contents API model shared by independent simulated runners."""

    def __init__(self):
        self.branch_exists = False
        self.content = None
        self.revision = None
        self.revision_number = 0
        self.fail_next_write = False

    def request(self, method, endpoint, payload=None, allow_not_found=False):
        if "/contents/" in endpoint and method == "GET":
            if self.content is None:
                return None
            return {"content": self.content, "sha": self.revision}

        if "/git/ref/heads/" in endpoint and method == "GET":
            if not self.branch_exists:
                return None
            return {"object": {"sha": "base-sha"}}

        if endpoint.endswith("/git/refs") and method == "POST":
            self.branch_exists = True
            return {"ref": payload["ref"]}

        if "/contents/" in endpoint and method == "PUT":
            if self.fail_next_write:
                self.fail_next_write = False
                raise state_store.StateStoreError("simulated API outage")
            supplied_revision = payload.get("sha")
            if self.revision is not None and supplied_revision != self.revision:
                raise state_store.StateConflictError("stale revision")
            if self.revision is None and supplied_revision is not None:
                raise state_store.StateConflictError("unexpected revision")
            self.revision_number += 1
            self.revision = f"revision-{self.revision_number}"
            self.content = payload["content"]
            return {"content": {"sha": self.revision}}

        if endpoint.endswith("/owner/repository") and method == "GET":
            return {"default_branch": "main"}

        raise AssertionError(f"Unexpected request: {method} {endpoint}")


def github_store(repository):
    store = state_store.GitHubStateStore(
        token="test-token",
        repository="owner/repository",
        base_sha="base-sha",
    )
    store._request = repository.request
    return store


class DurableStateTests(unittest.TestCase):
    def test_state_survives_independent_runner_instances(self):
        repository = FakeGitHubRepository()
        first_runner = github_store(repository)
        self.assertEqual({}, first_runner.load())
        first_runner.save({"product_400001": {"stock_status": "in_stock"}})

        clean_runner = github_store(repository)
        self.assertEqual(
            {"product_400001": {"stock_status": "in_stock"}},
            clean_runner.load(),
        )
        self.assertEqual(1, clean_runner.generation)

    def test_two_clean_monitor_runners_do_not_repeat_delivered_alert(self):
        repository = FakeGitHubRepository()
        config = {
            "products": [
                {
                    "id": "product",
                    "title": "Test product",
                    "url": "https://www.firstcry.com/product/1",
                    "pincode": "400001",
                }
            ],
            "delay_between_requests": 0,
        }
        monitor.load_yaml = Mock(return_value=config)
        monitor.fetch_html = Mock(return_value="<button>Add to cart</button>")
        monitor.send_telegram = Mock(return_value=True)
        monitor.time.sleep = Mock()

        with patch.dict(
            os.environ,
            {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"},
            clear=True,
        ):
            monitor._state_store = github_store(repository)
            monitor.run_monitor()
            monitor._state_store = github_store(repository)
            monitor.run_monitor()

        monitor.send_telegram.assert_called_once()
        final_state = github_store(repository).load()
        self.assertTrue(
            final_state["product_400001"]["delivery"]["telegram"]["delivered"]
        )

    def test_stale_writer_cannot_overwrite_newer_state(self):
        repository = FakeGitHubRepository()
        initial = github_store(repository)
        initial.load()
        initial.save({"product": {"stock_status": "out_of_stock"}})

        runner_one = github_store(repository)
        runner_two = github_store(repository)
        runner_one.load()
        runner_two.load()
        runner_one.save({"product": {"stock_status": "in_stock"}})

        with self.assertRaises(state_store.StateConflictError):
            runner_two.save(
                {"product": {"stock_status": "out_of_stock", "writer": "stale"}}
            )

        verifier = github_store(repository)
        self.assertEqual(
            "in_stock",
            verifier.load()["product"]["stock_status"],
        )

    def test_failed_write_preserves_last_good_remote_generation(self):
        repository = FakeGitHubRepository()
        writer = github_store(repository)
        writer.load()
        writer.save({"product": {"stock_status": "out_of_stock"}})
        last_good_content = repository.content
        last_good_revision = repository.revision

        repository.fail_next_write = True
        with self.assertRaises(state_store.StateStoreError):
            writer.save({"product": {"stock_status": "in_stock"}})

        self.assertEqual(last_good_content, repository.content)
        self.assertEqual(last_good_revision, repository.revision)

    def test_unchanged_state_does_not_create_an_extra_commit(self):
        repository = FakeGitHubRepository()
        writer = github_store(repository)
        state = {}
        writer.load()
        writer.save(state)
        self.assertEqual(0, repository.revision_number)

        state["product"] = {"stock_status": "in_stock"}
        writer.save(state)
        writer.save(state)
        self.assertEqual(1, repository.revision_number)

    def test_unknown_schema_is_rejected_instead_of_resetting_state(self):
        repository = FakeGitHubRepository()
        repository.branch_exists = True
        repository.revision = "revision-1"
        repository.content = base64.b64encode(
            json.dumps(
                {"schema_version": 999, "generation": 1, "state": {}}
            ).encode("utf-8")
        ).decode("ascii")

        with self.assertRaisesRegex(state_store.StateStoreError, "Unsupported"):
            github_store(repository).load()

    def test_line_wrapped_github_base64_is_accepted(self):
        repository = FakeGitHubRepository()
        raw = state_store.encode_envelope(
            {"product": {"stock_status": "in_stock"}},
            generation=1,
        )
        encoded = base64.b64encode(raw).decode("ascii")
        repository.branch_exists = True
        repository.revision = "revision-1"
        repository.content = "\n".join(
            encoded[index : index + 60] for index in range(0, len(encoded), 60)
        )

        loaded = github_store(repository).load()

        self.assertEqual("in_stock", loaded["product"]["stock_status"])

    def test_local_store_round_trip_uses_valid_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            store = state_store.LocalStateStore(path)
            state = {"product": {"stock_status": "out_of_stock"}}
            store.save(state)
            self.assertEqual(state, store.load())
            self.assertEqual([], list(path.parent.glob("*.tmp")))

    def test_github_backend_requires_hosted_credentials(self):
        with patch.dict(
            os.environ,
            {"MONITOR_STATE_BACKEND": "github"},
            clear=True,
        ):
            with self.assertRaisesRegex(state_store.StateStoreError, "GITHUB_TOKEN"):
                state_store.create_state_store("state.json")

    def test_workflow_serializes_all_scheduled_and_manual_runs(self):
        workflow = (ROOT / ".github" / "workflows" / "monitor.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("group: hotwheels-monitor-state", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertIn("MONITOR_STATE_BACKEND: github", workflow)
        self.assertIn("permissions:\n  contents: write", workflow)
        self.assertIn("python monitor.py --ci", workflow)


if __name__ == "__main__":
    unittest.main()
