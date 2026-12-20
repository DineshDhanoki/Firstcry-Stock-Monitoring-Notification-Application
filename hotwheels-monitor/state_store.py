"""Durable, versioned monitor state backends.

Local runs use a JSON file. GitHub Actions can opt into a dedicated branch
whose state file is updated with optimistic compare-and-swap semantics.
"""

import base64
import copy
import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


SCHEMA_VERSION = 1
DEFAULT_STATE_BRANCH = "monitor-state"
DEFAULT_STATE_PATH = "state/v1.json"
MAX_STATE_BYTES = 1_000_000


class StateStoreError(RuntimeError):
    """Raised when durable state cannot be read or safely written."""


class StateConflictError(StateStoreError):
    """Raised when another writer updated state after this run loaded it."""


def validate_state(state):
    if not isinstance(state, dict):
        raise StateStoreError("Monitor state must be a JSON object")
    for key, value in state.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise StateStoreError("Monitor state entries must map string keys to objects")
    return state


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
        envelope = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StateStoreError("Remote monitor state is not valid UTF-8 JSON") from error
    if not isinstance(envelope, dict):
        raise StateStoreError("Remote monitor state envelope must be an object")
    if envelope.get("schema_version") != SCHEMA_VERSION:
        raise StateStoreError(
            f"Unsupported monitor state schema: {envelope.get('schema_version')!r}"
        )
    generation = envelope.get("generation")
    if not isinstance(generation, int) or generation < 1:
        raise StateStoreError("Remote monitor state generation must be a positive integer")
    return validate_state(envelope.get("state")), generation


class LocalStateStore:
    """Atomic local JSON state used outside hosted automation."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        if not self.path.exists():
            return {}
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                return validate_state(json.load(handle))
        except (OSError, json.JSONDecodeError) as error:
            raise StateStoreError(f"Cannot read local state at {self.path}") from error

    def save(self, state):
        validate_state(state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=self.path.parent,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(state, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise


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
