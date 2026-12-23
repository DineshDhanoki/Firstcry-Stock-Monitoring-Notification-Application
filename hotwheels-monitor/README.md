# 🔔 HotWheels Stock Monitor

This project monitors **Hot Wheels products on FirstCry** and sends notifications to you via **Telegram and/or Email** when selected items are back in stock for your chosen pincode.  
It runs automatically every 15 minutes using **GitHub Actions**, so it works even when your computer is off.  

---

## 🚀 Features
- **🤖 Interactive Telegram Bot** - Browse and add products directly in Telegram
- **🔍 Complete HotWheels Catalog** - View all HotWheels products from FirstCry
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

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure Telegram bot:**
   ```bash
   cp env.example .env
   # Edit .env with your Telegram bot token and chat ID
   ```

   `.env` is intentionally ignored by Git. Keep credentials out of
   `config.yaml`, issues, logs, and source files. From the repository root, run
   `python scripts/check_secrets.py --staged` before committing. See
   [`SECURITY.md`](../SECURITY.md) for credential-rotation instructions.

3. **Test your setup:**
   ```bash
   python test_telegram.py    # Test basic notifications
   python test_bot.py         # Test bot functionality
   ```

4. **Start the Telegram bot:**
   ```bash
   python telegram_bot.py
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
- GitHub Actions (`.github/workflows/monitor.yml`) runs every 15 minutes.
- You’ll get notifications on Telegram/Email when products are in stock.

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
`python ../scripts/check_config.py [--migrate]`, and explicitly recover a
validated copy with `python ../scripts/check_config.py --restore-backup`.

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
   python test_telegram.py    # Test Telegram
   python test_whatsapp.py    # Test WhatsApp
   ```

2. **Test all channels:**
   ```bash
   python monitor.py --test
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

---

## ✅ Safe configuration setup

The committed `config.yaml` is empty. Copy the non-production template, add a
real FirstCry product-detail URL, then validate every row before starting:

```bash
cp config.example.yaml config.yaml
python ../scripts/check_config.py config.yaml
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
