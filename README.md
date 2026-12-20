# 🔔 HotWheels Stock Monitor

This project monitors **Hot Wheels products on FirstCry** and sends notifications to you via **Telegram and/or Email** when selected items are back in stock for your chosen pincode.  
It runs automatically every 15 minutes using **GitHub Actions**, so it works even when your computer is off.  

---

## 🚀 Features
- Add products (by URL + pincode) to monitor
- Notifications via **Telegram** and/or **Email**
- GitHub Actions automation → no local machine needed
- Update product list directly from **GitHub Issues**
- Always checks stock at **MRP price** (FirstCry always sells MRP)

---

## 📂 Project Structure
```
.
├── .github/workflows/
│   ├── monitor.yml            # Runs monitor every 15 minutes
│   └── secret-scan.yml        # Tests and scans committed files
├── hotwheels-monitor/
│   ├── monitor.py             # Main script
│   ├── requirements.txt       # Python dependencies
│   └── config.yaml            # Canonical watchlist
└── scripts/
    └── issue_handler.py       # Canonical Issue command handler
```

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
- `TELEGRAM_OWNER_ID` = your positive numeric Telegram user ID; required for the interactive bot

#### Email (optional)
- `SMTP_HOST`
- `SMTP_PORT`
- `SMTP_USERNAME`
- `SMTP_PASSWORD`
- `SMTP_FROM_EMAIL`
- `SMTP_TO_EMAILS` (comma separated list)

### 3. First Time Setup (Local)
Run this locally once to add products:
```bash
pip install -r requirements.txt
python monitor.py
```
This will create `config.yaml` with your product list and pincode.  
Commit + push it to GitHub.

### 4. Automated Runs
- GitHub Actions (`.github/workflows/monitor.yml`) runs every 15 minutes.
- You’ll get notifications on Telegram/Email when products are in stock.

#### Durable alert state

Hosted runners do not keep local files between jobs. The monitor workflow
therefore stores a versioned state document at `state/v1.json` on a dedicated
`monitor-state` branch. The branch is created automatically after the first
state change; it must not be deleted or edited by hand.

Scheduled and manual runs share the `hotwheels-monitor-state` concurrency
group, so a second run waits for the first. Every state update also includes
the previously loaded Git blob revision. GitHub rejects a stale write instead
of allowing it to overwrite newer alert history, and the workflow fails
visibly if durable state cannot be saved. The state branch's commit history is
the recovery trail for an accidental or invalid update.

Local runs continue to use the ignored `state.json` file. Delivery is
at-least-once: a provider accepting a message immediately before the runner is
forcibly terminated can still cause a retry, because external notification
providers and GitHub state are not one transaction.

---

## 📝 GitHub Issue command contract

The canonical parser is `scripts/issue_handler.py` and it always updates
`hotwheels-monitor/config.yaml`, regardless of its working directory. Use one
of these exact formats:

**Add product** — issue title: `Add product`

```text
Title: Hot Wheels product name
URL: https://www.firstcry.com/...
Pincode: 400001
```

**Remove product** — issue title: `Remove product`

```text
URL: https://www.firstcry.com/...
Pincode: 400001
```

**List products** — issue title: `List products` with an empty body.

Malformed commands receive a correction comment and remain open without
changing configuration. The Issue-triggered workflow is intentionally not
enabled until the authorization and URL-validation requirements in #10 are
implemented; wiring this handler to untrusted public issues would be unsafe.

---

## 🔒 Notes
- Keep repo **private** (your product list + emails are stored here).
- The Telegram interface is deliberately single-owner. It fails closed without
  `TELEGRAM_OWNER_ID` and accepts commands, callbacks, and messages only from
  that user in their private chat with the bot. Group chats are rejected so
  watchlist data is not exposed to other members.
- Keep credentials in `.env` locally or GitHub Actions secrets. Never put
  credentials in `config.yaml`, issues, logs, or source files.
- Real `.env` files are ignored by Git. Before committing, run
  `python scripts/check_secrets.py --staged` as an additional safety check.
- If a credential is ever committed, deleting the file is not enough: rotate
  the credential immediately and follow [SECURITY.md](SECURITY.md).
- FirstCry may rate-limit scraping if abused. Default is every 15 minutes.

---

## ✅ Example `config.yaml`
```yaml
products:
  - url: "https://www.firstcry.com/hotwheels/hot-wheels-car-123/123456"
    pincode: "400001"
  - url: "https://www.firstcry.com/hotwheels/hot-wheels-track-789/987654"
    pincode: "400002"
```

---

### 🔮 Future Ideas
- Support more e-commerce sites (Amazon, Flipkart, etc.)
- Push notifications to WhatsApp
- Web dashboard to view stock history

---

💡 Now just add products, and relax — you’ll be pinged the moment HotWheels come back in stock!
