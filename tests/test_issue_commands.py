import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


github_stub = sys.modules.get("github") or types.ModuleType("github")
github_stub.Github = getattr(github_stub, "Github", object)
sys.modules.setdefault("github", github_stub)

yaml_stub = sys.modules.get("yaml") or types.ModuleType("yaml")
yaml_stub.safe_load = getattr(yaml_stub, "safe_load", lambda _value: {})
yaml_stub.safe_dump = getattr(yaml_stub, "safe_dump", lambda *_args, **_kwargs: "")
yaml_stub.YAMLError = getattr(yaml_stub, "YAMLError", ValueError)
sys.modules.setdefault("yaml", yaml_stub)

handler = load_module("issue_handler_under_test", ROOT / "scripts" / "issue_handler.py")

# The repository CI intentionally runs tests without installing application
# dependencies. JSON is valid YAML, so this deterministic codec isolates the
# command and repository integration behavior from a third-party parser.
handler.yaml = SimpleNamespace(
    safe_load=lambda value: json.loads(value),
    safe_dump=lambda value, sort_keys=False: json.dumps(
        value, indent=2, sort_keys=sort_keys
    ),
    YAMLError=getattr(yaml_stub, "YAMLError", ValueError),
)

_secure_handle_issue_event = handler.handle_issue_event


def authorized_handle_issue_event(repo, issue, issue_title, issue_body):
    return _secure_handle_issue_event(
        repo, issue, issue_title, issue_body,
        actor="owner", repository_owner="owner",
    )


handler.handle_issue_event = authorized_handle_issue_event


ADD_BODY = (
    "Title: Hot Wheels Test Car\n"
    "URL: https://www.firstcry.com/hot-wheels/test-car/123/product-detail\n"
    "Pincode: 400001"
)
REMOVE_BODY = (
    "URL: https://www.firstcry.com/hot-wheels/test-car/123/product-detail\n"
    "Pincode: 400001"
)


class FakeRepository:
    def __init__(self, products=None):
        self.config = {"products": list(products or []), "delay_between_requests": 3}
        self.requested_paths = []
        self.updates = []
        self.update_error = None

    def get_contents(self, path):
        self.requested_paths.append(path)
        return SimpleNamespace(
            decoded_content=json.dumps(self.config).encode("utf-8"),
            sha="config-sha",
        )

    def update_file(self, path, message, content, sha):
        if self.update_error:
            raise self.update_error
        self.updates.append(
            {"path": path, "message": message, "content": content, "sha": sha}
        )
        self.config = json.loads(content)


class FakeIssue:
    def __init__(self, number=42):
        self.number = number
        self.comments = []
        self.edits = []

    def create_comment(self, text):
        self.comments.append(text)

    def edit(self, **kwargs):
        self.edits.append(kwargs)


class FakeRepositoryConflict(RuntimeError):
    status = 409


class IssueCommandParserTests(unittest.TestCase):
    def test_documented_add_format_parses_verbatim(self):
        command = handler.parse_issue_command("Add product", ADD_BODY)
        self.assertEqual("add", command.action)
        self.assertEqual("Hot Wheels Test Car", command.title)
        self.assertEqual("400001", command.pincode)

    def test_documented_remove_format_parses_verbatim(self):
        command = handler.parse_issue_command("Remove product", REMOVE_BODY)
        self.assertEqual("remove", command.action)
        self.assertIsNone(command.title)

    def test_documented_list_format_parses_verbatim(self):
        command = handler.parse_issue_command("List products", "")
        self.assertEqual("list", command.action)

    def test_old_slash_syntax_receives_actionable_error(self):
        with self.assertRaisesRegex(handler.CommandValidationError, "Issue title"):
            handler.parse_issue_command("Help", "/add\n" + ADD_BODY)

    def test_missing_and_duplicate_fields_are_rejected(self):
        with self.assertRaisesRegex(handler.CommandValidationError, "Missing.*Pincode"):
            handler.parse_issue_command(
                "Add product",
                "Title: Test\nURL: https://www.firstcry.com/product",
            )
        with self.assertRaisesRegex(handler.CommandValidationError, "more than once"):
            handler.parse_issue_command(
                "Remove product",
                REMOVE_BODY + "\nPincode: 110001",
            )

    def test_list_rejects_unexpected_mutation_fields(self):
        with self.assertRaisesRegex(handler.CommandValidationError, "Unexpected"):
            handler.parse_issue_command("List products", "Pincode: 400001")


class IssueCommandIntegrationTests(unittest.TestCase):
    def test_unauthorized_actor_cannot_read_or_write_watchlist(self):
        repository = FakeRepository()
        issue = FakeIssue()

        result = _secure_handle_issue_event(
            repository,
            issue,
            "List products",
            "",
            actor="stranger",
            repository_owner="owner",
        )

        self.assertEqual("unauthorized", result)
        self.assertEqual([], repository.requested_paths)
        self.assertEqual([], repository.updates)
        self.assertIn("not run", issue.comments[-1])

    def test_explicit_maintainer_allowlist_is_honored(self):
        repository = FakeRepository()
        issue = FakeIssue()

        result = _secure_handle_issue_event(
            repository,
            issue,
            "List products",
            "",
            actor="Maintainer",
            repository_owner="owner",
            allowed_actors="helper, maintainer",
        )

        self.assertEqual("listed", result)

    def test_unsafe_url_is_rejected_before_repository_read(self):
        repository = FakeRepository()
        issue = FakeIssue()
        body = "Title: Unsafe\nURL: http://127.0.0.1/admin\nPincode: 400001"

        result = handler.handle_issue_event(repository, issue, "Add product", body)

        self.assertEqual("invalid", result)
        self.assertEqual([], repository.requested_paths)
        self.assertIn("HTTPS", issue.comments[-1])

    def test_add_updates_only_the_canonical_nested_config(self):
        repository = FakeRepository()
        issue = FakeIssue()

        result = handler.handle_issue_event(repository, issue, "Add product", ADD_BODY)

        self.assertEqual("updated", result)
        self.assertEqual([handler.CONFIG_PATH], repository.requested_paths)
        self.assertEqual(handler.CONFIG_PATH, repository.updates[0]["path"])
        self.assertEqual("Hot Wheels Test Car", repository.config["products"][0]["title"])
        product_id = repository.config["products"][0]["id"]
        self.assertTrue(product_id.startswith("prod_"))
        self.assertEqual(37, len(product_id))
        self.assertEqual([{"state": "closed"}], issue.edits)
        self.assertIn("Added", issue.comments[-1])

    def test_handler_is_independent_of_process_working_directory(self):
        repository = FakeRepository()
        issue = FakeIssue()

        with tempfile.TemporaryDirectory() as directory:
            previous = os.getcwd()
            try:
                os.chdir(directory)
                handler.handle_issue_event(repository, issue, "Add product", ADD_BODY)
            finally:
                os.chdir(previous)

        self.assertEqual(handler.CONFIG_PATH, repository.updates[0]["path"])

    def test_remove_matches_url_and_pincode_and_preserves_other_location(self):
        url = "https://www.firstcry.com/hot-wheels/test-car/123/product-detail"
        repository = FakeRepository(
            [
                {"id": "one", "title": "Test", "url": url, "pincode": "400001"},
                {"id": "two", "title": "Test", "url": url, "pincode": "110001"},
            ]
        )
        issue = FakeIssue()

        result = handler.handle_issue_event(
            repository, issue, "Remove product", REMOVE_BODY
        )

        self.assertEqual("updated", result)
        self.assertEqual(1, len(repository.config["products"]))
        self.assertEqual("110001", repository.config["products"][0]["pincode"])

    def test_list_comments_without_writing_configuration(self):
        repository = FakeRepository(
            [
                {
                    "id": "one",
                    "title": "Test",
                    "url": "https://www.firstcry.com/hot-wheels/test/1/product-detail",
                    "pincode": "400001",
                }
            ]
        )
        issue = FakeIssue()

        result = handler.handle_issue_event(repository, issue, "List products", "")

        self.assertEqual("listed", result)
        self.assertEqual([], repository.updates)
        self.assertIn("Current watchlist", issue.comments[-1])
        self.assertEqual([{"state": "closed"}], issue.edits)

    def test_malformed_command_comments_and_leaves_issue_open(self):
        repository = FakeRepository()
        issue = FakeIssue()

        result = handler.handle_issue_event(
            repository,
            issue,
            "Add product",
            "URL: https://www.firstcry.com/product",
        )

        self.assertEqual("invalid", result)
        self.assertEqual([], repository.requested_paths)
        self.assertEqual([], repository.updates)
        self.assertEqual([], issue.edits)
        self.assertIn("Missing required", issue.comments[-1])
        self.assertIn("Use one of these exact issue formats", issue.comments[-1])

    def test_duplicate_add_and_missing_remove_are_safe_noops(self):
        product = {
            "id": "one",
            "title": "Existing",
            "url": "https://www.firstcry.com/hot-wheels/test-car/123/product-detail",
            "pincode": "400001",
        }
        repository = FakeRepository([product])

        duplicate_issue = FakeIssue()
        self.assertEqual(
            "unchanged",
            handler.handle_issue_event(
                repository, duplicate_issue, "Add product", ADD_BODY
            ),
        )
        missing_issue = FakeIssue()
        self.assertEqual(
            "unchanged",
            handler.handle_issue_event(
                repository,
                missing_issue,
                "Remove product",
                "URL: https://www.firstcry.com/hot-wheels/missing/999/product-detail\nPincode: 400001",
            ),
        )

        self.assertEqual([], repository.updates)
        self.assertEqual([], duplicate_issue.edits)
        self.assertEqual([], missing_issue.edits)

    def test_repository_write_failure_never_reports_success(self):
        repository = FakeRepository()
        repository.update_error = RuntimeError("simulated conflict")
        issue = FakeIssue()

        with self.assertRaisesRegex(RuntimeError, "simulated conflict"):
            handler.handle_issue_event(repository, issue, "Add product", ADD_BODY)

        self.assertEqual([], issue.comments)
        self.assertEqual([], issue.edits)

    def test_repository_sha_conflict_is_surfaced_for_safe_retry(self):
        repository = FakeRepository()
        repository.update_error = FakeRepositoryConflict("sha changed")
        issue = FakeIssue()

        result = handler.handle_issue_event(
            repository, issue, "Add product", ADD_BODY
        )

        self.assertEqual("conflict", result)
        self.assertEqual([], issue.edits)
        self.assertIn("changed while", issue.comments[-1])
        self.assertIn("retry", issue.comments[-1])

    def test_duplicate_handler_copy_has_been_removed(self):
        self.assertFalse((ROOT / "hotwheels-monitor" / "scripts" / "issue_handler.py").exists())


if __name__ == "__main__":
    unittest.main()
