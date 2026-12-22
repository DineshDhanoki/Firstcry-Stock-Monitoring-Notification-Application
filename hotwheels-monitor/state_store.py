"""Durable, versioned monitor state backends.

Local runs use a JSON file. GitHub Actions can opt into a dedicated branch
whose state file is updated with optimistic compare-and-swap semantics.
"""

import base64
import copy
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from atomic_file import atomic_write_bytes, backup_path


SCHEMA_VERSION = 1
DEFAULT_STATE_BRANCH = "monitor-state"
DEFAULT_STATE_PATH = "state/v1.json"
MAX_STATE_BYTES = 1_000_000
MAX_STATE_ENTRIES = 5_000


class StateStoreError(RuntimeError):
    """Raised when durable state cannot be read or safely written."""


class StateConflictError(StateStoreError):
    """Raised when another writer updated state after this run loaded it."""


def validate_state(state):
    if not isinstance(state, dict):
        raise StateStoreError("Monitor state must be a JSON object")
    if len(state) > MAX_STATE_ENTRIES:
        raise StateStoreError(
            f"Monitor state exceeds the {MAX_STATE_ENTRIES}-entry safety limit"
        )
    for key, value in state.items():
        if (
            not isinstance(key, str)
            or not key
            or len(key) > 256
            or not isinstance(value, dict)
        ):
            raise StateStoreError("Monitor state entries must map string keys to objects")
        if "in_stock" in value and not isinstance(value["in_stock"], bool):
            raise StateStoreError(f"Monitor state entry {key!r} has invalid in_stock")
        if "stock_status" in value and value["stock_status"] not in {
            "in_stock",
            "out_of_stock",
            "unknown",
        }:
            raise StateStoreError(f"Monitor state entry {key!r} has invalid stock_status")
        delivery = value.get("delivery", {})
        if not isinstance(delivery, dict):
            raise StateStoreError(f"Monitor state entry {key!r} has invalid delivery")
        for channel, record in delivery.items():
            if not isinstance(channel, str) or not isinstance(record, dict):
                raise StateStoreError(
                    f"Monitor state entry {key!r} has invalid delivery record"
                )
            if "delivered" in record and not isinstance(record["delivered"], bool):
                raise StateStoreError(
                    f"Monitor state entry {key!r} has invalid delivered flag"
                )
            attempts = record.get("attempts", 0)
            if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
                raise StateStoreError(
                    f"Monitor state entry {key!r} has invalid attempt count"
                )
    try:
        json.dumps(state, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise StateStoreError("Monitor state must contain JSON-safe values") from error
    return state


def _decode_json(raw, context):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise StateStoreError(f"{context} contains duplicate key {key!r}")
            result[key] = value
        return result

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    except StateStoreError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StateStoreError(f"{context} is not valid UTF-8 JSON") from error


def encode_envelope(state, generation, now=None):
    validate_state(state)
    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "generation": generation,
        "updated_at": timestamp,
        "state": state,
    }
    encoded = json.dumps(envelope, indent=2, sort_keys=True).encode("utf-8")
    if len(encoded) > MAX_STATE_BYTES:
        raise StateStoreError("Monitor state exceeds the 1 MB safety limit")
    return encoded


def decode_envelope(raw):
    if len(raw) > MAX_STATE_BYTES:
        raise StateStoreError("Remote monitor state exceeds the 1 MB safety limit")
    try:
        envelope = _decode_json(raw, "Monitor state")
    except StateStoreError:
        raise
    if not isinstance(envelope, dict):
        raise StateStoreError("Remote monitor state envelope must be an object")
    if (
        type(envelope.get("schema_version")) is not int
        or envelope.get("schema_version") != SCHEMA_VERSION
    ):
        raise StateStoreError(
            f"Unsupported monitor state schema: {envelope.get('schema_version')!r}"
        )
    generation = envelope.get("generation")
    if type(generation) is not int or generation < 1:
        raise StateStoreError("Remote monitor state generation must be a positive integer")
    updated_at = envelope.get("updated_at")
    if not isinstance(updated_at, str):
        raise StateStoreError("Monitor state updated_at must be an ISO timestamp")
    try:
        datetime.fromisoformat(updated_at)
    except ValueError as error:
        raise StateStoreError("Monitor state updated_at must be an ISO timestamp") from error
    return validate_state(envelope.get("state")), generation


class LocalStateStore:
    """Versioned local state with automatic last-known-good recovery."""

    def __init__(self, path):
        self.path = Path(path)
        self.backup = backup_path(self.path)
        self.generation = 0
        self.recovered_from_backup = False
        self.migrated_legacy_state = False
        self._loaded = False

    def _decode_local(self, raw, source):
        if len(raw) > MAX_STATE_BYTES:
            raise StateStoreError(
                f"Local monitor state at {source} exceeds the 1 MB safety limit"
            )
        document = _decode_json(raw, f"Local monitor state at {source}")
        if (
            isinstance(document, dict)
            and "schema_version" in document
            and "generation" in document
            and "state" in document
        ):
            state, generation = decode_envelope(raw)
            return state, generation, False
        return validate_state(document), 0, True

    def _read_path(self, path):
        try:
            if path.stat().st_size > MAX_STATE_BYTES:
                raise StateStoreError(
                    f"Local monitor state at {path} exceeds the 1 MB safety limit"
                )
            raw = path.read_bytes()
        except StateStoreError:
            raise
        except OSError as error:
            raise StateStoreError(f"Cannot read local state at {path}") from error
        return self._decode_local(raw, path)

    def load(self):
        self.generation = 0
        self.recovered_from_backup = False
        self.migrated_legacy_state = False
        primary_error = None
        if self.path.exists():
            try:
                state, generation, migrated = self._read_path(self.path)
            except StateStoreError as error:
                primary_error = error
            else:
                self.generation = generation
                self.migrated_legacy_state = migrated
                self._loaded = True
                return state
        elif not self.backup.exists():
            self._loaded = True
            return {}

        if self.backup.exists():
            try:
                state, generation, migrated = self._read_path(self.backup)
            except StateStoreError as backup_error:
                raise StateStoreError(
                    f"Local state and recovery backup are unusable: "
                    f"primary={primary_error or 'missing'}; backup={backup_error}"
                ) from backup_error
            self.generation = generation
            self.migrated_legacy_state = migrated
            self.recovered_from_backup = True
            self._loaded = True
            logging.warning(
                "Recovered monitor state from %s; preserving it to prevent duplicate alerts",
                self.backup,
            )
            return state

        raise StateStoreError(
            f"Local state is corrupt and no recovery backup exists: {primary_error}"
        ) from primary_error

    def save(self, state):
        if not self._loaded:
            raise StateStoreError("Local state must be loaded before it is saved")
        validate_state(state)
        next_generation = self.generation + 1
        encoded = encode_envelope(state, next_generation)
        atomic_write_bytes(
            self.path,
            encoded,
            preserve_previous=not self.recovered_from_backup,
        )
        self.generation = next_generation
        self.recovered_from_backup = False
        self.migrated_legacy_state = False


class GitHubStateStore:
    """Versioned state stored on a dedicated GitHub branch.

    GitHub's content SHA is used as an optimistic revision. A stale writer is
    rejected with ``StateConflictError`` instead of replacing newer state.
    """

    def __init__(
        self,
        token,
        repository,
        branch=DEFAULT_STATE_BRANCH,
        path=DEFAULT_STATE_PATH,
        base_sha=None,
        api_url="https://api.github.com",
    ):
        if not token or not repository:
            raise StateStoreError("GitHub state requires GITHUB_TOKEN and GITHUB_REPOSITORY")
        self.token = token
        self.repository = repository
        self.branch = branch
        self.path = path
        self.base_sha = base_sha
        self.api_url = api_url.rstrip("/")
        self.revision = None
        self.generation = 0
        self._last_state = None
        self._loaded = False

    def _request(self, method, endpoint, payload=None, allow_not_found=False):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"{self.api_url}{endpoint}",
            data=data,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "User-Agent": "firstcry-stock-monitor",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if allow_not_found and error.code == 404:
                return None
            if error.code in (409, 422):
                raise StateConflictError(
                    "Durable state changed concurrently; refusing to overwrite it"
                ) from error
            raise StateStoreError(
                f"GitHub state API request failed with HTTP {error.code}"
            ) from error
        except (OSError, json.JSONDecodeError) as error:
            raise StateStoreError("GitHub state API request failed") from error

    @property
    def _contents_endpoint(self):
        encoded_path = urllib.parse.quote(self.path, safe="/")
        return f"/repos/{self.repository}/contents/{encoded_path}"

    def load(self):
        branch = urllib.parse.quote(self.branch, safe="")
        result = self._request(
            "GET",
            f"{self._contents_endpoint}?ref={branch}",
            allow_not_found=True,
        )
        if result is None:
            state = {}
            self.revision = None
            self.generation = 0
        else:
            try:
                encoded_content = "".join(result["content"].split())
                raw = base64.b64decode(encoded_content, validate=True)
                self.revision = result["sha"]
            except (KeyError, TypeError, ValueError) as error:
                raise StateStoreError("GitHub returned an invalid state payload") from error
            state, self.generation = decode_envelope(raw)
        self._last_state = copy.deepcopy(state)
        self._loaded = True
        return state

    def _ensure_branch(self):
        branch = urllib.parse.quote(self.branch, safe="")
        endpoint = f"/repos/{self.repository}/git/ref/heads/{branch}"
        if self._request("GET", endpoint, allow_not_found=True) is not None:
            return

        base_sha = self.base_sha
        if not base_sha:
            repository = self._request("GET", f"/repos/{self.repository}")
            default_branch = urllib.parse.quote(repository["default_branch"], safe="")
            reference = self._request(
                "GET", f"/repos/{self.repository}/git/ref/heads/{default_branch}"
            )
            base_sha = reference["object"]["sha"]
        self._request(
            "POST",
            f"/repos/{self.repository}/git/refs",
            {"ref": f"refs/heads/{self.branch}", "sha": base_sha},
        )

    def save(self, state):
        if not self._loaded:
            raise StateStoreError("Durable state must be loaded before it is saved")
        validate_state(state)
        if state == self._last_state:
            return self.revision

        self._ensure_branch()
        next_generation = self.generation + 1
        content = base64.b64encode(
            encode_envelope(state, next_generation)
        ).decode("ascii")
        payload = {
            "message": f"chore(state): persist monitor generation {next_generation}",
            "content": content,
            "branch": self.branch,
        }
        if self.revision:
            payload["sha"] = self.revision

        result = self._request("PUT", self._contents_endpoint, payload)
        try:
            revision = result["content"]["sha"]
        except (KeyError, TypeError) as error:
            raise StateStoreError("GitHub did not return the new state revision") from error
        self.revision = revision
        self.generation = next_generation
        self._last_state = copy.deepcopy(state)
        return revision


def create_state_store(local_path):
    backend = os.getenv("MONITOR_STATE_BACKEND", "local").strip().lower()
    if backend == "local":
        return LocalStateStore(local_path)
    if backend == "github":
        return GitHubStateStore(
            token=os.getenv("GITHUB_TOKEN"),
            repository=os.getenv("GITHUB_REPOSITORY"),
            branch=os.getenv("MONITOR_STATE_BRANCH", DEFAULT_STATE_BRANCH),
            path=os.getenv("MONITOR_STATE_PATH", DEFAULT_STATE_PATH),
            base_sha=os.getenv("GITHUB_SHA"),
            api_url=os.getenv("GITHUB_API_URL", "https://api.github.com"),
        )
    raise StateStoreError(f"Unsupported monitor state backend: {backend!r}")
