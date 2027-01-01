import requests, os, time, logging, argparse, random, math
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dotenv import load_dotenv
from stock_status import StockStatus, classify_stock_html, coerce_stock_status
from state_store import StateStoreError, create_state_store
from product_validation import ProductInputError, safe_firstcry_get, validate_product
from config_validation import (
    ConfigValidationError,
    load_config_file,
)
from watchlist_identity import active_state_keys, product_state_key
from watchlist_mutations import add_product, remove_product_by_id
from watchlist_store import LocalWatchlistStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

APP_DIRECTORY = Path(__file__).resolve().parent
CONFIG_FILE = str(APP_DIRECTORY / "config.yaml")
STATE_FILE = str(APP_DIRECTORY / "state.json")
RETRY_BASE_SECONDS = 60
RETRY_MAX_SECONDS = 3600
FETCH_ATTEMPTS = 3
FETCH_BACKOFF_MAX_SECONDS = 10
RUN_DEADLINE_SECONDS = 480
MIN_CHECK_SUCCESS_RATIO = 0.5
RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}
TRANSIENT_REQUEST_ERRORS = (
    TimeoutError,
    ConnectionError,
    getattr(getattr(requests, "exceptions", None), "Timeout", TimeoutError),
    getattr(getattr(requests, "exceptions", None), "ConnectionError", ConnectionError),
)
_state_store = None


@dataclass(frozen=True)
class MonitorHealth:
    checked: int
    succeeded: int
    unknown: int
    not_checked: int
    healthy: bool
    deferred: bool = False
    in_stock: int = 0
    out_of_stock: int = 0

    @property
    def unattempted(self):
        return self.not_checked


class RetailerBackoffRequired(RuntimeError):
    """The retailer requested a pause longer than this run can honor."""

# ---------- Helpers ----------
def load_yaml(path=CONFIG_FILE):
    return load_config_file(path)

def load_state():
    global _state_store
    if _state_store is None:
        _state_store = create_state_store(STATE_FILE)
    return _state_store.load()

def save_state(state):
    global _state_store
    if _state_store is None:
        _state_store = create_state_store(STATE_FILE)
        _state_store.load()
    _state_store.save(state)

# ---------- Notifications ----------
def send_telegram(bot_token, chat_id, message):
    if not bot_token or not chat_id:
        logging.warning("Telegram not configured")
        return False
    try:
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        response = requests.post(url, json={"chat_id": chat_id, "text": message}, timeout=10)
        response.raise_for_status()
        logging.info("Telegram notification sent successfully")
        return True
    except Exception as e:
        logging.error("Failed to send Telegram notification: %s", e)
        return False

def send_email(cfg, subject, body):
    if not cfg or not cfg.get("host"):
        logging.warning("Email not configured")
        return False
    try:
        import smtplib
        from email.message import EmailMessage
        msg = EmailMessage()
        msg["From"] = cfg["from_email"]
        msg["To"] = ",".join(cfg["to_emails"])
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP(cfg["host"], cfg["port"]) as server:
            if cfg.get("use_tls", True):
                server.starttls()
            server.login(cfg["username"], cfg["password"])
            server.send_message(msg)
        logging.info("Email notification sent successfully")
        return True
    except Exception as e:
        logging.error("Failed to send email notification: %s", e)
        return False

def send_whatsapp(cfg, message):
    if not cfg or not cfg.get("account_sid"):
        logging.warning("WhatsApp not configured")
        return False
    try:
        from twilio.rest import Client
        client = Client(cfg["account_sid"], cfg["auth_token"])
        message_obj = client.messages.create(
            body=message,
            from_=cfg["from_number"],
            to=cfg["to_number"]
        )
        logging.info("WhatsApp notification sent successfully: %s", message_obj.sid)
        return True
    except Exception as e:
        logging.error("Failed to send WhatsApp notification: %s", e)
        return False

# ---------- Scraper ----------
def retry_after_seconds(value, now=None):
    """Parse Retry-After without shortening a valid overflowing delta."""
    if value is None:
        return None
    try:
        numeric = Decimal(str(value))
    except (InvalidOperation, ValueError):
        try:
            target = parsedate_to_datetime(str(value))
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            seconds = (target - (now or utc_now())).total_seconds()
        except (TypeError, ValueError, IndexError):
            return None
    else:
        if not numeric.is_finite():
            return None
        try:
            seconds = float(numeric)
        except OverflowError:
            seconds = math.inf
        if math.isinf(seconds):
            return math.inf
        if Decimal.from_float(seconds) < numeric:
            seconds = math.nextafter(seconds, math.inf)
    if not math.isfinite(seconds):
        return None
    return max(0.0, seconds)


def fetch_retry_delay(attempt, retry_after=None, jitter=None):
    """Cap exponential delay and jitter; honor Retry-After within that cap."""
    base = retry_after_seconds(retry_after)
    if base is None:
        base = min(FETCH_BACKOFF_MAX_SECONDS, 2 ** attempt)
    unit = random.random() if jitter is None else jitter()
    return min(FETCH_BACKOFF_MAX_SECONDS, base + min(1.0, max(0.0, unit)) * 0.25)


def fetch_html(url, pincode, *, session=None, deadline=None, sleep=None, jitter=None):
    """Fetch through one configured session with bounded transient retries."""
    try:
        validated = validate_product("Watchlist product", url, pincode)
    except ProductInputError as error:
        logging.warning("Product request rejected: %s", error)
        return None
    client = session or requests
    sleep = sleep or time.sleep
    deadline = deadline if deadline is not None else time.monotonic() + 40
    cookies = {"FC_PINCODE": validated.pincode}
    for attempt in range(FETCH_ATTEMPTS):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            logging.warning("Product request deadline reached; not checked")
            return None
        retry_after = None
        requested_wait = None
        try:
            response = safe_firstcry_get(
                client, validated.url, headers={"User-Agent": "Mozilla/5.0"},
                cookies=cookies, timeout=min(10, remaining), max_redirects=1,
            )
            status = getattr(response, "status_code", 200)
            if status in RETRYABLE_HTTP_STATUSES:
                retry_after = getattr(response, "headers", {}).get("Retry-After")
                requested_wait = retry_after_seconds(retry_after)
                if (requested_wait is not None and
                        (requested_wait > FETCH_BACKOFF_MAX_SECONDS or
                         requested_wait >= deadline - time.monotonic())):
                    raise RetailerBackoffRequired(
                        "Retailer Retry-After exceeds this run's bounded wait"
                    )
                logging.warning("Transient product HTTP %s on attempt %s", status, attempt + 1)
            elif 400 <= status < 500:
                logging.warning("Permanent product HTTP %s; not checked", status)
                return None
            else:
                response.raise_for_status()
                return response.text
        except RetailerBackoffRequired:
            raise
        except TRANSIENT_REQUEST_ERRORS as error:
            logging.warning("Transient product request failure on attempt %s: %s", attempt + 1, type(error).__name__)
        except Exception as error:
            logging.warning("Product request failed without retry: %s", type(error).__name__)
            return None
        if attempt + 1 == FETCH_ATTEMPTS:
            # An exhausted retryable response still sets the minimum delay
            # before any other product may be requested in this run.
            if requested_wait is not None and requested_wait > 0:
                if requested_wait >= deadline - time.monotonic():
                    raise RetailerBackoffRequired(
                        "Retailer Retry-After exceeds this run's bounded wait"
                    )
                sleep(requested_wait)
            break
        delay = fetch_retry_delay(attempt, retry_after, jitter)
        if delay >= deadline - time.monotonic():
            logging.warning("Product retry deadline reached; not checked")
            return None
        sleep(delay)
    logging.warning("Product request retries exhausted; not checked")
    return None

def check_stock(html):
    """Return the shared tri-state classification for product HTML."""
    return classify_stock_html(html)


def previous_stock_status(entry):
    """Read current state while preserving compatibility with legacy booleans."""
    if not entry:
        return None
    if "stock_status" in entry:
        return coerce_stock_status(entry["stock_status"])
    if isinstance(entry.get("in_stock"), bool):
        return StockStatus.IN_STOCK if entry["in_stock"] else StockStatus.OUT_OF_STOCK
    return None


def utc_now():
    return datetime.now(timezone.utc)


def retry_delay_seconds(attempts):
    """Return capped exponential delay after a failed delivery attempt."""
    exponent = min(6, max(0, int(attempts) - 1))
    return min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2 ** exponent))


def retry_is_due(record, now):
    if record.get("delivered"):
        return False
    retry_at = record.get("next_retry_at")
    if not retry_at:
        return True
    try:
        parsed = datetime.fromisoformat(retry_at)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return True
    return now >= parsed


def attempt_channel_delivery(sender, record, now):
    """Attempt one channel and return its updated persistent delivery record."""
    updated = dict(record or {})
    if not retry_is_due(updated, now):
        return updated, None

    try:
        attempts = max(0, int(updated.get("attempts", 0))) + 1
    except (TypeError, ValueError):
        attempts = 1

    try:
        success = bool(sender())
    except Exception:
        logging.exception("Unexpected notification sender failure")
        success = False
    timestamp = now.isoformat()
    updated.update({
        "delivered": success,
        "attempts": attempts,
        "last_attempt_at": timestamp,
    })

    if success:
        updated["delivered_at"] = timestamp
        updated["next_retry_at"] = None
        updated.pop("last_error", None)
    else:
        delay = retry_delay_seconds(attempts)
        updated["next_retry_at"] = (now + timedelta(seconds=delay)).isoformat()
        updated["last_error"] = "provider_rejected_or_unreachable"

    return updated, success


def notification_channels(
    telegram_bot,
    telegram_chat,
    smtp_cfg,
    whatsapp_cfg,
    subject,
    message,
):
    """Build configured channel callables without treating missing config as success."""
    channels = {}
    if telegram_bot and telegram_chat:
        channels["telegram"] = lambda: send_telegram(telegram_bot, telegram_chat, message)
    if smtp_cfg:
        channels["email"] = lambda: send_email(smtp_cfg, subject, message)
    if whatsapp_cfg:
        channels["whatsapp"] = lambda: send_whatsapp(whatsapp_cfg, message)
    return channels


def pause_between_checks(delay, deadline):
    """Never sleep past the remaining monitor-run budget."""
    time.sleep(min(delay, max(0.0, deadline - time.monotonic())))


def summarize_monitor_health(total, checked, in_stock, out_of_stock, unknown, deferred):
    """Report classified outcomes and fail closed when no product was checked."""
    succeeded = in_stock + out_of_stock
    unattempted = total - checked
    healthy = (total > 0 and not deferred and
               succeeded / total >= MIN_CHECK_SUCCESS_RATIO)
    logging.info(
        "Monitor health: configured=%s checked=%s in_stock=%s out_of_stock=%s "
        "unknown=%s unattempted=%s classified=%s",
        total, checked, in_stock, out_of_stock, unknown, unattempted, succeeded,
    )
    if total == 0:
        logging.error(
            "No products configured in %s; add at least one validated product "
            "before scheduled monitoring. No stock checks ran; saved state was preserved.",
            CONFIG_FILE,
        )
    elif checked == 0:
        logging.error(
            "No product checks ran before the monitor deadline; review the run "
            "budget and configuration before the next scheduled run."
        )
    elif not healthy:
        logging.error("Monitor health below %.0f%% classified-check threshold", MIN_CHECK_SUCCESS_RATIO * 100)
    return MonitorHealth(
        checked=checked, succeeded=succeeded, unknown=unknown,
        not_checked=unattempted, healthy=healthy, deferred=deferred,
        in_stock=in_stock, out_of_stock=out_of_stock,
    )

# ---------- Monitor ----------
def run_monitor(test_mode=False):
    cfg = load_yaml()
    if not test_mode and not cfg["products"]:
        return summarize_monitor_health(0, 0, 0, 0, 0, False)
    state = load_state()

    # Load environment variables
    load_dotenv(dotenv_path=APP_DIRECTORY / ".env")

    # Telegram configuration
    telegram_bot = os.getenv("TELEGRAM_BOT_TOKEN") or (cfg.get("telegram") or {}).get("bot_token")
    telegram_chat = os.getenv("TELEGRAM_CHAT_ID") or (cfg.get("telegram") or {}).get("chat_id")

    # Email configuration
    smtp_cfg = None
    if os.getenv("SMTP_HOST"):
        smtp_cfg = {
            "host": os.getenv("SMTP_HOST"),
            "port": int(os.getenv("SMTP_PORT", "587")),
            "username": os.getenv("SMTP_USERNAME"),
            "password": os.getenv("SMTP_PASSWORD"),
            "from_email": os.getenv("SMTP_FROM_EMAIL"),
            "to_emails": [email.strip() for email in os.getenv("SMTP_TO_EMAILS", "").split(",") if email.strip()],
            "use_tls": os.getenv("SMTP_USE_TLS", "true").lower() == "true"
        }
    elif cfg.get("smtp"):
        smtp_cfg = cfg["smtp"]

    # WhatsApp configuration
    whatsapp_cfg = None
    if os.getenv("TWILIO_ACCOUNT_SID"):
        whatsapp_cfg = {
            "account_sid": os.getenv("TWILIO_ACCOUNT_SID"),
            "auth_token": os.getenv("TWILIO_AUTH_TOKEN"),
            "from_number": os.getenv("TWILIO_WHATSAPP_FROM"),
            "to_number": os.getenv("TWILIO_WHATSAPP_TO")
        }
    elif cfg.get("whatsapp"):
        whatsapp_cfg = cfg["whatsapp"]

    # Test mode - send test notifications
    if test_mode:
        test_message = "Test notification from HotWheels Monitor"
        logging.info("Running in test mode - sending test notifications...")
        
        results = []
        if telegram_bot and telegram_chat:
            results.append(("Telegram", send_telegram(telegram_bot, telegram_chat, test_message)))
        else:
            results.append(("Telegram", False))
            
        if smtp_cfg:
            results.append(("Email", send_email(smtp_cfg, "[HotWheels Test] Test Notification", test_message)))
        else:
            results.append(("Email", False))
            
        if whatsapp_cfg:
            results.append(("WhatsApp", send_whatsapp(whatsapp_cfg, test_message)))
        else:
            results.append(("WhatsApp", False))
        
        logging.info("Test notification results:")
        for channel, success in results:
            status = "✅ SUCCESS" if success else "❌ FAILED (not configured)"
            logging.info(f"  {channel}: {status}")
        
        return

    active_keys = active_state_keys(cfg["products"])
    orphaned_keys = set(state) - active_keys
    if orphaned_keys:
        logging.info("Removing %s orphaned monitor state entries", len(orphaned_keys))
        for orphaned_key in orphaned_keys:
            state.pop(orphaned_key, None)
        save_state(state)

    # Normal monitoring mode. The session is reused for product checks only.
    session = requests.Session()
    deadline = time.monotonic() + RUN_DEADLINE_SECONDS
    checked = in_stock = out_of_stock = unknown = 0
    deferred = False
    for product in cfg["products"]:
        if time.monotonic() >= deadline:
            logging.error("Monitor run deadline reached before remaining products")
            break
        checked += 1
        url, title, pincode = product["url"], product["title"], product.get("pincode")
        key = product_state_key(product)
        logging.info("Checking %s (pincode %s)", title, pincode)

        try:
            html = fetch_html(url, pincode, session=session, deadline=deadline)
        except RetailerBackoffRequired:
            unknown += 1
            deferred = True
            logging.error("Retailer requested a longer pause; stopping remaining checks")
            break
        if not html:
            unknown += 1
            logging.warning("Product not checked for %s [%s]; stock remains unknown", title, pincode)
            pause_between_checks(cfg.get("delay_between_requests", 3), deadline)
            continue

        classification = check_stock(html)
        last_status = previous_stock_status(state.get(key))

        if classification.status == StockStatus.UNKNOWN:
            unknown += 1
            logging.warning(
                "Stock status unknown for %s [%s]: %s; preserving last known state",
                title,
                pincode,
                classification.reason,
            )
            pause_between_checks(cfg.get("delay_between_requests", 3), deadline)
            continue

        if classification.status == StockStatus.OUT_OF_STOCK:
            out_of_stock += 1
            state[key] = {
                "stock_status": StockStatus.OUT_OF_STOCK.value,
                "delivery": {},
            }
            save_state(state)
            pause_between_checks(cfg.get("delay_between_requests", 3), deadline)
            continue

        if classification.status == StockStatus.IN_STOCK:
            in_stock += 1
            message = f"✅ {title} is AVAILABLE!\nPincode: {pincode}\n{url}"
            subject = f"[HotWheels Alert] {title} available"
            if last_status != StockStatus.IN_STOCK:
                entry = {
                    "stock_status": StockStatus.IN_STOCK.value,
                    "delivery": {},
                }
            else:
                entry = dict(state.get(key) or {})
                entry["stock_status"] = StockStatus.IN_STOCK.value
                entry["delivery"] = dict(entry.get("delivery") or {})

            channels = notification_channels(
                telegram_bot,
                telegram_chat,
                smtp_cfg,
                whatsapp_cfg,
                subject,
                message,
            )
            if not channels:
                logging.error(
                    "No notification channels configured for %s [%s]; alert remains pending",
                    title,
                    pincode,
                )

            now = utc_now()
            for channel, sender in channels.items():
                prior_record = entry["delivery"].get(channel, {})
                updated_record, success = attempt_channel_delivery(
                    sender,
                    prior_record,
                    now,
                )
                entry["delivery"][channel] = updated_record
                state[key] = entry
                save_state(state)

                if success is True:
                    logging.info(
                        "Notification delivered for %s [%s] via %s",
                        title,
                        pincode,
                        channel,
                    )
                elif success is False:
                    logging.error(
                        "Notification delivery failed for %s [%s] via %s; retry scheduled at %s",
                        title,
                        pincode,
                        channel,
                        updated_record["next_retry_at"],
                    )

            state[key] = entry
            save_state(state)

        pause_between_checks(cfg.get("delay_between_requests", 3), deadline)

    save_state(state)
    getattr(session, "close", lambda: None)()
    return summarize_monitor_health(
        len(cfg["products"]), checked, in_stock, out_of_stock, unknown, deferred
    )

# ---------- CLI ----------
def menu():
    store = LocalWatchlistStore(CONFIG_FILE)
    while True:
        cfg = store.read().config
        print("\n==== HotWheels Stock Watcher ====")
        print("1. Add product")
        print("2. Remove product")
        print("3. List products")
        print("4. Start monitoring")
        print("5. Exit")
        choice = input("Select option: ").strip()

        if choice == "1":
            title = input("Enter product title: ").strip()
            url = input("Enter product URL: ").strip()
            pincode = input("Enter pincode: ").strip()
            try:
                product = validate_product(title, url, pincode)
            except ProductInputError as error:
                print(f"Invalid product: {error}")
                continue
            _snapshot, result = store.update(
                lambda config: add_product(
                    config, product.title, product.url, product.pincode
                )
            )
            if result.status == "duplicate":
                print("That URL and pincode are already in the watchlist.")
            else:
                print(f"✅ Added {product.title} [{product.pincode}]")
        elif choice == "2":
            for i, p in enumerate(cfg["products"], 1):
                print(f"{i}. {p['title']} [{p['pincode']}]")
            idx = input("Enter product number to remove: ").strip()
            if idx.isdigit() and 1 <= int(idx) <= len(cfg["products"]):
                selected = cfg["products"][int(idx)-1]
                _snapshot, result = store.update(
                    lambda config: remove_product_by_id(config, selected["id"])
                )
                if result.status == "removed":
                    print(f"❌ Removed {result.previous['title']}")
                else:
                    print("That product changed or was already removed; refresh and retry.")
            else:
                print("Invalid choice")
        elif choice == "3":
            if not cfg["products"]:
                print("No products in watchlist.")
            else:
                for i, p in enumerate(cfg["products"], 1):
                    print(f"{i}. {p['title']} [{p['pincode']}] → {p['url']}")
        elif choice == "4":
            print("🔄 Starting monitor... (Ctrl+C to stop)")
            while True:
                run_monitor()
                print("Sleeping before next check...")
                time.sleep(60)
        elif choice == "5":
            break
        else:
            print("Invalid option")

def main():
    parser = argparse.ArgumentParser(description="HotWheels Stock Monitor")
    parser.add_argument("--ci", action="store_true", help="Run in CI mode (no interactive menu)")
    parser.add_argument("--test", action="store_true", help="Test mode - send test notifications")
    
    args = parser.parse_args()
    
    try:
        if args.ci:
            health = run_monitor()
            if health is not None and not health.healthy:
                return 3
        elif args.test:
            run_monitor(test_mode=True)
        else:
            menu()
    except (ConfigValidationError, StateStoreError) as error:
        logging.error("%s", error)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
