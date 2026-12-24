"""Bounded in-memory catalog metadata cache. No stock-verification results live here."""

from collections import OrderedDict, deque
from dataclasses import dataclass
import secrets
import threading
import time


CATALOG_TTL_SECONDS = 120
CATALOG_REFRESH_COOLDOWN_SECONDS = 30
CATALOG_CACHE_MAX_PINCODES = 8
CATALOG_CACHE_MAX_PRODUCTS = 100
CATALOG_GLOBAL_REFRESH_LIMIT = 6
CATALOG_GLOBAL_REFRESH_WINDOW_SECONDS = 60


@dataclass(frozen=True)
class CatalogCoverage:
    status: object
    pages_scanned: int = 0
    skipped_candidates: bool = False
    truncated: bool = False


@dataclass(frozen=True)
class CatalogEntry:
    products: tuple
    result: object
    updated_at: float
    monotonic_updated: float
    stale: bool = False
    generation: str = ""


@dataclass(frozen=True)
class CatalogView:
    entry: CatalogEntry
    stale: bool


class CatalogMetadataCache:
    """LRU cache with a TTL, refresh cooldown, and generation-checked writes."""

    def __init__(self, products, coverage, *, clock=None, wall_clock=None,
                 ttl=CATALOG_TTL_SECONDS, cooldown=CATALOG_REFRESH_COOLDOWN_SECONDS,
                 max_pincodes=CATALOG_CACHE_MAX_PINCODES,
                 max_products=CATALOG_CACHE_MAX_PRODUCTS, generation_prefix=None):
        self.products = products
        self.coverage = coverage
        self.clock = clock or time.monotonic
        self.wall_clock = wall_clock or time.time
        self.ttl = ttl
        self.cooldown = cooldown
        self.max_pincodes = max_pincodes
        self.max_products = max_products
        self.generation_prefix = generation_prefix or secrets.token_hex(6)
        self._states = OrderedDict()
        self._next_token = 0
        self._recent_attempts = deque()
        # Retain cooldown timestamps even when metadata is invalidated or evicted.
        # The aggregate window bounds accepted starts, hence this history.
        self._cooldown_attempts = OrderedDict()
        self._lock = threading.RLock()

    def _evict_if_needed(self, protected=None):
        while len(self._states) > self.max_pincodes:
            candidate = next(
                (pincode for pincode, state in self._states.items()
                 if state["token"] is None and pincode != protected), None
            )
            if candidate is None:
                break  # Active leases are bounded by the scrape worker pool.
            pincode = candidate
            self._states.pop(pincode)
            self.products.pop(f"products_{pincode}", None)
            self.coverage.pop(pincode, None)

    def _state(self, pincode):
        state = self._states.get(pincode)
        if state is None:
            state = {"entry": None, "token": None, "invalidated": False}
            self._states[pincode] = state
            self._evict_if_needed(protected=pincode)
        else:
            self._states.move_to_end(pincode)
        return state

    def view(self, pincode):
        with self._lock:
            state = self._states.get(pincode)
            if state is None or state["entry"] is None:
                return None
            self._states.move_to_end(pincode)
            entry = state["entry"]
            return CatalogView(entry, entry.stale or self.clock() - entry.monotonic_updated >= self.ttl)

    def start(self, pincode):
        """Return (token, reason); reason is 'busy' or 'rate_limited' on rejection."""
        with self._lock:
            if (pincode not in self._states and len(self._states) >= self.max_pincodes
                    and all(state["token"] is not None for state in self._states.values())):
                return None, "busy"
            now = self.clock()
            state = self._states.get(pincode)
            if state is not None and state["token"] is not None:
                return None, "busy"
            while (self._cooldown_attempts and
                   next(iter(self._cooldown_attempts.values())) <= now - self.cooldown):
                self._cooldown_attempts.popitem(last=False)
            if pincode in self._cooldown_attempts:
                return None, "rate_limited"
            while (self._recent_attempts and
                   self._recent_attempts[0] <= now - CATALOG_GLOBAL_REFRESH_WINDOW_SECONDS):
                self._recent_attempts.popleft()
            if len(self._recent_attempts) >= CATALOG_GLOBAL_REFRESH_LIMIT:
                return None, "global_rate_limited"
            state = self._state(pincode)
            self._next_token += 1
            self._recent_attempts.append(now)
            self._cooldown_attempts[pincode] = now
            state["token"] = self._next_token
            state["invalidated"] = False
            return self._next_token, None

    def finish(self, pincode, token, result=None):
        """Commit only the current refresh; failure preserves last good as stale."""
        with self._lock:
            state = self._states.get(pincode)
            if token is None or state is None or state["token"] != token:
                return False
            state["token"] = None
            if state["invalidated"]:
                state["invalidated"] = False
                self._evict_if_needed()
                return False
            if result is None or (not result.products and result.status != "partial"):
                if state["entry"] is not None:
                    old = state["entry"]
                    state["entry"] = CatalogEntry(old.products, old.result, old.updated_at,
                                                  old.monotonic_updated, stale=True,
                                                  generation=old.generation)
                return True
            # Keep only browsing metadata. Listing stock is not a live check.
            products = tuple({
                "id": product.get("id"),
                "title": product.get("title"),
                "url": product.get("url"),
                "price": str(product.get("price", "Price not available"))[:80],
            } for product in result.products[:self.max_products])
            coverage = CatalogCoverage(
                result.status, getattr(result, "pages_scanned", 0),
                getattr(result, "skipped_candidates", False),
                len(result.products) > self.max_products,
            )
            entry = CatalogEntry(products, coverage, self.wall_clock(), self.clock(),
                                 generation=f"{self.generation_prefix}{token:x}")
            state["entry"] = entry
            self.products[f"products_{pincode}"] = list(entry.products)
            self.coverage[pincode] = coverage
            return True

    def invalidate(self, *pincodes):
        with self._lock:
            for pincode in pincodes:
                state = self._states.get(pincode)
                if state is not None:
                    if state["token"] is None:
                        self._states.pop(pincode)
                    else:
                        state["entry"] = None
                        state["invalidated"] = True
                self.products.pop(f"products_{pincode}", None)
                self.coverage.pop(pincode, None)

    def invalidate_all(self):
        with self._lock:
            self.invalidate(*list(self._states))
