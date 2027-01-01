# 🔔 HotWheels Stock Monitor

This project monitors **Hot Wheels products on FirstCry** and sends notifications to you via **Telegram and/or Email** when selected items are back in stock for your chosen pincode.  
It can run through **GitHub Actions** while your computer is off. Enable a
schedule after validating a real watchlist and a manual run, as explained in
the [root setup guide](../README.md#automatic-github-actions-setup).

---

## 🚀 Features
- **🤖 Interactive Telegram Bot** - Browse and add products directly in Telegram
- **🔍 Partial HotWheels Catalog Sample** - Browse products found in one initial category sample
- **📱 Telegram Menu Interface** - No more terminal commands needed
- **🔔 Smart Notifications** - Get notified when products are back in stock
- **📍 Pincode Support** - Check availability for your location
- **📋 Watchlist Management** - Add products, correct pincodes, and remove
  specific items through Telegram with explicit deletion confirmation
- **🧪 Test Mode** - Test notifications before going live
- **🔒 Secure Setup** - Environment variables for credentials

---

## 📂 Project Structure
```
hotwheels-monitor/
│
├── monitor.py                # Main monitoring script
├── telegram_bot.py           # Interactive Telegram bot interface
├── firstcry_scraper.py       # FirstCry product scraper
├── requirements.txt           # Python dependencies
├── config.yaml                # Safe empty active watchlist
├── config.example.yaml        # Copy-only commented template
├── state.json                 # Cache (do not edit manually)
├── .env                       # Environment variables (create from env.example)
├── env.example                # Sample environment configuration
├── test_telegram.py           # Test Telegram notifications
├── test_whatsapp.py           # Test WhatsApp notifications
├── test_bot.py                # Test bot functionality
├── stop_bot.py                # Stop running bot
└── TESTING_GUIDE.md           # Comprehensive testing instructions
```

Repository-level workflows live in `../.github/workflows/`, and the single
Issue command handler lives at `../scripts/issue_handler.py`.

---

## ⚙️ Setup Instructions

### 1. Fork or Create Private Repo
- Create a **private GitHub repository**.
- Upload the project files (`monitor.py`, `.github/`, etc.).

### 2. Add GitHub Secrets
Go to **Repo → Settings → Secrets and variables → Actions** and add:

#### Telegram (optional but recommended)
- `TELEGRAM_BOT_TOKEN` = your bot token  
- `TELEGRAM_CHAT_ID` = your chat ID  
- `TELEGRAM_OWNER_ID` = your positive numeric Telegram user ID (required to run the interactive bot)
- `TELEGRAM_MAX_REQUESTS_PER_MINUTE` = optional owner rate limit (default `30`)
- `TELEGRAM_MAX_WATCHLIST_ITEMS` = optional watchlist quota (default `50`)
- `TELEGRAM_MAX_CONCURRENT_SCRAPES` = optional global scrape worker limit (default `2`, maximum `8`)
- `TELEGRAM_MAX_CONCURRENT_UPDATES` = optional Telegram dispatcher limit (default `8`, maximum `32`)
- `TELEGRAM_CATALOG_TIMEOUT_SECONDS` = optional catalog deadline (default `45`)
- `TELEGRAM_DETAILS_TIMEOUT_SECONDS` = optional product-detail deadline (default `20`)

#### Email (optional)
- `SMTP_HOST`
- `SMTP_PORT`
- `SMTP_USERNAME`
- `SMTP_PASSWORD`
- `SMTP_FROM_EMAIL`
- `SMTP_TO_EMAILS` (comma separated list)
- `SMTP_USE_TLS` = true

#### WhatsApp (optional)
- `TWILIO_ACCOUNT_SID` = your Twilio account SID
- `TWILIO_AUTH_TOKEN` = your Twilio auth token
- `TWILIO_WHATSAPP_FROM` = whatsapp:+14155238886 (sandbox number)
- `TWILIO_WHATSAPP_TO` = whatsapp:+your_phone_number

### 3. First Time Setup (Local)

Run all commands below from the repository root. The application keeps its
private `.env`, configuration, and local state in `hotwheels-monitor/` regardless
of the shell's current directory. Create and activate a Python 3.11–3.13
virtual environment using the [root quickstart](../README.md#-five-minute-local-setup)
before installing dependencies.

1. **Install dependencies:**
   ```bash
   python -m pip install --require-hashes -r requirements.lock
   ```

2. **Configure Telegram bot:**
   ```bash
   cp hotwheels-monitor/env.example hotwheels-monitor/.env
   # Edit hotwheels-monitor/.env with your Telegram bot token and chat ID
   ```

   `.env` is intentionally ignored by Git. Keep credentials out of
   `config.yaml`, issues, logs, and source files. From the repository root, run
   `python scripts/check_secrets.py --staged` before committing. See
   [`SECURITY.md`](../SECURITY.md) for credential-rotation instructions.

3. **Test your setup:**
   ```bash
   python hotwheels-monitor/test_telegram.py    # Test basic notifications
   python hotwheels-monitor/test_bot.py         # Test bot functionality
   ```

4. **Start the Telegram bot:**
   ```bash
   python hotwheels-monitor/telegram_bot.py
   ```

5. **Use the bot in Telegram:**
   - Open a private chat with the bot you created through BotFather
   - Send `/start` to see the menu
   - Browse HotWheels products and add to watchlist
   - Open **My Watchlist → Manage** to change an item's pincode or remove it
   - Confirm destructive removals; stale and repeated confirmation buttons are safe
   - Test notifications through the bot
   - Use Settings to view safe limits without exposing credentials
   - Return from product details to the same pincode and catalog page

   Buttons from an older bot version or expired catalog are handled as stale:
   the bot shows an explanation and a fresh main menu instead of silently doing
   nothing.

   Catalog search samples only the initial retailer category URL. It does not
   request speculative `&page=N` URLs. Transient transport failures or selected
   429/5xx responses can retry that same URL once; permanent 4xx, parser and
   programming errors do not retry. `Retry-After` sets a minimum delay; longer
   delays defer calls rather than being shortened to the local wait cap.
   A valid delay too large to represent blocks that scraper instance without
   sleeping; separate processes have no shared backoff state. Image URLs are
   kept only when they resolve to HTTPS on FirstCry's domain.
   Products in the sample are deduplicated by numeric ID in their validated
   detail URLs. Every sampled list, including apparent zero products or a
   product cap, is partial. Unrecognized or challenge HTML remains unknown.
   Zero-product partial samples stay labeled uncertain in cache and UI.
   Selectors and empty-page wording have only synthetic test coverage, not live
   DOM validation, so the list cannot guarantee all products were found.
   Independent manual browser observation found that the category URL and the
   same URL with `&page=2` rendered the same first six products and a 210-item
   count without a pincode. The page-two response also contained the same
   first product ID. This suggests the parameter may be ignored; rendered UI
   and one response ID do not establish the raw pagination mechanism. Catalog
   pagination remains unverified. The Retry-After deadline coordinates threads
   sharing one scraper instance; already-admitted requests and other processes
   are outside that coordination.
   FirstCry's published terms restrict automated agents; this containment does
   not establish permission or an authorized complete catalog source.

   Catalog **metadata** is cached in memory per pincode for 120 seconds, with
   at most eight pincode entries and 100 products per entry (least recently
   used eviction). The bot shows
   the last update time in UTC, whether an entry is stale, and its partial
   coverage. Manual refresh, including Retry, is limited to one attempt per
   pincode every 30 seconds and still requires the authorized owner. Expired
   entries are refreshed on browse; a failed refresh may show the last good
   metadata only with a stale label. The cooldown survives invalidation and
   LRU eviction. Watchlist/config changes invalidate affected entries. Stock
   is checked separately on product details and by the
   monitor; cached catalog metadata is never a live stock assertion.
   A six-attempt-per-minute aggregate limit also applies across pincodes.
   Product and Add buttons carry a generation bound to the current process and
   cache entry; old index-only or reordered-list buttons are rejected. The bot
   checks the on-disk config revision when browsing and invalidates the cache
   after an external edit. A missing config path clears metadata and blocks
   browsing and path-backed commits until a valid revision is observed. A
   timed-out or cancelled refresh keeps its pincode lease until the underlying
   worker actually finishes. The revision check is atomic with writers using
   `LocalWatchlistStore` locks; direct YAML writes by another process can race
   between revision read and cache commit until the next browse detects them.

   Slow synchronous FirstCry calls run in a bounded worker pool rather than on
   the Telegram event loop, while the dispatcher handles a bounded number of
   updates concurrently. The bot remains responsive, refuses excess
   concurrent work with a busy message, and provides retry actions after a
   deadline. Configuration and monitor-state file work is also moved to a
   serialized background lane. During shutdown, new work is rejected and
   queued/active workers are cancelled where possible or drained safely.

   The current storage model is intentionally **single-owner**. The bot refuses
   to start without `TELEGRAM_OWNER_ID`, rejects every command/callback/message
   from other user IDs, and also rejects group chats so watchlist contents
   cannot be exposed to group members. Do not publish the bot username as a
   substitute for access control.

### 4. Automated Runs
- The GitHub Actions workflow (`../.github/workflows/monitor.yml`) supports manual runs. Follow the root setup guide to enable a 15-minute schedule after setup.
- Configured channels can notify you when a product is verified in stock; delivery is not guaranteed.

#### State persistence and recovery

GitHub-hosted runners use `MONITOR_STATE_BACKEND=github`. State is stored as a
versioned `state/v1.json` document on the automatically created
`monitor-state` branch, rather than in Actions cache or a runner-local file.
All scheduled/manual monitor jobs use one non-cancelling concurrency group,
and writes use the last loaded Git blob SHA as an optimistic revision. A stale
writer fails instead of replacing newer state.

Do not delete or manually edit the state branch. Its commit history is the
recovery trail. A malformed or unsupported remote state version stops
monitoring instead of silently resetting alert history.

Local execution stores a versioned envelope in ignored `state.json`. Every
replacement is written to a same-directory temporary file, flushed with
`fsync`, and atomically renamed. After the first replacement,
`state.json.bak` contains the previous validated generation. If the primary is
truncated or corrupt, the monitor uses that backup and logs the recovery; if
both copies are invalid, it exits non-zero and sends no notifications. Legacy
unversioned local state is accepted once and rewritten as schema v1 on save.

Configuration uses the same atomic write mechanism, but never falls back
silently: invalid `config.yaml` stops startup. Validate or migrate it with
`python scripts/check_config.py [--migrate]`, and explicitly recover a
validated copy with `python scripts/check_config.py --restore-backup`.

Telegram and the local CLI now mutate that configuration through a shared
watchlist transaction store. The complete read-modify-validate-write sequence
is protected by an in-process and process-level lock, and the final replacement
remains atomic. New products use full UUID-based IDs checked against the locked
snapshot, so deleting and re-adding a target cannot reuse its old monitor-state
key. Existing valid IDs are deliberately preserved to keep their history.

Authorized Issue commands use GitHub's current blob SHA for optimistic
concurrency. A 409 conflict is reported as a retryable conflict and never
as a successful update. Manual editor writes do not acquire the local
application lock; stop local writers before editing `config.yaml` directly.

This design provides at-least-once notification delivery. It cannot make an
external provider acknowledgement and a GitHub state commit one atomic
transaction, so a hard termination in that narrow interval may cause a retry.

---

## 📝 GitHub Issue commands

The only handler lives at repository-root `scripts/issue_handler.py`; there is
no second application-local copy. Its strict command formats are documented in
the [root README](../README.md#-github-issue-command-contract). Invalid input
receives an actionable comment and cannot modify the watchlist.

The Issue-triggered workflow authorizes only the repository owner and logins
explicitly listed in `ISSUE_COMMAND_ALLOWED_ACTORS`; all product data passes
the same canonical FirstCry validation before the watchlist can change.
is implemented.

---

## 🧪 Testing

### Local Testing
1. **Test individual channels:**
   ```bash
   python hotwheels-monitor/test_telegram.py    # Test Telegram
   python hotwheels-monitor/test_whatsapp.py    # Test WhatsApp
   ```

2. **Test all channels:**
   ```bash
   python hotwheels-monitor/monitor.py --test
   ```

3. **Full testing guide:** See [TESTING_GUIDE.md](TESTING_GUIDE.md) for detailed instructions.

### GitHub Actions Testing
- Go to Actions tab → "HotWheels Monitor" → "Run workflow"
- Check logs to verify notifications are sent

---

## 🔒 Notes
- Keep repo **private** (your product list + emails are stored here).
- Only commit non-secret `config.yaml` changes. Store credentials in `.env`
  locally or in GitHub Actions secrets.
- A real `.env` file must never be committed. If one is exposed, rotate every
  included credential immediately; removing the commit alone is insufficient.
- FirstCry may rate-limit scraping if abused. Default is every 15 minutes.
- Scheduled product checks reuse one HTTP session per run. Transient 429,
  500/502/503/504 and connection timeouts receive at most three attempts with
  capped exponential jitter; `Retry-After` is honored up to 10 seconds,
  including on an exhausted final attempt before another product is checked.
  An overflowing valid delay defers the rest of that run without sleeping or
  retrying; backoff does not persist across runs.
  Permanent 4xx responses do not retry. The monitor reports configured,
  checked, in-stock, out-of-stock, unknown, unattempted and total classified
  counts. CI exits nonzero when fewer than half of configured products receive
  a known stock classification or when no products are configured.
  If a valid `Retry-After` exceeds the allowed 10-second wait or remaining run
  budget, the run stops further retailer requests and exits unhealthy. An
  empty watchlist makes no requests, preserves saved state, and reports that
  `config.yaml` needs at least one validated product before scheduled use.
  The 480-second in-process request/wait budget is cooperative, not a hard
  local wall-clock cap: blocking requests, state I/O and notification delivery
  may exceed it. The workflow has a separate 10-minute job timeout.

---

## ✅ Safe configuration setup

The committed `config.yaml` is empty. Copy the non-production template, add a
real FirstCry product-detail URL, then validate every row before starting:

```bash
cp hotwheels-monitor/config.example.yaml hotwheels-monitor/config.yaml
python scripts/check_config.py hotwheels-monitor/config.yaml
```

The template product is commented out intentionally. A valid active entry has
all four fields:

```yaml
schema_version: 1
products:
  - id: "my-real-product"
    title: "My real Hot Wheels product"
    url: "https://www.firstcry.com/hot-wheels/real-product-name/123456/product-detail"
    pincode: "400001"
delay_between_requests: 3
```

---

### 🔮 Future Ideas
- Support more e-commerce sites (Amazon, Flipkart, etc.)
- Push notifications to WhatsApp
- Web dashboard to view stock history

---

💡 Now just add products, and relax — you’ll be pinged the moment HotWheels come back in stock!
