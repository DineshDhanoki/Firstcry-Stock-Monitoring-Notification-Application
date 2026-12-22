import asyncio
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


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


class FakeButton:
    def __init__(self, text, callback_data):
        self.text = text
        self.callback_data = callback_data


class FakeMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


telegram_stub = sys.modules.get("telegram") or types.ModuleType("telegram")
telegram_stub.Update = getattr(telegram_stub, "Update", object)
telegram_stub.InlineKeyboardButton = getattr(
    telegram_stub, "InlineKeyboardButton", FakeButton
)
telegram_stub.InlineKeyboardMarkup = getattr(
    telegram_stub, "InlineKeyboardMarkup", FakeMarkup
)
sys.modules.setdefault("telegram", telegram_stub)

telegram_ext_stub = sys.modules.get("telegram.ext") or types.ModuleType("telegram.ext")
telegram_ext_stub.Application = getattr(telegram_ext_stub, "Application", object)
telegram_ext_stub.CommandHandler = getattr(telegram_ext_stub, "CommandHandler", object)
telegram_ext_stub.CallbackQueryHandler = getattr(
    telegram_ext_stub, "CallbackQueryHandler", object
)
telegram_ext_stub.MessageHandler = getattr(telegram_ext_stub, "MessageHandler", object)
telegram_ext_stub.filters = getattr(telegram_ext_stub, "filters", SimpleNamespace())
telegram_ext_stub.ContextTypes = getattr(
    telegram_ext_stub, "ContextTypes", SimpleNamespace(DEFAULT_TYPE=object)
)
sys.modules.setdefault("telegram.ext", telegram_ext_stub)

dotenv_stub = sys.modules.get("dotenv") or types.ModuleType("dotenv")
dotenv_stub.load_dotenv = getattr(dotenv_stub, "load_dotenv", lambda: None)
sys.modules.setdefault("dotenv", dotenv_stub)

yaml_stub = sys.modules.get("yaml") or types.ModuleType("yaml")
yaml_stub.safe_load = getattr(yaml_stub, "safe_load", lambda _handle: {})
yaml_stub.safe_dump = getattr(yaml_stub, "safe_dump", lambda *_args, **_kwargs: None)
sys.modules.setdefault("yaml", yaml_stub)

telegram_bot = load_module(
    "telegram_bot_authorization_under_test", APP / "telegram_bot.py"
)


class FakeMessage:
    def __init__(self, user_id, chat_id=None, chat_type="private", text="hello"):
        self.from_user = SimpleNamespace(id=user_id)
        self.chat = SimpleNamespace(
            id=user_id if chat_id is None else chat_id,
            type=chat_type,
        )
        self.text = text
        self.replies = []

    async def reply_text(self, text, reply_markup=None, parse_mode=None):
        self.replies.append(
            {"text": text, "reply_markup": reply_markup, "parse_mode": parse_mode}
        )


class FakeQuery:
    def __init__(self, user_id, data="watchlist", chat_id=None, chat_type="private"):
        self.from_user = SimpleNamespace(id=user_id)
        self.message = SimpleNamespace(
            chat=SimpleNamespace(
                id=user_id if chat_id is None else chat_id,
                type=chat_type,
            )
        )
        self.data = data
        self.answers = []
        self.edits = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append({"text": text, "show_alert": show_alert})

    async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
        self.edits.append(
            {"text": text, "reply_markup": reply_markup, "parse_mode": parse_mode}
        )


class FakeUpdate:
    def __init__(self, message=None, query=None):
        self.message = message
        self.callback_query = query
        source = query or message
        self.effective_user = source.from_user if source else None
        self.effective_chat = source.message.chat if query else (message.chat if message else None)


def make_bot(owner_id=101):
    with patch.dict(
        os.environ,
        {
            "TELEGRAM_OWNER_ID": str(owner_id),
            "TELEGRAM_BOT_TOKEN": "test-token",
        },
        clear=True,
    ):
        return telegram_bot.HotWheelsBot()


class TelegramAuthorizationTests(unittest.TestCase):
    def test_settings_button_has_a_real_safe_destination(self):
        bot = make_bot()
        query = FakeQuery(101, data="settings")

        asyncio.run(bot.handle_callback(FakeUpdate(query=query), None))

        self.assertIn("Settings", query.edits[-1]["text"])
        self.assertIn("private owner-only", query.edits[-1]["text"])
        callbacks = [
            button.callback_data
            for row in query.edits[-1]["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertEqual(["test", "watchlist", "main_menu"], callbacks)

    def test_product_back_button_restores_same_pincode_and_page(self):
        bot = make_bot()
        products = [
            {
                "title": f"Product {index}",
                "url": (
                    "https://www.firstcry.com/hot-wheels/"
                    f"product-{index}/{index + 1}/product-detail"
                ),
                "price": "100",
                "stock_status": "unknown",
            }
            for index in range(7)
        ]
        bot.products_cache["products_560001"] = products
        bot.scraper.get_product_details = Mock(
            return_value={"stock_status": "unknown"}
        )
        product_query = FakeQuery(101, data="product:560001:1:5")

        asyncio.run(bot.handle_callback(FakeUpdate(query=product_query), None))

        detail_keyboard = product_query.edits[-1]["reply_markup"].inline_keyboard
        self.assertEqual("list:560001:1", detail_keyboard[1][0].callback_data)

        back_query = FakeQuery(101, data=detail_keyboard[1][0].callback_data)
        asyncio.run(bot.handle_callback(FakeUpdate(query=back_query), None))

        self.assertIn("Pincode: 560001", back_query.edits[-1]["text"])
        self.assertIn("Page 2", back_query.edits[-1]["text"])

    def test_unknown_or_old_callback_recovers_with_fresh_menu(self):
        bot = make_bot()
        query = FakeQuery(101, data="page_1")

        asyncio.run(bot.handle_callback(FakeUpdate(query=query), None))

        self.assertTrue(query.answers[-1]["show_alert"])
        self.assertIn("outdated", query.answers[-1]["text"])
        self.assertIn("no longer available", query.edits[-1]["text"])
        self.assertIsNotNone(query.edits[-1]["reply_markup"])

    def test_expired_product_callback_recovers_instead_of_defaulting(self):
        bot = make_bot()
        query = FakeQuery(101, data="product:400001:0:0")

        asyncio.run(bot.handle_callback(FakeUpdate(query=query), None))

        self.assertTrue(query.answers[-1]["show_alert"])
        self.assertIn("no longer in the current catalog", query.answers[-1]["text"])
        self.assertIn("fresh option", query.edits[-1]["text"])

    def test_every_generated_keyboard_action_has_a_route(self):
        bot = make_bot()
        products = [
            {"title": f"Product {index}", "stock_status": "unknown"}
            for index in range(7)
        ]
        markups = [
            bot.get_main_menu(),
            bot.get_pincode_menu(),
            bot.get_product_list_keyboard(products, page=0, pincode="400001"),
            bot.get_product_list_keyboard(products, page=1, pincode="400001"),
        ]

        callbacks = {
            button.callback_data
            for markup in markups
            for row in markup.inline_keyboard
            for button in row
        }

        self.assertTrue(callbacks)
        for callback in callbacks:
            with self.subTest(callback=callback):
                self.assertIsNotNone(telegram_bot.parse_callback_data(callback))

        representative_dynamic_actions = {
            "list:400001:0": "list",
            "product:400001:0:0": "product",
            "add:400001:0:0": "add",
        }
        for callback, kind in representative_dynamic_actions.items():
            self.assertEqual(kind, telegram_bot.parse_callback_data(callback).kind)

    def test_dispatcher_handles_every_rendered_action_kind(self):
        representatives = {
            "main_menu": "main_menu",
            "browse": "browse",
            "custom_pincode": "custom_pincode",
            "add_product": "add_product",
            "settings": "settings",
            "watchlist": "watchlist",
            "test": "test",
            "pincode": "pin:400001",
            "list": "list:400001:0",
            "product": "product:400001:0:0",
            "add": "add:400001:0:0",
        }

        self.assertEqual(
            set(telegram_bot.STATIC_CALLBACKS) | {"pincode", "list", "product", "add"},
            set(representatives),
        )

        for kind, callback in representatives.items():
            with self.subTest(kind=kind):
                bot = make_bot()
                query = FakeQuery(101, data=callback)
                bot.show_watchlist = AsyncMock()
                bot.test_notifications = AsyncMock()
                bot.show_hotwheels_list = AsyncMock()
                bot.show_product_details = AsyncMock()
                bot.add_to_watchlist = AsyncMock()

                asyncio.run(bot.handle_callback(FakeUpdate(query=query), None))

                if kind == "watchlist":
                    bot.show_watchlist.assert_awaited_once_with(query)
                elif kind == "test":
                    bot.test_notifications.assert_awaited_once_with(query)
                elif kind in {"pincode", "list"}:
                    bot.show_hotwheels_list.assert_awaited_once()
                elif kind == "product":
                    bot.show_product_details.assert_awaited_once()
                elif kind == "add":
                    bot.add_to_watchlist.assert_awaited_once()
                else:
                    self.assertEqual(1, len(query.edits))

    def test_owner_can_open_menu_in_private_chat(self):
        bot = make_bot()
        message = FakeMessage(101)

        asyncio.run(bot.start_command(FakeUpdate(message=message), None))

        self.assertIn("Welcome", message.replies[-1]["text"])
        self.assertIsNotNone(message.replies[-1]["reply_markup"])

    def test_two_other_users_cannot_view_the_watchlist(self):
        bot = make_bot()
        bot.load_config = Mock(return_value={"products": [{"title": "private"}]})

        for user_id in (202, 303):
            query = FakeQuery(user_id, data="watchlist")
            asyncio.run(bot.handle_callback(FakeUpdate(query=query), None))
            self.assertIn("owner-only", query.answers[-1]["text"])
            self.assertTrue(query.answers[-1]["show_alert"])
            self.assertEqual([], query.edits)

        bot.load_config.assert_not_called()

    def test_unauthorized_text_cannot_enter_or_mutate_interaction_state(self):
        bot = make_bot()
        bot.user_states[202] = "waiting_pincode"
        message = FakeMessage(202, text="400001")
        bot.show_hotwheels_list = AsyncMock()

        asyncio.run(bot.handle_message(FakeUpdate(message=message), None))

        bot.show_hotwheels_list.assert_not_awaited()
        self.assertEqual("waiting_pincode", bot.user_states[202])
        self.assertIn("owner-only", message.replies[-1]["text"])

    def test_repeated_unauthorized_spam_stops_generating_bot_replies(self):
        bot = make_bot()
        messages = [FakeMessage(202) for _ in range(5)]

        for message in messages:
            asyncio.run(bot.start_command(FakeUpdate(message=message), None))

        self.assertEqual(3, sum(bool(message.replies) for message in messages))

    def test_owner_is_denied_in_group_chat_to_prevent_data_disclosure(self):
        bot = make_bot()
        message = FakeMessage(101, chat_id=-500, chat_type="group")

        asyncio.run(bot.start_command(FakeUpdate(message=message), None))

        self.assertEqual(1, len(message.replies))
        self.assertIn("owner-only", message.replies[0]["text"])
        self.assertIsNone(message.replies[0]["reply_markup"])

    def test_all_external_entry_points_call_the_authorization_gate(self):
        bot = make_bot()
        bot.authorize_update = AsyncMock(return_value=False)
        message = FakeMessage(101)
        query = FakeQuery(101)

        asyncio.run(bot.start_command(FakeUpdate(message=message), None))
        asyncio.run(bot.handle_callback(FakeUpdate(query=query), None))
        asyncio.run(bot.handle_message(FakeUpdate(message=message), None))

        self.assertEqual(3, bot.authorize_update.await_count)
        self.assertEqual([], message.replies)
        self.assertEqual([], query.answers)

    def test_rate_limit_blocks_excess_owner_updates(self):
        bot = make_bot()
        bot.rate_limiter = telegram_bot.SlidingWindowRateLimiter(
            limit=1,
            clock=lambda: 100.0,
        )
        first = FakeMessage(101)
        second = FakeMessage(101)

        asyncio.run(bot.start_command(FakeUpdate(message=first), None))
        asyncio.run(bot.start_command(FakeUpdate(message=second), None))

        self.assertIn("Welcome", first.replies[-1]["text"])
        self.assertIn("Too many requests", second.replies[-1]["text"])
        self.assertIsNone(second.replies[-1]["reply_markup"])

    def test_watchlist_quota_blocks_mutation(self):
        bot = make_bot()
        bot.watchlist_limit = 1
        bot.user_states["101_pincode"] = "400001"
        bot.products_cache["products_400001"] = [
            {"title": "New", "url": "https://www.firstcry.com/hot-wheels/new/1/product-detail", "price": "100"}
        ]
        bot.load_config = Mock(
            return_value={
                "products": [
                    {
                        "id": "existing",
                        "title": "Existing",
                        "url": "https://www.firstcry.com/existing",
                        "pincode": "400001",
                    }
                ]
            }
        )
        bot.save_config = Mock()
        query = FakeQuery(101)

        asyncio.run(bot.add_to_watchlist(query, 0))

        bot.save_config.assert_not_called()
        self.assertIn("limit reached", query.answers[-1]["text"])
        self.assertTrue(query.answers[-1]["show_alert"])

    def test_missing_owner_configuration_fails_closed(self):
        with patch.dict(
            os.environ,
            {"TELEGRAM_BOT_TOKEN": "test-token"},
            clear=True,
        ):
            bot = telegram_bot.HotWheelsBot()

        with self.assertLogs(level="ERROR") as logs:
            bot.run()

        self.assertIsNone(bot.owner_user_id)
        self.assertIn("refusing to start", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
