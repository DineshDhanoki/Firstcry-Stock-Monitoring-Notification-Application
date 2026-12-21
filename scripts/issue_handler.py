"""Canonical GitHub Issue command parser and watchlist handler."""

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
from github import Github

APP_DIRECTORY = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP_DIRECTORY))
from product_validation import (  # noqa: E402
    ProductInputError,
    validate_product,
    validate_product_reference,
)


CONFIG_PATH = "hotwheels-monitor/config.yaml"
COMMAND_TITLES = {
    "add product": "add",
    "remove product": "remove",
    "list products": "list",
}
FIELD_PATTERN = re.compile(r"^\s*(title|url|pincode)\s*:\s*(.*?)\s*$", re.IGNORECASE)


class CommandValidationError(ValueError):
    pass


@dataclass(frozen=True)
class IssueCommand:
    action: str
    title: str | None = None
    url: str | None = None
    pincode: str | None = None


def command_help():
    return (
        "Use one of these exact issue formats:\n\n"
        "**Add product**\n"
        "```text\nTitle: Hot Wheels product name\n"
        "URL: https://www.firstcry.com/...\nPincode: 400001\n```\n\n"
        "**Remove product**\n"
        "```text\nURL: https://www.firstcry.com/...\nPincode: 400001\n```\n\n"
        "**List products** with an empty body."
    )


def parse_fields(body):
    fields = {}
    malformed = []
    for line_number, raw_line in enumerate((body or "").splitlines(), 1):
        if not raw_line.strip():
            continue
        match = FIELD_PATTERN.match(raw_line)
        if not match:
            malformed.append(line_number)
            continue
        key, value = match.group(1).lower(), match.group(2).strip()
        if key in fields:
            raise CommandValidationError(f"Field `{key.title()}` appears more than once.")
        fields[key] = value
    if malformed:
        lines = ", ".join(str(number) for number in malformed)
        raise CommandValidationError(
            f"Unrecognized body format on line(s) {lines}. Each non-empty line must be a named field."
        )
    return fields


def parse_issue_command(issue_title, issue_body):
    normalized_title = " ".join((issue_title or "").strip().lower().split())
    action = COMMAND_TITLES.get(normalized_title)
    if action is None:
        raise CommandValidationError(
            "Issue title must be exactly `Add product`, `Remove product`, or `List products`."
        )

    fields = parse_fields(issue_body)
    required = {
        "add": {"title", "url", "pincode"},
        "remove": {"url", "pincode"},
        "list": set(),
    }[action]
    missing = sorted(field for field in required if not fields.get(field))
    if missing:
        names = ", ".join(f"`{field.title()}`" for field in missing)
        raise CommandValidationError(f"Missing required field(s): {names}.")

    unexpected = sorted(set(fields) - required)
    if unexpected:
        names = ", ".join(f"`{field.title()}`" for field in unexpected)
        raise CommandValidationError(f"Unexpected field(s) for this command: {names}.")

    return IssueCommand(
        action=action,
        title=fields.get("title"),
        url=fields.get("url"),
        pincode=fields.get("pincode"),
    )


def load_repository_config(repo):
    content = repo.get_contents(CONFIG_PATH)
    try:
        config = yaml.safe_load(content.decoded_content.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as error:
        raise RuntimeError(f"Cannot parse `{CONFIG_PATH}` safely") from error
    if not isinstance(config, dict) or not isinstance(config.get("products"), list):
        raise RuntimeError(f"`{CONFIG_PATH}` must contain a `products` list")
    return config, content.sha


def serialize_config(config):
    return yaml.safe_dump(config, sort_keys=False)


def next_product_id(products):
    """Preserve the current ID convention until stable IDs are addressed in #16."""
    used = {product.get("id") for product in products}
    candidate = len(products) + 1
    while f"prod{candidate}" in used:
        candidate += 1
    return f"prod{candidate}"


def authorized_issue_actor(actor, repository_owner, allowed_actors=""):
    """Allow the repository owner and an explicit comma-separated allowlist."""
    actor = (actor or "").strip().lower()
    owner = (repository_owner or "").strip().lower()
    allowed = {
        login.strip().lower()
        for login in (allowed_actors or "").split(",")
        if login.strip()
    }
    return bool(actor and owner and (actor == owner or actor in allowed))


def handle_issue_event(
    repo,
    issue,
    issue_title,
    issue_body,
    *,
    actor,
    repository_owner,
    allowed_actors="",
):
    if not authorized_issue_actor(actor, repository_owner, allowed_actors):
        issue.create_comment(
            "⛔ This command was not run because only the repository owner or an "
            "explicitly allowlisted maintainer may change or view the watchlist."
        )
        return "unauthorized"

    try:
        command = parse_issue_command(issue_title, issue_body)
    except CommandValidationError as error:
        issue.create_comment(f"⚠️ I could not process this command: {error}\n\n{command_help()}")
        return "invalid"

    if command.action == "add":
        try:
            validated = validate_product(command.title, command.url, command.pincode)
            command = IssueCommand("add", validated.title, validated.url, validated.pincode)
        except ProductInputError as error:
            issue.create_comment(f"⚠️ I could not process this command: {error}")
            return "invalid"
    elif command.action == "remove":
        try:
            url, pincode = validate_product_reference(command.url, command.pincode)
            command = IssueCommand("remove", url=url, pincode=pincode)
        except ProductInputError as error:
            issue.create_comment(f"⚠️ I could not process this command: {error}")
            return "invalid"

    config, sha = load_repository_config(repo)
    products = config["products"]

    if command.action == "list":
        if not products:
            issue.create_comment("📭 The watchlist is empty.")
        else:
            rows = [
                f"- **{product.get('title', 'Untitled')}** "
                f"[{product.get('pincode', 'N/A')}] → {product.get('url', 'N/A')}"
                for product in products
            ]
            issue.create_comment("📋 Current watchlist:\n" + "\n".join(rows))
        issue.edit(state="closed")
        return "listed"

    if command.action == "add":
        duplicate = any(
            product.get("url") == command.url
            and str(product.get("pincode")) == command.pincode
            for product in products
        )
        if duplicate:
            issue.create_comment(
                "ℹ️ That URL and pincode are already present. No configuration was changed."
            )
            return "unchanged"
        products.append(
            {
                "id": next_product_id(products),
                "title": command.title,
                "url": command.url,
                "pincode": command.pincode,
            }
        )
        commit_message = f"Add watchlist product via issue #{issue.number}"
        success_message = f"✅ Added **{command.title}** for pincode `{command.pincode}`."
    else:
        original_count = len(products)
        config["products"] = [
            product
            for product in products
            if not (
                product.get("url") == command.url
                and str(product.get("pincode")) == command.pincode
            )
        ]
        if len(config["products"]) == original_count:
            issue.create_comment(
                "ℹ️ No watchlist entry matched that URL and pincode. No configuration was changed."
            )
            return "unchanged"
        commit_message = f"Remove watchlist product via issue #{issue.number}"
        success_message = f"✅ Removed the matching product for pincode `{command.pincode}`."

    repo.update_file(
        CONFIG_PATH,
        commit_message,
        serialize_config(config),
        sha,
    )
    issue.create_comment(success_message)
    issue.edit(state="closed")
    return "updated"


def handle_issue():
    required_environment = (
        "ISSUE_TITLE",
        "ISSUE_BODY",
        "GITHUB_REPOSITORY",
        "ISSUE_NUMBER",
        "GITHUB_TOKEN",
        "ISSUE_ACTOR",
        "REPOSITORY_OWNER",
    )
    missing = [name for name in required_environment if name not in os.environ]
    if missing:
        raise RuntimeError(f"Missing required environment variable(s): {', '.join(missing)}")

    github = Github(os.environ["GITHUB_TOKEN"])
    repo = github.get_repo(os.environ["GITHUB_REPOSITORY"])
    issue = repo.get_issue(int(os.environ["ISSUE_NUMBER"]))
    return handle_issue_event(
        repo,
        issue,
        os.environ["ISSUE_TITLE"],
        os.environ["ISSUE_BODY"],
        actor=os.environ["ISSUE_ACTOR"],
        repository_owner=os.environ["REPOSITORY_OWNER"],
        allowed_actors=os.getenv("ISSUE_COMMAND_ALLOWED_ACTORS", ""),
    )


if __name__ == "__main__":
    handle_issue()
