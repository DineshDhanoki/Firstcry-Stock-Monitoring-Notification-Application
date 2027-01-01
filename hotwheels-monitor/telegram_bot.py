#!/usr/bin/env python3
"""
Telegram Bot Interface for HotWheels Monitor
Interactive bot with menus and product browsing
"""

import asyncio
import copy
import functools
import os
import logging
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
from dotenv import load_dotenv
from firstcry_scraper import CatalogSearchStatus, FirstCryScraper
from catalog_cache import CatalogMetadataCache, CATALOG_TTL_SECONDS, CATALOG_REFRESH_COOLDOWN_SECONDS
from stock_status import stock_emoji, stock_label
from product_validation import ProductInputError, validate_pincode, validate_product
from config_validation import ConfigValidationError
from state_store import StateStoreError, create_state_store
from watchlist_identity import (
    management_token,
    product_state_key,
    resolve_management_token,
)
from watchlist_mutations import (
    WatchlistMutationResult,
    add_product,
    change_product_pincode,
    remove_product_by_id,
)
from watchlist_store import (
    LocalWatchlistStore,
    WatchlistConflictError,
    WatchlistLockTimeout,
)

# Load environment variables
APP_DIRECTORY = Path(__file__).resolve().parent
load_dotenv(dotenv_path=APP_DIRECTORY / ".env")

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

# Configuration
CONFIG_FILE = str(APP_DIRECTORY / "config.yaml")
STATE_FILE = str(APP_DIRECTORY / "state.json")
DEFAULT_RATE_LIMIT = 30
DEFAULT_WATCHLIST_LIMIT = 50
DEFAULT_SCRAPE_WORKERS = 2
DEFAULT_CONCURRENT_UPDATES = 8
DEFAULT_CATALOG_TIMEOUT = 45
DEFAULT_DETAILS_TIMEOUT = 20
MAX_CALLBACK_INDEX = 10_000
MUTATION_CONFIRMATION_SECONDS = 600


class ScrapeBusyError(RuntimeError):
    """Raised before submission when scrape capacity is already occupied."""


class ScrapeTimeoutError(TimeoutError):
    """Raised when synchronous scraper work exceeds the user-facing deadline."""


class BotShuttingDownError(RuntimeError):
    """Raised when new background work is requested during shutdown."""


@dataclass(frozen=True)
class CallbackRoute:
    kind: str
    pincode: str | None = None
    page: int = 0
    product_index: int | None = None
    generation: str | None = None
    token: str | None = None
    nonce: str | None = None


STATIC_CALLBACKS = {
    "main_menu",
    "browse",
    "custom_pincode",
    "watchlist",
    "add_product",
    "settings",
    "test",
}
CALLBACK_PATTERNS = (
    ("pincode", re.compile(r"^pin:(?P<pincode>[0-9]{6})$")),
    ("list", re.compile(r"^list:(?P<pincode>[0-9]{6}):(?P<page>[0-9]{1,5})$")),
    ("catalog_retry", re.compile(r"^catalog-retry:(?P<pincode>[0-9]{6})$")),
    ("product_v2", re.compile(r"^product2:(?P<pincode>[0-9]{6}):(?P<page>[0-9]{1,5}):(?P<generation>[0-9a-f]{1,24}):(?P<product_index>[0-9]{1,5})$")),
    ("add_v2", re.compile(r"^add2:(?P<pincode>[0-9]{6}):(?P<page>[0-9]{1,5}):(?P<generation>[0-9a-f]{1,24}):(?P<product_index>[0-9]{1,5})$")),
    (
        "product",
        re.compile(
            r"^product:(?P<pincode>[0-9]{6}):(?P<page>[0-9]{1,5}):"
            r"(?P<product_index>[0-9]{1,5})$"
        ),
    ),
    (
        "add",
        re.compile(
            r"^add:(?P<pincode>[0-9]{6}):(?P<page>[0-9]{1,5}):"
            r"(?P<product_index>[0-9]{1,5})$"
        ),
    ),
    ("manage", re.compile(r"^manage:(?P<token>[0-9a-f]{16})$")),
    ("remove", re.compile(r"^remove:(?P<token>[0-9a-f]{16})$")),
    ("pin_edit", re.compile(r"^pin-edit:(?P<token>[0-9a-f]{16})$")),
    (
        "remove_confirm",
        re.compile(r"^remove-confirm:(?P<nonce>[A-Za-z0-9_-]{8,32})$"),
    ),
)


def parse_callback_data(data):
    """Parse bounded callback data; old/malformed buttons fail closed."""
    if not isinstance(data, str) or not data or len(data.encode("utf-8")) > 64:
        return None
    if data in STATIC_CALLBACKS:
        return CallbackRoute(data)
    for kind, pattern in CALLBACK_PATTERNS:
        match = pattern.fullmatch(data)
        if not match:
            continue
        values = match.groupdict()
        page = int(values.get("page") or 0)
        product_index = values.get("product_index")
        product_index = int(product_index) if product_index is not None else None
        if page > MAX_CALLBACK_INDEX or (
            product_index is not None and product_index > MAX_CALLBACK_INDEX
        ):
            return None
        return CallbackRoute(
            kind,
            pincode=values.get("pincode"),
            page=page,
            product_index=product_index,
            generation=values.get("generation"),
            token=values.get("token"),
            nonce=values.get("nonce"),
        )
    return None


def positive_int_env(name, default, maximum):
    """Read a bounded positive integer without accepting an unsafe fallback."""
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        logging.warning("%s must be an integer; using %s", name, default)
        return default
    if value < 1 or value > maximum:
        logging.warning("%s must be between 1 and %s; using %s", name, maximum, default)
        return default
    return value


def owner_id_from_env():
    """Return the configured owner ID, failing closed on missing/invalid input."""
    raw = os.getenv("TELEGRAM_OWNER_ID", "").strip()
    try:
        owner_id = int(raw)
    except ValueError:
        return None
    return owner_id if owner_id > 0 else None


class SlidingWindowRateLimiter:
    def __init__(self, limit, window_seconds=60, clock=None):
        self.limit = limit
        self.window_seconds = window_seconds
        self.clock = clock or time.monotonic
        self.events = defaultdict(deque)

    def allow(self, user_id):
        now = self.clock()
        cutoff = now - self.window_seconds
        events = self.events[user_id]
        while events and events[0] <= cutoff:
            events.popleft()
        if len(events) >= self.limit:
            return False
        events.append(now)
        return True

class HotWheelsBot:
    def __init__(self):
        self.bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
        self.owner_user_id = owner_id_from_env()
        self.watchlist_limit = positive_int_env(
            "TELEGRAM_MAX_WATCHLIST_ITEMS", DEFAULT_WATCHLIST_LIMIT, 500
        )
        rate_limit = positive_int_env(
            "TELEGRAM_MAX_REQUESTS_PER_MINUTE", DEFAULT_RATE_LIMIT, 120
        )
        self.scrape_worker_limit = positive_int_env(
            "TELEGRAM_MAX_CONCURRENT_SCRAPES", DEFAULT_SCRAPE_WORKERS, 8
        )
        self.concurrent_update_limit = positive_int_env(
            "TELEGRAM_MAX_CONCURRENT_UPDATES", DEFAULT_CONCURRENT_UPDATES, 32
        )
        self.catalog_timeout = positive_int_env(
            "TELEGRAM_CATALOG_TIMEOUT_SECONDS", DEFAULT_CATALOG_TIMEOUT, 180
        )
        self.details_timeout = positive_int_env(
            "TELEGRAM_DETAILS_TIMEOUT_SECONDS", DEFAULT_DETAILS_TIMEOUT, 60
        )
        self.rate_limiter = SlidingWindowRateLimiter(rate_limit)
        self.denial_rate_limiter = SlidingWindowRateLimiter(3)
        self.scraper = FirstCryScraper()
        self.watchlist_store = LocalWatchlistStore(CONFIG_FILE)
        self.products_cache = {}
        self.catalog_coverage = {}
        self.catalog_cache = CatalogMetadataCache(self.products_cache, self.catalog_coverage)
        self._catalog_config_revision = None
        self._catalog_config_missing = False
        self.user_states = {}  # Track user interaction states
        self.pending_mutations = {}
        self._scrape_executor = ThreadPoolExecutor(
            max_workers=self.scrape_worker_limit,
            thread_name_prefix="firstcry-scrape",
        )
        self._active_scrapes = 0
        self._scraping_users = set()
        self._scrape_futures = set()
        self._file_lock = threading.Lock()
        self._config_mutation_lock = asyncio.Lock()
        self._shutting_down = False
        
    def load_config(self):
        """Load configuration from YAML file"""
        return self.watchlist_store.read().config
    
    def update_config(self, mutator, *, expected_revision=None):
        """Apply one locked, atomic, optionally revision-checked mutation."""
        affected = set()
        invalidate_all = False

        def tracked(config):
            nonlocal invalidate_all
            before = copy.deepcopy(config)
            result = mutator(config)
            if config != before:
                if {k: v for k, v in config.items() if k != "products"} != {
                    k: v for k, v in before.items() if k != "products"
                }:
                    invalidate_all = True
                old_products = {p.get("id"): p for p in before.get("products", [])}
                new_products = {p.get("id"): p for p in config.get("products", [])}
                for identity in old_products.keys() | new_products.keys():
                    old, new = old_products.get(identity), new_products.get(identity)
                    if old != new:
                        affected.update(str(p.get("pincode")) for p in (old, new) if p)
            return result

        outcome = self.watchlist_store.update(tracked, expected_revision=expected_revision)
        self._catalog_config_revision = getattr(outcome[0], "revision", self._catalog_config_revision)
        if invalidate_all:
            self.catalog_cache.invalidate_all()
        elif affected:
            self.catalog_cache.invalidate(*affected)
        return outcome

    async def _observe_config_revision(self):
        """Invalidate cached metadata after an external local config edit."""
        path = getattr(self.watchlist_store, "path", None)
        if path is None:
            return True
        try:
            path_exists = path.exists()
        except OSError:
            path_exists = False
        if not path_exists:
            self.catalog_cache.invalidate_all()
            self._catalog_config_revision = None
            self._catalog_config_missing = True
            return False
        try:
            snapshot = await self.run_file_operation(self.watchlist_store.read)
        except (OSError, ConfigValidationError):
            self.catalog_cache.invalidate_all()
            self._catalog_config_revision = None
            self._catalog_config_missing = True
            return False
        if (self._catalog_config_missing or
                (self._catalog_config_revision is not None and
                 snapshot.revision != self._catalog_config_revision)):
            self.catalog_cache.invalidate_all()
        self._catalog_config_revision = snapshot.revision
        self._catalog_config_missing = False
        return True

    def _commit_catalog_if_config_current(self, pincode, token, result,
                                          expected_revision):
        """Prevent cooperating external config writes from racing cache commit."""
        store = self.watchlist_store
        if getattr(store, "path", None) is None:
            return self.catalog_cache.finish(pincode, token, result)
        if (expected_revision is None or self._catalog_config_missing or
                self._catalog_config_revision != expected_revision or
                not hasattr(store, "apply_if_revision")):
            self.catalog_cache.invalidate_all()
            self.catalog_cache.finish(pincode, token)
            return False
        try:
            committed, current_revision = store.apply_if_revision(
                expected_revision,
                lambda: self.catalog_cache.finish(pincode, token, result),
            )
        except (OSError, ConfigValidationError, WatchlistLockTimeout):
            self.catalog_cache.invalidate_all()
            self.catalog_cache.finish(pincode, token)
            self._catalog_config_revision = None
            self._catalog_config_missing = True
            return False
        if current_revision != expected_revision:
            self.catalog_cache.invalidate_all()
            self.catalog_cache.finish(pincode, token)
            self._catalog_config_revision = current_revision
            return False
        return committed

    def add_validated_product(self, validated):
        def mutate(config):
            if len(config.get("products", [])) >= self.watchlist_limit:
                return WatchlistMutationResult("limit")
            return add_product(
                config,
                validated.title,
                validated.url,
                validated.pincode,
            )

        return self.update_config(mutate)[1]

    def remove_confirmed_product(self, mutation):
        def mutate(config):
            current = next(
                (
                    product
                    for product in config.get("products", [])
                    if product.get("id") == mutation["product_id"]
                ),
                None,
            )
            if current is None:
                return WatchlistMutationResult("missing")
            current_snapshot = (
                current["id"],
                current.get("url"),
                str(current.get("pincode")),
                current.get("state_version", 0),
            )
            if current_snapshot != mutation["snapshot"]:
                return WatchlistMutationResult("changed", product=current)
            return remove_product_by_id(config, mutation["product_id"])

        return self.update_config(mutate)[1]

    def change_managed_pincode(self, product_id, pincode):
        return self.update_config(
            lambda config: change_product_pincode(config, product_id, pincode)
        )[1]

    def cleanup_monitor_state(self, keys):
        """Remove exact obsolete monitor keys; reconciliation is the fallback."""
        keys = set(keys)
        if not keys:
            return True
        try:
            store = create_state_store(STATE_FILE)
            state = store.load()
            changed = False
            for key in keys:
                if key in state:
                    state.pop(key)
                    changed = True
            if changed:
                store.save(state)
            return True
        except (StateStoreError, OSError):
            logging.exception("Could not clean obsolete monitor state keys")
            return False

    def _call_file_operation(self, operation, args):
        with self._file_lock:
            return operation(*args)

    async def run_file_operation(self, operation, *args):
        """Run short synchronized file work outside the Telegram event loop."""
        if self._shutting_down:
            raise BotShuttingDownError("The bot is shutting down")
        return await asyncio.to_thread(self._call_file_operation, operation, args)

    async def _load_managed_product(self, token):
        config = await self.run_file_operation(self.load_config)
        product = resolve_management_token(config.get("products", []), token)
        return config, product

    async def run_scrape(self, user_id, operation, *args, timeout,
                         on_complete=None, **kwargs):
        """Run one bounded synchronous scrape without blocking Telegram updates."""
        if self._shutting_down:
            raise BotShuttingDownError("The bot is shutting down")
        if user_id in self._scraping_users:
            raise ScrapeBusyError("A scrape is already running for this user")
        if self._active_scrapes >= self.scrape_worker_limit:
            raise ScrapeBusyError("All scrape workers are busy")

        self._scraping_users.add(user_id)
        self._active_scrapes += 1
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(
            self._scrape_executor,
            functools.partial(operation, *args, **kwargs),
        )
        self._scrape_futures.add(future)

        def release_capacity(completed):
            self._scrape_futures.discard(completed)
            self._active_scrapes -= 1
            self._scraping_users.discard(user_id)
            if on_complete is not None:
                on_complete()

        future.add_done_callback(release_capacity)
        try:
            return await asyncio.wait_for(asyncio.shield(future), timeout=timeout)
        except asyncio.TimeoutError as error:
            raise ScrapeTimeoutError(
                f"Scrape exceeded the {timeout}-second deadline"
            ) from error

    async def shutdown(self, _application=None):
        """Stop accepting work, cancel queued jobs, and drain bounded requests."""
        if self._shutting_down:
            return
        self._shutting_down = True
        pending = list(self._scrape_futures)
        for future in pending:
            future.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.to_thread(
            self._scrape_executor.shutdown,
            wait=True,
            cancel_futures=True,
        )

    def _prune_pending_mutations(self):
        now = time.monotonic()
        self.pending_mutations = {
            nonce: mutation
            for nonce, mutation in self.pending_mutations.items()
            if mutation["expires_at"] > now
        }
    
    def get_main_menu(self):
        """Get main menu keyboard"""
        keyboard = [
            [InlineKeyboardButton("🔍 Browse HotWheels", callback_data="browse")],
            [InlineKeyboardButton("📋 My Watchlist", callback_data="watchlist")],
            [InlineKeyboardButton("➕ Add Product", callback_data="add_product")],
            [InlineKeyboardButton("⚙️ Settings", callback_data="settings")],
            [InlineKeyboardButton("🧪 Test Notifications", callback_data="test")]
        ]
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def _user_and_chat(update):
        user = getattr(update, "effective_user", None)
        chat = getattr(update, "effective_chat", None)
        if user is None and getattr(update, "callback_query", None):
            user = update.callback_query.from_user
        if user is None and getattr(update, "message", None):
            user = update.message.from_user
        if chat is None and getattr(update, "callback_query", None):
            chat = getattr(update.callback_query.message, "chat", None)
        if chat is None and getattr(update, "message", None):
            chat = getattr(update.message, "chat", None)
        return user, chat

    async def _reject_update(self, update, text):
        query = getattr(update, "callback_query", None)
        if query is not None:
            await query.answer(text, show_alert=True)
            return
        message = getattr(update, "message", None)
        if message is not None:
            await message.reply_text(text)

    async def authorize_update(self, update):
        """Authorize one external update before any read, scrape, or mutation."""
        user, chat = self._user_and_chat(update)
        user_id = getattr(user, "id", None)
        chat_id = getattr(chat, "id", None)
        chat_type = getattr(chat, "type", None)

        authorized = (
            self.owner_user_id is not None
            and user_id == self.owner_user_id
            and chat_type == "private"
            and chat_id == user_id
        )
        if not authorized:
            if self.denial_rate_limiter.allow(user_id):
                logging.warning(
                    "Denied Telegram update from user_id=%s chat_id=%s",
                    user_id,
                    chat_id,
                )
                await self._reject_update(update, "⛔ This is a private owner-only bot.")
            return False

        if not self.rate_limiter.allow(user_id):
            logging.warning("Rate-limited Telegram owner user_id=%s", user_id)
            await self._reject_update(
                update,
                "⏳ Too many requests. Please wait a minute and try again.",
            )
            return False
        return True
    
    def get_pincode_menu(self):
        """Get pincode selection menu"""
        keyboard = [
            [InlineKeyboardButton("400001 (Mumbai)", callback_data="pin:400001")],
            [InlineKeyboardButton("110001 (Delhi)", callback_data="pin:110001")],
            [InlineKeyboardButton("560001 (Bangalore)", callback_data="pin:560001")],
            [InlineKeyboardButton("700001 (Kolkata)", callback_data="pin:700001")],
            [InlineKeyboardButton("600001 (Chennai)", callback_data="pin:600001")],
            [InlineKeyboardButton("Custom Pincode", callback_data="custom_pincode")]
        ]
        return InlineKeyboardMarkup(keyboard)
    
    def get_product_list_keyboard(self, products, page=0, pincode="400001", generation="0"):
        """Get product list keyboard with pagination"""
        keyboard = []
        items_per_page = 5
        start_idx = page * items_per_page
        end_idx = start_idx + items_per_page
        
        for i, product in enumerate(products[start_idx:end_idx], start_idx):
            button_text = f"🚗 {product['title'][:30]}..."
            keyboard.append([InlineKeyboardButton(
                button_text,
                callback_data=f"product2:{pincode}:{page}:{generation}:{i}",
            )])
        
        # Pagination buttons
        nav_buttons = []
        if page > 0:
            nav_buttons.append(InlineKeyboardButton(
                "⬅️ Previous", callback_data=f"list:{pincode}:{page-1}"
            ))
        if end_idx < len(products):
            nav_buttons.append(InlineKeyboardButton(
                "Next ➡️", callback_data=f"list:{pincode}:{page+1}"
            ))
        
        if nav_buttons:
            keyboard.append(nav_buttons)
        
        # Back button
        keyboard.append([InlineKeyboardButton("🔙 Back to Menu", callback_data="main_menu")])
        
        return InlineKeyboardMarkup(keyboard)
    
    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /start command"""
        if not await self.authorize_update(update):
            return
        welcome_text = """
🤖 **Welcome to HotWheels Monitor Bot!**

I can help you:
• 🔍 Browse all HotWheels on FirstCry
• 📋 Manage your watchlist
• 🔔 Get notified when products are back in stock
• 🧪 Test notifications

Choose an option below:
        """
        
        await update.message.reply_text(
            welcome_text,
            reply_markup=self.get_main_menu(),
            parse_mode='Markdown'
        )
    
    async def handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle callback queries"""
        if not await self.authorize_update(update):
            return
        query = update.callback_query
        user_id = query.from_user.id
        route = parse_callback_data(query.data)
        if route is None:
            await self.recover_callback(
                query,
                "This button is outdated or invalid. Please choose an option from the refreshed menu.",
            )
            return

        if route.kind == "main_menu":
            await query.answer()
            await query.edit_message_text(
                "🤖 **HotWheels Monitor Bot**\n\nChoose an option:",
                reply_markup=self.get_main_menu(),
                parse_mode='Markdown'
            )

        elif route.kind == "browse":
            await query.answer()
            await query.edit_message_text(
                "📍 **Select your pincode to browse HotWheels:**",
                reply_markup=self.get_pincode_menu(),
                parse_mode='Markdown'
            )

        elif route.kind == "pincode":
            await self.show_hotwheels_list(
                query, route.pincode, page=0, acknowledge=True
            )

        elif route.kind == "custom_pincode":
            await query.answer()
            self.user_states[user_id] = "waiting_pincode"
            await query.edit_message_text(
                "📍 **Enter your pincode:**\n\nSend me a message with your 6-digit pincode.",
                parse_mode='Markdown'
            )

        elif route.kind == "list":
            await self.show_hotwheels_list(
                query, route.pincode, route.page, acknowledge=True
            )

        elif route.kind == "catalog_retry":
            await self.show_hotwheels_list(
                query, route.pincode, page=0, acknowledge=True, force_refresh=True
            )

        elif route.kind in {"product", "add"}:
            await self.recover_callback(query, "That catalog button is outdated. Open the refreshed list.")

        elif route.kind == "product_v2":
            await self.show_product_details(
                query,
                route.product_index,
                route.pincode,
                page=route.page,
                generation=route.generation,
                acknowledge=True,
            )

        elif route.kind == "watchlist":
            await query.answer()
            await self.show_watchlist(query)

        elif route.kind == "add_product":
            await query.answer()
            await query.edit_message_text(
                "➕ **Add Product to Watchlist**\n\nUse the Browse option to find products, then add them to your watchlist!",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("🔍 Browse HotWheels", callback_data="browse")
                ]]),
                parse_mode='Markdown'
            )

        elif route.kind == "settings":
            await query.answer()
            await self.show_settings(query)

        elif route.kind == "test":
            await self.test_notifications(query)

        elif route.kind == "add_v2":
            await self.add_to_watchlist(
                query,
                route.product_index,
                pincode=route.pincode,
                page=route.page,
                generation=route.generation,
            )

        elif route.kind == "manage":
            await self.show_managed_product(query, route.token)

        elif route.kind == "remove":
            await self.confirm_remove_product(query, route.token)

        elif route.kind == "remove_confirm":
            await self.remove_product(query, route.nonce)

        elif route.kind == "pin_edit":
            await self.request_pincode_change(query, route.token)

    async def recover_callback(self, query, reason):
        """Replace an unusable callback with a safe, actionable menu."""
        await query.answer(reason, show_alert=True)
        await query.edit_message_text(
            "⚠️ **That action is no longer available**\n\n"
            "The catalog or bot menu may have changed. Choose a fresh option below.",
            reply_markup=self.get_main_menu(),
            parse_mode='Markdown',
        )

    async def show_settings(self, query):
        """Show the settings that are safe to expose in chat."""
        text = (
            "⚙️ **Settings**\n\n"
            f"• Watchlist limit: **{self.watchlist_limit} products**\n"
            f"• Owner rate limit: **{self.rate_limiter.limit} actions/minute**\n"
            f"• Concurrent retailer requests: **{self.scrape_worker_limit}**\n"
            f"• Concurrent Telegram updates: **{self.concurrent_update_limit}**\n"
            f"• Catalog deadline: **{self.catalog_timeout} seconds**\n"
            f"• Product-detail deadline: **{self.details_timeout} seconds**\n"
            "• Access: **private owner-only chat**\n\n"
            "Notification credentials and advanced settings are managed through "
            "your private environment or GitHub Actions secrets; they are never shown here."
        )
        keyboard = [
            [InlineKeyboardButton("🧪 Test Notifications", callback_data="test")],
            [InlineKeyboardButton("📋 My Watchlist", callback_data="watchlist")],
            [InlineKeyboardButton("🔙 Back to Menu", callback_data="main_menu")],
        ]
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown',
        )

    async def show_managed_product(self, query, token):
        """Show safe actions for one stable watchlist identity."""
        self.user_states.pop(query.from_user.id, None)
        config, product = await self._load_managed_product(token)
        del config
        if product is None:
            await self.recover_callback(
                query, "That watchlist item no longer exists or is ambiguous."
            )
            return
        await query.answer()
        text = (
            "⚙️ **Manage watchlist item**\n\n"
            f"🚗 {product['title']}\n"
            f"📍 Pincode: {product['pincode']}\n"
            f"🔗 {product['url']}\n\n"
            "Choose the change you want to make."
        )
        keyboard = [
            [InlineKeyboardButton(
                "📍 Change pincode", callback_data=f"pin-edit:{token}"
            )],
            [InlineKeyboardButton(
                "🗑️ Remove from watchlist", callback_data=f"remove:{token}"
            )],
            [InlineKeyboardButton("🔙 Back to Watchlist", callback_data="watchlist")],
        ]
        await query.edit_message_text(
            text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown"
        )

    async def confirm_remove_product(self, query, token):
        """Require a short-lived, item-bound confirmation before deletion."""
        config, product = await self._load_managed_product(token)
        del config
        if product is None:
            await self.recover_callback(query, "That watchlist item no longer exists.")
            return
        self._prune_pending_mutations()
        nonce = secrets.token_urlsafe(9)
        self.pending_mutations[nonce] = {
            "owner_id": query.from_user.id,
            "product_id": product["id"],
            "state_key": product_state_key(product),
            "snapshot": (
                product["id"],
                product.get("url"),
                str(product.get("pincode")),
                product.get("state_version", 0),
            ),
            "expires_at": time.monotonic() + MUTATION_CONFIRMATION_SECONDS,
            "completed": False,
        }
        await query.answer()
        keyboard = [
            [InlineKeyboardButton(
                "✅ Yes, remove it", callback_data=f"remove-confirm:{nonce}"
            )],
            [InlineKeyboardButton("Cancel", callback_data=f"manage:{token}")],
        ]
        await query.edit_message_text(
            "🗑️ **Confirm removal**\n\n"
            f"Remove **{product['title']}** for pincode **{product['pincode']}**?\n\n"
            "Monitoring for this exact item will stop. This action cannot be undone.",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown",
        )

    async def remove_product(self, query, nonce):
        """Apply an authorized confirmed removal exactly once."""
        self._prune_pending_mutations()
        mutation = self.pending_mutations.get(nonce)
        if mutation is None or mutation["owner_id"] != query.from_user.id:
            await self.recover_callback(
                query, "That removal confirmation expired or is no longer valid."
            )
            return

        if mutation["completed"]:
            await query.answer("This item was already removed.", show_alert=True)
            await self.show_watchlist(query)
            return

        try:
            async with self._config_mutation_lock:
                result = await self.run_file_operation(
                    self.remove_confirmed_product, mutation
                )
        except (WatchlistConflictError, WatchlistLockTimeout):
            await query.answer(
                "The watchlist changed concurrently. Reload it and retry.",
                show_alert=True,
            )
            await self.show_watchlist(query)
            return
        if result.status == "changed":
            await self.recover_callback(
                query,
                "That item changed after this confirmation was created. Review it again.",
            )
            return
        if result.status == "missing":
            mutation["completed"] = True
            await query.answer("This item was already removed.", show_alert=True)
            await self.show_watchlist(query)
            return
        mutation["completed"] = True
        cleaned = await self.run_file_operation(
            self.cleanup_monitor_state, {mutation["state_key"]}
        )
        await query.answer("✅ Removed from watchlist.")
        await self.show_watchlist(query)
        if not cleaned:
            logging.warning(
                "Removal succeeded; deferred state cleanup for product_id=%s",
                mutation["product_id"],
            )

    async def request_pincode_change(self, query, token):
        """Begin a pincode update bound to a stable product identity."""
        config, product = await self._load_managed_product(token)
        del config
        if product is None:
            await self.recover_callback(query, "That watchlist item no longer exists.")
            return
        self.user_states[query.from_user.id] = {
            "action": "change_pincode",
            "product_id": product["id"],
            "old_state_key": product_state_key(product),
        }
        await query.answer()
        await query.edit_message_text(
            "📍 **Change delivery pincode**\n\n"
            f"Current pincode: **{product['pincode']}**\n"
            "Send the new 6-digit pincode as a message.\n\n"
            "The item will keep the same identity, but its old alert history will be reset.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("Cancel", callback_data=f"manage:{token}")
            ]]),
            parse_mode="Markdown",
        )
    
    async def show_hotwheels_list(self, query, pincode, page=0, acknowledge=False,
                                  force_refresh=False):
        """Show bounded catalog metadata with explicit age and coverage."""
        if acknowledge:
            await query.answer()
        user_id = query.from_user.id
        self.user_states[f"{user_id}_pincode"] = pincode
        self.user_states[f"{user_id}_page"] = page
        if not await self._observe_config_revision():
            await query.edit_message_text(
                "⚠️ **Local configuration could not be verified**\n\n"
                "Catalog metadata was cleared. Restore the configuration before browsing.",
                parse_mode="Markdown",
            )
            return
        expected_revision = self._catalog_config_revision
        view = self.catalog_cache.view(pincode)
        notice = None

        if force_refresh or view is None or view.stale:
            token, rejection = self.catalog_cache.start(pincode)
            if token is None:
                if rejection == "busy":
                    notice = "A catalog refresh is already running."
                elif rejection == "global_rate_limited":
                    notice = "Catalog refreshes are rate limited across pincodes. Please retry later."
                else:
                    notice = f"Refresh is rate limited to once every {CATALOG_REFRESH_COOLDOWN_SECONDS} seconds per pincode."
            else:
                lease = {"worker_done": False, "abandoned": False}

                def worker_completed():
                    lease["worker_done"] = True
                    if lease["abandoned"]:
                        self.catalog_cache.finish(pincode, token)

                try:
                    await query.edit_message_text(
                        "🔍 **Refreshing catalog metadata...**\n\nThis may take a moment...",
                        parse_mode="Markdown",
                    )
                except BaseException:
                    self.catalog_cache.finish(pincode, token)
                    raise
                try:
                    result = await self.run_scrape(
                        user_id, self.scraper.search_hotwheels,
                        pincode=pincode, max_pages=1, timeout=self.catalog_timeout,
                        on_complete=worker_completed,
                    )
                except ScrapeBusyError:
                    self.catalog_cache.finish(pincode, token)
                    notice = "A scrape worker is busy."
                except ScrapeTimeoutError:
                    lease["abandoned"] = True
                    if lease["worker_done"]:
                        self.catalog_cache.finish(pincode, token)
                    notice = "FirstCry took too long to respond."
                except asyncio.CancelledError:
                    lease["abandoned"] = True
                    if lease["worker_done"]:
                        self.catalog_cache.finish(pincode, token)
                    raise
                except Exception:
                    logging.exception("Catalog metadata refresh failed")
                    self.catalog_cache.finish(pincode, token)
                    notice = "Catalog refresh failed."
                else:
                    try:
                        config_ready = await self._observe_config_revision()
                    except BaseException:
                        self.catalog_cache.finish(pincode, token)
                        raise
                    if not config_ready:
                        self.catalog_cache.finish(pincode, token)
                        notice = "Local configuration could not be verified."
                    elif result.status == CatalogSearchStatus.UNAVAILABLE:
                        self.catalog_cache.finish(pincode, token)
                        notice = "Catalog refresh could not be verified."
                    else:
                        try:
                            committed = await self.run_file_operation(
                                self._commit_catalog_if_config_current,
                                pincode, token, result, expected_revision,
                            )
                        except asyncio.CancelledError:
                            # The file worker owns the token until its locked
                            # revision check and commit have finished.
                            raise
                        if not committed:
                            notice = "A newer catalog change superseded this refresh."
                view = self.catalog_cache.view(pincode)

        if view is None:
            await query.edit_message_text(
                "⚠️ **Catalog metadata unavailable**\n\n"
                f"{notice or 'No confirmed products were returned.'} Please retry later.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Retry", callback_data=f"catalog-retry:{pincode}")],
                    [InlineKeyboardButton("🔙 Back to Menu", callback_data="main_menu")],
                ]), parse_mode="Markdown",
            )
            return
        else:
            products = list(view.entry.products)
            coverage = view.entry.result
            updated_at = view.entry.updated_at
            stale = view.stale

        if not products:
            updated_label = (datetime.fromtimestamp(updated_at, timezone.utc)
                             .strftime("%Y-%m-%d %H:%M UTC")
                             if updated_at is not None else "unknown")
            await query.edit_message_text(
                "⚠️ **Catalog coverage is partial**\n\n"
                "No products were confirmed in the single catalog sample. "
                "More products may exist; this is not a verified empty catalog.\n"
                + f"Metadata last updated: {updated_label}.\n"
                + ("Metadata is stale. " if stale else "Metadata cache is within its TTL. ")
                + "Stock was not checked.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Retry", callback_data=f"catalog-retry:{pincode}")],
                    [InlineKeyboardButton("🔙 Back to Menu", callback_data="main_menu")],
                ]), parse_mode="Markdown",
            )
            return

        start_index = page * 5
        if page < 0 or start_index >= len(products):
            await query.edit_message_text(
                "⚠️ **That catalog page is no longer available**\n\n"
                "The product list may have changed. Start again from the first page.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Open First Page", callback_data=f"list:{pincode}:0")],
                    [InlineKeyboardButton("🔙 Back to Menu", callback_data="main_menu")],
                ]), parse_mode="Markdown",
            )
            return

        text = f"🚗 **HotWheels Products (Pincode: {pincode})**\n\n"
        text += f"Found {len(products)} catalog products. Page {page + 1}.\n"
        if updated_at is not None:
            timestamp = datetime.fromtimestamp(updated_at, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            text += f"Metadata last updated: {timestamp}.\n"
        else:
            text += "Metadata last updated: unknown.\n"
        text += "⚠️ Metadata is stale.\n" if stale else "Metadata cache is within its TTL.\n"
        if coverage and (coverage.status == CatalogSearchStatus.PARTIAL or coverage.truncated):
            text += "⚠️ Catalog coverage is partial; more products may exist.\n"
            if coverage.skipped_candidates:
                text += "Some candidate products could not be parsed.\n"
            if coverage.truncated:
                text += "The in-memory catalog list reached its product limit.\n"
        else:
            text += "Catalog coverage is not verified.\n"
        text += "Catalog metadata is not live stock; details and monitor checks fetch stock separately.\n"
        if notice:
            text += f"{notice}\n"
        text += "\n"

        keyboard = self.get_product_list_keyboard(products, page, pincode)
        keyboard = InlineKeyboardMarkup([
            *keyboard.inline_keyboard,
            [InlineKeyboardButton("🔄 Refresh catalog", callback_data=f"catalog-retry:{pincode}")],
        ])
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")

    async def show_product_details(
        self, query, product_idx, pincode, page=0, acknowledge=False,
        generation=None,
    ):
        """Show detailed product information"""
        cache_key = f"products_{pincode}"
        products = self.products_cache.get(cache_key, [])
        if generation is not None:
            view = self.catalog_cache.view(pincode)
            if view is None or view.entry.generation != generation:
                await self.recover_callback(query, "That catalog button is stale. Open a fresh list.")
                return
        
        if product_idx is None or product_idx < 0 or product_idx >= len(products):
            await self.recover_callback(
                query, "That product is no longer in the current catalog."
            )
            return
        
        product = products[product_idx]
        try:
            validate_product(product.get('title'), product.get('url'), pincode)
        except ProductInputError as error:
            logging.warning("Rejected unsafe catalog product: %s", error)
            await self.recover_callback(
                query, f"That catalog product is invalid: {error}"
            )
            return

        if acknowledge:
            await query.answer()
        
        await query.edit_message_text(
            "🔎 **Checking current product details...**\n\n"
            "This can take a few seconds, but other bot actions remain available.",
            parse_mode="Markdown",
        )
        try:
            details = await self.run_scrape(
                query.from_user.id,
                self.scraper.get_product_details,
                product['url'],
                pincode,
                timeout=self.details_timeout,
            )
        except ScrapeBusyError:
            await query.edit_message_text(
                "⏳ **Another product check is already running**\n\n"
                "Wait for it to finish, then try this product again.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        "🔙 Back to List", callback_data=f"list:{pincode}:{page}"
                    )
                ]]),
                parse_mode="Markdown",
            )
            return
        except ScrapeTimeoutError:
            await query.edit_message_text(
                "⌛ **The product check timed out**\n\n"
                "FirstCry did not respond before the deadline. No watchlist change was made.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(
                        "🔄 Retry", callback_data=(
                            f"product2:{pincode}:{page}:{generation}:{product_idx}"
                            if generation is not None else "main_menu"
                        )
                    )],
                    [InlineKeyboardButton(
                        "🔙 Back to List", callback_data=f"list:{pincode}:{page}"
                    )],
                ]),
                parse_mode="Markdown",
            )
            return
        
        text = f"🚗 **{product['title']}**\n\n"
        text += f"💰 **Price:** {product['price']}\n"
        text += (
            f"📦 **Stock:** {stock_emoji(details.get('stock_status'))} "
            f"{stock_label(details.get('stock_status'))}\n"
        )
        text += f"📍 **Pincode:** {pincode}\n\n"
        text += f"🔗 **URL:** {product['url']}\n\n"
        
        keyboard = [
            [InlineKeyboardButton(
                "➕ Add to Watchlist",
                callback_data=(
                    f"add2:{pincode}:{page}:{generation}:{product_idx}"
                    if generation is not None else "main_menu"
                ),
            )],
            [InlineKeyboardButton(
                "🔙 Back to List", callback_data=f"list:{pincode}:{page}"
            )]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
    
    async def add_to_watchlist(self, query, product_idx, pincode=None, page=0,
                               generation=None):
        """Add product to watchlist"""
        user_id = query.from_user.id
        pincode = pincode or self.user_states.get(f"{user_id}_pincode", "400001")
        cache_key = f"products_{pincode}"
        products = self.products_cache.get(cache_key, [])
        if generation is not None:
            view = self.catalog_cache.view(pincode)
            if view is None or view.entry.generation != generation:
                await self.recover_callback(query, "That catalog button is stale. Open a fresh list.")
                return
        
        if product_idx is None or product_idx < 0 or product_idx >= len(products):
            await self.recover_callback(
                query, "That product is no longer in the current catalog."
            )
            return
        
        product = products[product_idx]
        try:
            validated = validate_product(product.get('title'), product.get('url'), pincode)
        except ProductInputError as error:
            logging.warning("Rejected unsafe catalog product: %s", error)
            await query.answer(f"❌ Cannot add product: {error}", show_alert=True)
            return
        
        try:
            async with self._config_mutation_lock:
                result = await self.run_file_operation(
                    self.add_validated_product, validated
                )
        except (WatchlistConflictError, WatchlistLockTimeout):
            await query.answer(
                "The watchlist changed concurrently. Please retry.", show_alert=True
            )
            return

        if result.status == "duplicate":
            await query.answer("❌ Product already in watchlist!")
            return
        if result.status == "limit":
            await query.answer(
                f"❌ Watchlist limit reached ({self.watchlist_limit} products).",
                show_alert=True,
            )
            return
        
        await query.answer("✅ Added to watchlist!")
        
        # Show updated product details
        await self.show_product_details(
            query, product_idx, pincode, page=page, acknowledge=False
        )
    
    async def show_watchlist(self, query):
        """Show user's watchlist"""
        self.user_states.pop(query.from_user.id, None)
        config = await self.run_file_operation(self.load_config)
        products = config.get('products', [])
        
        if not products:
            text = "📭 **Your watchlist is empty!**\n\nUse the Browse option to find and add HotWheels products."
            keyboard = [[InlineKeyboardButton("🔍 Browse HotWheels", callback_data="browse")]]
        else:
            text = f"📋 **Your Watchlist ({len(products)} products)**\n\n"
            keyboard = []
            for i, product in enumerate(products, 1):
                text += f"{i}. {product['title']}\n"
                text += f"   📍 Pincode: {product.get('pincode', 'N/A')}\n"
                text += f"   🔗 {product['url']}\n\n"
                token = management_token(product.get("id"))
                if token:
                    keyboard.append([InlineKeyboardButton(
                        f"⚙️ Manage {i}: {product['title'][:24]}",
                        callback_data=f"manage:{token}",
                    )])
            
            keyboard.extend([
                [InlineKeyboardButton("🔍 Browse More", callback_data="browse")],
                [InlineKeyboardButton("🧪 Test Monitor", callback_data="test")]
            ])
        
        keyboard.append([InlineKeyboardButton("🔙 Back to Menu", callback_data="main_menu")])
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
    
    async def test_notifications(self, query):
        """Test notification system"""
        from monitor import send_telegram
        
        test_message = "🧪 **Test notification from HotWheels Monitor!**\n\nYour Telegram notifications are working correctly! 🎉"
        
        try:
            success = await self.run_scrape(
                query.from_user.id,
                send_telegram,
                self.bot_token,
                str(query.from_user.id),
                test_message,
                timeout=self.details_timeout,
            )
        except ScrapeBusyError:
            await query.answer("⏳ Another network request is still running.")
            return
        except ScrapeTimeoutError:
            await query.answer("⌛ Telegram did not respond before the timeout.")
            return
        
        if success:
            await query.answer("✅ Test notification sent!")
        else:
            await query.answer("❌ Failed to send test notification!")
    
    async def handle_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle text messages"""
        if not update.message or not update.message.from_user:
            return
        if not await self.authorize_update(update):
            return
            
        user_id = update.message.from_user.id
        text = update.message.text.strip()
        
        interaction = self.user_states.get(user_id)
        if interaction == "waiting_pincode":
            try:
                pincode = validate_pincode(text)
            except ProductInputError:
                pincode = None
            if pincode:
                # Create a mock query object for show_hotwheels_list
                class MockQuery:
                    def __init__(self, message):
                        self.message = message
                        self.from_user = message.from_user
                    
                    async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
                        await self.message.reply_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
                
                mock_query = MockQuery(update.message)
                await self.show_hotwheels_list(mock_query, pincode)
                self.user_states[user_id] = None
            else:
                await update.message.reply_text(
                    "❌ **Invalid pincode!**\n\nPlease enter a valid 6-digit pincode.",
                    parse_mode='Markdown'
                )
        elif (
            isinstance(interaction, dict)
            and interaction.get("action") == "change_pincode"
        ):
            try:
                pincode = validate_pincode(text)
            except ProductInputError:
                await update.message.reply_text(
                    "❌ **Invalid pincode!**\n\nPlease enter a valid 6-digit pincode.",
                    parse_mode="Markdown",
                )
                return

            try:
                async with self._config_mutation_lock:
                    result = await self.run_file_operation(
                        self.change_managed_pincode,
                        interaction["product_id"],
                        pincode,
                    )
            except (WatchlistConflictError, WatchlistLockTimeout):
                await update.message.reply_text(
                    "⚠️ The watchlist changed concurrently. Reload it and retry.",
                    reply_markup=self.get_main_menu(),
                )
                return

            if result.status == "missing":
                self.user_states.pop(user_id, None)
                await update.message.reply_text(
                    "⚠️ That watchlist item no longer exists. Open the refreshed watchlist.",
                    reply_markup=self.get_main_menu(),
                )
                return
            if result.status == "unchanged":
                self.user_states.pop(user_id, None)
                await update.message.reply_text(
                    f"ℹ️ The pincode is already **{pincode}**. Nothing was changed.",
                    reply_markup=self.get_main_menu(),
                    parse_mode="Markdown",
                )
                return
            if result.status == "duplicate":
                self.user_states.pop(user_id, None)
                await update.message.reply_text(
                    "⚠️ This product is already watched for that pincode. "
                    "No duplicate was created.",
                    reply_markup=self.get_main_menu(),
                )
                return

            updated_product = result.product
            self.user_states.pop(user_id, None)
            cleaned = await self.run_file_operation(
                self.cleanup_monitor_state, {interaction["old_state_key"]}
            )
            cleanup_note = ""
            if not cleaned:
                cleanup_note = (
                    "\n\nThe old local history will be cleaned automatically on the next monitor run."
                )
            await update.message.reply_text(
                "✅ **Pincode updated**\n\n"
                f"{updated_product['title']} will now be checked for **{pincode}**. "
                f"Its alert history was reset.{cleanup_note}",
                reply_markup=self.get_main_menu(),
                parse_mode="Markdown",
            )
        else:
            await update.message.reply_text(
                "🤖 **HotWheels Monitor Bot**\n\nUse the menu below to get started!",
                reply_markup=self.get_main_menu(),
                parse_mode='Markdown'
            )
    
    def build_application(self):
        """Build the Telegram application with bounded update concurrency."""
        return (
            Application.builder()
            .token(self.bot_token)
            .concurrent_updates(self.concurrent_update_limit)
            .post_shutdown(self.shutdown)
            .build()
        )

    def run(self):
        """Start the bot"""
        if not self.bot_token:
            logging.error("TELEGRAM_BOT_TOKEN not found in environment variables!")
            return
        if self.owner_user_id is None:
            logging.error(
                "TELEGRAM_OWNER_ID is required and must be a positive Telegram user ID; "
                "refusing to start an unauthenticated bot"
            )
            return
        try:
            self.load_config()
        except ConfigValidationError as error:
            logging.error("Invalid configuration; refusing to start bot:\n%s", error)
            return
        
        application = self.build_application()
        
        # Add handlers
        application.add_handler(CommandHandler("start", self.start_command))
        application.add_handler(CallbackQueryHandler(self.handle_callback))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_message))
        
        logging.info("🤖 Starting HotWheels Monitor Bot...")
        application.run_polling()

if __name__ == "__main__":
    bot = HotWheelsBot()
    bot.run()
