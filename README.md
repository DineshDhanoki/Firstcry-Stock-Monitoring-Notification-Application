<p align="center">
  <img src="docs/assets/collector-stock-alerts-banner.png" alt="An original die-cast collector car connected to an open-source stock monitor and a mobile availability alert" width="100%">
  <br>
  <sub>Illustration only—the car, monitoring interface, and notification are generic.</sub>
</p>

<h1 align="center">🚗 Hot Wheels FirstCry Stock Monitor</h1>

<p align="center"><strong>A community-built restock assistant for collectors—not scalpers</strong></p>

<p align="center">
  <a href="https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/actions/workflows/secret-scan.yml"><img src="https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/actions/workflows/secret-scan.yml/badge.svg" alt="Tests"></a>
  <a href="https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/stargazers"><img src="https://img.shields.io/github/stars/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application?style=social" alt="GitHub stars"></a>
  <a href="https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/issues"><img src="https://img.shields.io/github/issues/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application" alt="Open issues"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.11%E2%80%933.13-3776AB?logo=python&amp;logoColor=white" alt="Python 3.11 through 3.13"></a>
</p>

<p align="center">
  <a href="#-five-minute-local-setup"><strong>🚀 Get started</strong></a>
  ·
  <a href="https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/issues"><strong>🤝 Contribute</strong></a>
  ·
  <a href="https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application"><strong>⭐ Star the project</strong></a>
</p>

Popular Hot Wheels can disappear from FirstCry before a collector even knows
they were available. Repeatedly refreshing a product page is frustrating, and
most people cannot watch a store all day.

This open-source project does that repetitive checking for you. It monitors
the products and pincodes you choose and can send a Telegram, email, or
WhatsApp alert when it finds a clear in-stock signal. You still review the
product and complete checkout yourself on FirstCry.

| 1 · Choose | 2 · Monitor | 3 · Get alerted | 4 · Collect |
| --- | --- | --- | --- |
| Add a product URL and pincode | Run locally or every 15 minutes on GitHub | Receive Telegram, email, or WhatsApp notification | Open FirstCry and complete checkout yourself |

The hero is an illustration, not proof of a live purchase. Real sanitized
screenshots and a short demo GIF are the next visual milestone; their exact
capture rules are documented in [`docs/VISUAL_ASSET_PROMPTS.md`](docs/VISUAL_ASSET_PROMPTS.md).

> [!IMPORTANT]
> This project does **not** add products to a cart, bypass queues or CAPTCHAs,
> make payments, or guarantee a purchase. It is an independent community
> project and is not affiliated with FirstCry, Mattel, or Hot Wheels.

If this mission matters to you, please [star the repository](https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application),
share honest feedback, or contribute a fix. One star may look small, but it
helps more collectors and open-source contributors discover the project.

---

## 🌟 A superstar open-source project in the making

The ambition is simple: build the most transparent, useful, and
community-friendly Hot Wheels availability assistant we can—one careful
improvement at a time.

This project has already started conversations beyond GitHub. The maintainer
has received messages through X and LinkedIn from collectors who reported that
the alerts helped them notice availability and complete orders for Hot Wheels
they wanted. Thank you to everyone who tested the project, shared a result,
reported a failure, or suggested an improvement.

Those stories are user-reported experiences, not a promise that every check or
purchase will succeed. Stock can change in seconds, store pages can change,
and FirstCry controls checkout. We would rather earn trust by being honest
than attract attention with impossible guarantees.

The next chapter needs more people:

- collectors who can explain real frustrations;
- beginners looking for a welcoming first open-source contribution;
- Python developers who enjoy automation and reliability;
- testers who can reproduce edge cases;
- security-minded contributors who can challenge unsafe assumptions;
- documentation writers and designers who can make the project easier; and
- community members who can star, share, and give constructive feedback.

You do not need to be an expert. A clear bug report, a documentation
correction, or a reproducible test is a real contribution.

---

## 🧭 Quick navigation

- [What the project does](#-what-the-project-does)
- [How it works](#-how-it-works-in-simple-words)
- [Choose how to run it](#-choose-how-to-run-it)
- [Five-minute local setup](#-five-minute-local-setup)
- [Automatic GitHub Actions setup](#automatic-github-actions-setup)
- [Telegram bot setup](#-optional-private-telegram-bot)
- [Configuration examples](#configuration-reference)
- [Testing](#-testing-the-project)
- [Known limitations](#-honest-limitations)
- [Contributing](#-help-build-the-project)
- [Frequently asked questions](#-frequently-asked-questions)

---

## ✅ What the project does

In plain language, you give the monitor three important details:

1. the FirstCry product page;
2. the delivery pincode you care about; and
3. where you want to receive an alert.

The monitor then checks the page on a schedule. It classifies the result as:

- **in stock** when the page contains a clear purchase signal;
- **out of stock** when the page contains an explicit unavailable signal; or
- **unknown** when the request failed, FirstCry returned a challenge page, or
  the page did not contain enough trustworthy evidence.

The `unknown` state is important. A network error must never be treated as
proof that a product is unavailable—or available.

### Current capabilities

- Monitor multiple product URL and pincode combinations.
- Run locally on Windows, macOS, or Linux with Python.
- Run every 15 minutes using GitHub Actions.
- Send notifications through Telegram, email, and/or WhatsApp.
- Record delivery separately for every configured channel.
- Retry failed notification channels with bounded exponential backoff.
- Avoid repeatedly notifying a channel that already succeeded.
- Preserve state across independent GitHub-hosted runners.
- Reject stale state writes instead of overwriting newer alert history.
- Provide a private, single-owner Telegram browsing interface.
- Run automated regression and committed-secret checks on pull requests.

### What it deliberately does not do

- It does not purchase products automatically.
- It does not store payment or FirstCry account credentials.
- It does not bypass retailer protections, queues, or access controls.
- It does not guarantee that an item will remain available until checkout.
- It does not encourage bulk buying or resale automation.

The goal is to help genuine collectors receive timely information—not to give
scalpers another purchasing bot.

---

## 🧠 How it works in simple words

```text
Your watchlist
      │
      ▼
The monitor opens each FirstCry product page for your pincode
      │
      ▼
The page is classified as IN STOCK, OUT OF STOCK, or UNKNOWN
      │
      ├── OUT OF STOCK or UNKNOWN ──► no availability alert
      │
      └── IN STOCK
              │
              ▼
      Telegram / Email / WhatsApp
              │
              ▼
      You open FirstCry and complete checkout yourself
```

The monitor saves what it observed and which notification channels confirmed
delivery. If Telegram succeeds but email fails, Telegram is not spammed again;
only email remains eligible for retry.

When GitHub Actions runs the monitor, durable state is stored in a versioned
document on a dedicated `monitor-state` branch. Scheduled and manually started
runs share a concurrency group so they do not normally overlap. State writes
also use Git's previous blob revision, which prevents an older runner from
silently replacing newer information.

---

## 🖥 Choose how to run it

### Option A: Run locally

Choose this if you want to experiment, develop, or keep the program running on
your own computer.

**Advantages:** easiest to debug and no GitHub Actions configuration.

**Trade-off:** monitoring stops when your computer or process stops.

### Option B: Run with GitHub Actions

Choose this if you want scheduled checks without leaving your computer on.

**Advantages:** GitHub starts the workflow every 15 minutes and preserves
monitor state on a dedicated branch.

**Trade-off:** you must configure repository secrets correctly, and hosted
automation depends on GitHub and FirstCry being reachable.

### Option C: Run the private Telegram interface

Choose this if you want a menu for browsing products and viewing the shared
watchlist.

**Important:** the current bot is intentionally single-owner. It requires your
numeric Telegram user ID and rejects other users and group chats.

---

## 🚀 Five-minute local setup

Use the repository root as the working directory for local, bot, test, and
GitHub Actions commands. The application resolves its private `.env`, config,
and state files from `hotwheels-monitor/` even if launched elsewhere.

### Requirements

- Python 3.11, 3.12, or 3.13
- Git
- A Telegram bot, email account, or Twilio WhatsApp configuration if you want
  notifications

### 1. Download the project

```bash
git clone https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application.git
cd Firstcry-Stock-Monitoring-Notification-Application
```

### 2. Create an isolated Python environment

The commands below select Python 3.11. If you installed 3.12 or 3.13 instead,
use that version number in the environment-creation command.

On macOS or Linux:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
```

### 3. Install the declared packages

```bash
python -m pip install --require-hashes -r requirements.lock
```

This installs the exact, hash-verified versions recorded in the repository's
runtime lock. Python 3.14 is not yet supported; CI tests every supported minor
version so the documented range is an enforced promise rather than a guess.

CI also runs this setup in an isolated local clone on Linux and Windows using
Python 3.11. The quickstart smoke check installs from this command, validates
the example configuration, and confirms that `python hotwheels-monitor/monitor.py --ci` reports
an explicit health failure for the intentionally empty watchlist. It does not send a test
notification or make a live retailer request.

### 4. Create your private environment file

On macOS or Linux:

```bash
cp hotwheels-monitor/env.example hotwheels-monitor/.env
```

On Windows PowerShell:

```powershell
Copy-Item hotwheels-monitor\env.example hotwheels-monitor\.env
```

Open `hotwheels-monitor/.env` and replace only the placeholders for the channels you want to
use. Never commit this file. The repository ignores real `.env` files.

### 5. Add real products to `config.yaml`

The committed `config.yaml` is intentionally empty, so a fresh clone never
monitors fake products. Copy the non-production template and replace its
commented placeholders with real values:

```bash
cp hotwheels-monitor/config.example.yaml hotwheels-monitor/config.yaml
python scripts/check_config.py hotwheels-monitor/config.yaml
```

On Windows PowerShell:

```powershell
Copy-Item hotwheels-monitor\config.example.yaml hotwheels-monitor\config.yaml
python scripts/check_config.py hotwheels-monitor/config.yaml
```

The checker reports every invalid row together and performs no network
requests. See the [configuration reference](#configuration-reference) for the
accepted fields.

### 6. Test notifications

```bash
python hotwheels-monitor/monitor.py --test
```

### 7. Run one monitoring pass

```bash
python hotwheels-monitor/monitor.py --ci
```

For the interactive terminal menu:

```bash
python hotwheels-monitor/monitor.py
```

---

<a id="automatic-github-actions-setup"></a>

## ⚙️ Automatic GitHub Actions setup

The workflow is located at `.github/workflows/monitor.yml`. It starts with
manual execution only because this repository's watchlist is empty. This avoids
repeated failed scheduled runs before setup is complete.

### 1. Fork this repository

Use GitHub's **Fork** button. A private repository is preferable if your
watchlist or pincodes should not be public.

### 2. Add your watchlist

Edit the intentionally empty `hotwheels-monitor/config.yaml` in your fork and
commit only real, validated FirstCry product URLs and pincodes. Run
`python scripts/check_config.py` from the repository root before committing.
An empty watchlist is unhealthy and causes a manual monitor run to fail. Add and
validate real products before enabling unattended runs.

### 3. Add repository secrets

Open:

**Settings → Secrets and variables → Actions → New repository secret**

Add only the channels you plan to use.

#### Telegram notifications

| Secret | Purpose |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Token provided by BotFather |
| `TELEGRAM_CHAT_ID` | Private destination for stock alerts |

#### Email notifications

| Secret | Purpose |
| --- | --- |
| `SMTP_HOST` | SMTP server hostname |
| `SMTP_PORT` | Usually `587` for TLS |
| `SMTP_USERNAME` | SMTP login name |
| `SMTP_PASSWORD` | SMTP or application password |
| `SMTP_FROM_EMAIL` | Sender address |
| `SMTP_TO_EMAILS` | Comma-separated recipient addresses |
| `SMTP_USE_TLS` | Usually `true` |

#### WhatsApp through Twilio

| Secret | Purpose |
| --- | --- |
| `TWILIO_ACCOUNT_SID` | Twilio account identifier |
| `TWILIO_AUTH_TOKEN` | Twilio authentication token |
| `TWILIO_WHATSAPP_FROM` | Twilio WhatsApp sender |
| `TWILIO_WHATSAPP_TO` | Your WhatsApp destination |

### 4. Run it manually before trusting the schedule

Open **Actions → HotWheels Monitor → Run workflow**. Read the complete log and
confirm that the monitor checked the intended products without exposing a
secret.

After a successful manual run, enable the 15-minute schedule by adding these
lines under `on:` in `.github/workflows/monitor.yml`, above `workflow_dispatch:`:

```yaml
  schedule:
    - cron: "*/15 * * * *"
```

Commit the workflow change to your default branch. GitHub then runs the monitor
on the schedule. Keep the schedule disabled if the watchlist is empty.

### 5. Understand durable state

After the first state change, the workflow creates a `monitor-state` branch and
stores a versioned `state/v1.json` document there. Do not manually edit or
delete that branch. Its commit history is the recovery trail for monitoring
state.

If state cannot be loaded or safely saved, the workflow fails visibly rather
than silently starting with an empty history and generating repeated alerts.

---

## 🤖 Optional private Telegram bot

The Telegram interface is separate from scheduled stock alerts. It provides a
menu for browsing, inspecting and managing the watchlist, and testing
notifications. Open **My Watchlist**, choose **Manage** beside an item, and you
can correct its pincode without deleting and re-adding it or remove it after an
explicit confirmation.

Management actions are tied to stable product identities rather than list
positions. Old or double-clicked removal buttons cannot remove a different
item, repeated confirmations are safe, and changing a pincode starts a fresh
notification-state generation so history from the old location cannot suppress
a valid alert. Obsolete state entries are also reconciled on the next monitor
run.

Add these values to your local `.env`:

```env
TELEGRAM_BOT_TOKEN=replace_with_your_bot_token
TELEGRAM_CHAT_ID=replace_with_your_private_chat_id
TELEGRAM_OWNER_ID=replace_with_your_positive_numeric_user_id
TELEGRAM_MAX_REQUESTS_PER_MINUTE=30
TELEGRAM_MAX_WATCHLIST_ITEMS=50
TELEGRAM_MAX_CONCURRENT_SCRAPES=2
TELEGRAM_MAX_CONCURRENT_UPDATES=8
TELEGRAM_CATALOG_TIMEOUT_SECONDS=45
TELEGRAM_DETAILS_TIMEOUT_SECONDS=20
```

Then start the bot from the repository root:

```bash
python hotwheels-monitor/telegram_bot.py
```

Open a private chat with the bot you created through BotFather and send
`/start`.

Catalog buttons carry their pincode and page context, so opening a product and
choosing **Back to List** returns to the exact page you came from. **Settings**
shows only safe operational limits—never tokens or credentials. If an old
message contains an expired button, the bot explains that it is stale and
offers a fresh recovery menu.

The bot samples only the initial FirstCry category URL per pincode. It never
requests speculative `&page=N` URLs. A transient transport failure or selected
429/5xx response can retry that same URL once; permanent 4xx, parser, and
programming failures do not retry. A server `Retry-After` is honored before a
retry, and a delay above the local wait cap defers further calls on that scraper
instance. A valid delay too large to represent blocks that instance without a
sleep; a new process has no shared backoff state. Products in the sample are
deduplicated by validated numeric ID. Image URLs are kept only when they
resolve to HTTPS on FirstCry's domain.
Every sampled list, including an apparent zero-product result or product cap,
is labeled partial; challenge and unrecognized HTML remain unknown. The
selectors and “No products found” wording have only synthetic coverage, so
browsing cannot establish complete catalog coverage. A zero-product partial
sample is cached as uncertain metadata, never as confirmed empty stock.
Independent manual browser observation found that the base category URL and
`&page=2` rendered the same first six products and 210-item count without a
pincode; the page-two response also contained the same first product ID. The
current page parameter may be ignored. The legitimate raw pagination mechanism
is still unverified, and issue #20 remains open for review. The scraper's
Retry-After deadline coordinates threads sharing one scraper instance; requests
already admitted before a response and separate processes are outside it.
FirstCry's published terms restrict automated agents; this local containment
does not establish permission or an authorized complete catalog source.

The bot keeps catalog metadata for 120 seconds in an in-memory cache of at
most eight pincodes and 100 products per pincode. It displays the last update time, stale state, and partial
coverage. Owner-only manual refreshes, including Retry, have a 30-second
per-pincode cooldown. A failed refresh can retain the last good list only with
a stale label. The cooldown survives invalidation and LRU eviction.
Watchlist/config changes invalidate affected entries. Live stock checks remain
separate from this metadata cache.
An aggregate six-attempt-per-minute refresh limit applies across pincodes.
Catalog product buttons are tied to a process-specific cache generation; old
index-only buttons and buttons from reordered lists are rejected. External
local config revision changes invalidate cached entries on browse. A timed-out
or cancelled scrape holds its pincode lease until its worker finishes.
A missing local config path clears catalog metadata and blocks browsing and
path-backed cache commits until a valid config revision is observed.
The revision check is atomic with writers using `LocalWatchlistStore` locks.
A separate process writing the YAML directly can still change it between the
revision read and cache commit; the next browse will detect its new revision.

Retailer scraping and local configuration/state I/O run outside the async
Telegram event loop, and the Telegram dispatcher processes a bounded number of
updates concurrently. Slow FirstCry responses therefore do not freeze unrelated
commands. Scrapes have both a global worker limit and a per-user limit; excess
requests receive a clear busy message instead of entering an unbounded queue.
Catalog and product-detail deadlines produce retry buttons, and shutdown stops
new submissions before draining the bounded workers. A timed-out synchronous
request can continue inside its worker until the underlying HTTP timeout, so
that worker remains reserved and is not falsely advertised as available.

For safety:

- the bot refuses to start without `TELEGRAM_OWNER_ID`;
- commands, callbacks, and messages must come from that exact user ID;
- even the owner is rejected in group chats to prevent watchlist disclosure;
- owner requests and unauthorized denial responses are rate-limited; and
- Telegram additions stop at the configured watchlist quota.

This is a single-owner model. Adding several allowed IDs would not create real
multi-user privacy because the project currently has one shared watchlist.

---

<a id="configuration-reference"></a>

## 🛠️ Configuration reference

The canonical watchlist is `hotwheels-monitor/config.yaml`.
It is empty in a fresh clone. `hotwheels-monitor/config.example.yaml` is a
copy-only, non-production template; its placeholder product remains commented
out so it can never be monitored accidentally.

The following block demonstrates the required shape only. Its placeholder URL
is not a real product and must not be copied unchanged.

```yaml
schema_version: 1
products:
  - id: hotwheels-example-1
    title: Hot Wheels Example Car
    url: https://www.firstcry.com/hot-wheels/replace-with-real-product/123456/product-detail
    pincode: "400001"

delay_between_requests: 3
```

The top-level `schema_version` must remain `1`. Every product needs:

| Field | Meaning |
| --- | --- |
| `id` | A unique identifier used to associate the product with saved state |
| `title` | A human-readable name shown in alerts |
| `url` | The real HTTPS FirstCry product-detail URL |
| `pincode` | The six-digit delivery pincode to check |

Products added through Telegram, the local menu, or authorized GitHub Issue
commands receive a full UUID-based ID such as
`prod_4d0f9a7b4a19451c97a6a9d18ccba319`. IDs already present in older valid
configurations are preserved so their notification history remains attached to
the same product. New IDs are generated and checked against the latest locked
snapshot; they are never derived from list position or product count.

Local watchlist mutations use one transaction covering read, validation,
mutation, and atomic replacement. A process-safe lock prevents Telegram and
the local CLI from overwriting each other's changes, while a SHA-256 revision
allows callers to reject stale optimistic writes. The lock file is
`hotwheels-monitor/.config.yaml.lock` and contains no watchlist data or secrets.
GitHub Issue commands use the Contents API blob SHA as their remote optimistic
revision. If another commit wins the race, the stale command leaves the issue
open and explains how to retry instead of reporting false success.

Keep pincodes quoted so YAML treats them as text. Do not place passwords,
tokens, email credentials, cookies, or payment information in this file.
Direct edits made by an editor do not participate in the application lock, so
stop local writers or use the supported interfaces while editing manually.
Validate changes without contacting FirstCry:

```bash
python scripts/check_config.py
```

Older unversioned configuration remains readable and is migrated in memory.
Persist the current schema with an atomic write and `.bak` recovery copy:

```bash
python scripts/check_config.py --migrate
```

If the active file becomes corrupt, monitoring stops instead of guessing. To
explicitly restore a previously validated backup, run:

```bash
python scripts/check_config.py --restore-backup
```

### GitHub Issue command parser

The repository contains one canonical parser at `scripts/issue_handler.py`.
Its contract is:

**Add product** — issue title: `Add product`

```text
Title: Hot Wheels product name
URL: https://www.firstcry.com/hot-wheels/product-name/123456/product-detail
Pincode: 400001
```

**Remove product** — issue title: `Remove product`

```text
URL: https://www.firstcry.com/hot-wheels/product-name/123456/product-detail
Pincode: 400001
```

**List products** — issue title: `List products` with an empty body.

The Issue-triggered workflow accepts commands only from the repository owner.
Additional trusted maintainers can be named explicitly in the repository
variable `ISSUE_COMMAND_ALLOWED_ACTORS` as a comma-separated list of GitHub
logins. Everyone else receives a denial and cannot read or change the
watchlist.

Every write path applies the same policy: six ASCII pincode digits, a bounded
and normalized title, and an HTTPS URL whose host is exactly
`www.firstcry.com` and whose path is a product-detail page. The monitor checks
the values again immediately before each request and refuses redirects that
leave that host. Invalid legacy configuration entries are logged and skipped;
they are never fetched.

---

## 🧪 Testing the project

From the repository root, create a development environment with the exact
locked runtime and audit tools:

```bash
python -m pip install --require-hashes -r requirements-dev.lock
```

Prove that every shipped Python entry point has all of its imports available:

```bash
python scripts/check_runtime_imports.py
```

Then run the deterministic regression suite:

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

Compile the main Python modules:

```bash
python -m py_compile \
  hotwheels-monitor/monitor.py \
  hotwheels-monitor/state_store.py \
  hotwheels-monitor/telegram_bot.py \
  scripts/issue_handler.py
```

Scan tracked files for common secret patterns:

```bash
python scripts/check_secrets.py --tracked
```

Before committing staged changes:

```bash
python scripts/check_secrets.py --staged
```

Tests use simulated store pages and mocked notification providers. They should
never send real Telegram, email, WhatsApp, or FirstCry requests. Live checks
belong in an explicitly manual, secret-gated smoke test.

The hosted pull-request checks run the regression suite, configuration check,
committed-file secret scanner, and complete application import check on Python
3.11, 3.12, and 3.13.

### Dependency policy

`pyproject.toml` is the human-edited source of truth. Runtime requirements and
development-only audit tooling are separate. Production and automation install
the generated `requirements.lock`; contributors install
`requirements-dev.lock`. Both locks contain exact versions and package hashes.

After intentionally changing a dependency range, install
[uv](https://docs.astral.sh/uv/) and regenerate both locks from the repository
root:

```bash
uv pip compile pyproject.toml --universal --python-version 3.11 \
  --generate-hashes --no-header --output-file requirements.lock
uv pip compile pyproject.toml --group dev --universal --python-version 3.11 \
  --generate-hashes --no-header --output-file requirements-dev.lock
```

Review the resulting version changes and run the full test suite before
committing them. Dependabot proposes weekly Python and GitHub Actions updates;
a separate audit runs on dependency pull requests, every Monday, and on manual
request. Security updates are reviewed like code changes rather than applied
silently.

---

## 🧱 Repository map

```text
.
├── .github/workflows/
│   ├── monitor.yml              # Scheduled/manual stock monitoring
│   └── secret-scan.yml          # Pull-request tests and secret checks
├── hotwheels-monitor/
│   ├── config.yaml              # Canonical watchlist
│   ├── env.example              # Environment variable template
│   ├── firstcry_scraper.py      # Catalog and product-page scraping
│   ├── monitor.py               # Monitoring and notification orchestration
│   ├── requirements.txt         # Compatibility link to the runtime lock
│   ├── state_store.py           # Local and GitHub-backed state storage
│   ├── stock_status.py          # Conservative stock classification
│   ├── telegram_bot.py          # Private owner-only Telegram interface
│   └── TESTING_GUIDE.md         # Additional testing notes
├── scripts/
│   ├── check_runtime_imports.py # Complete installed-import smoke check
│   ├── check_secrets.py         # Lightweight repository secret scanner
│   └── issue_handler.py         # Canonical Issue command parser
├── tests/                       # Deterministic regression tests
├── pyproject.toml               # Runtime/dev dependency declarations
├── requirements.lock            # Exact hash-locked production environment
├── requirements-dev.lock        # Exact hash-locked contributor environment
├── SECURITY.md                  # Responsible security reporting
└── README.md                    # You are here
```

---

## ⚠️ Honest limitations

This is an actively improving community project, not a finished commercial
service. Important limitations include:

- FirstCry can change its HTML, wording, bot protection, or endpoints at any
  time, which can temporarily break classification.
- A successful alert does not reserve stock. Another buyer may complete
  checkout first.
- The monitor does not verify price or MRP; check the product page before purchasing.
- Network failures, challenge pages, and ambiguous content are reported as
  `unknown`; they are not availability evidence.
- Product requests reuse one session per run and retry transient 429,
  500/502/503/504 and timeouts at most three times with capped jitter and
  bounded `Retry-After`, including after an exhausted final attempt before
  another product is checked. An overflowing valid delay defers the rest of
  that run without sleeping or retrying; backoff does not persist across runs.
  Permanent 4xx responses do not retry. The monitor
  logs checked, in-stock, out-of-stock, unknown, unattempted and total
  classified counts; CI exits nonzero below a 50% known-classification
  threshold or when the watchlist is empty. An empty run leaves saved state
  intact and reports that the watchlist needs a validated product. The
  in-process 480-second request/wait budget is cooperative, not a hard local
  wall-clock cap; blocking requests, state I/O and notification delivery may
  exceed it. The workflow has a separate 10-minute job timeout. If a valid
  `Retry-After` exceeds the allowed wait or remaining budget, the run stops
  further retailer requests and exits unhealthy.
- Notification delivery is at-least-once, not mathematically exactly-once. A
  hard crash after a provider accepts a message but before state persistence
  may produce a retry.
- The default configuration must be reviewed and replaced before unattended
  use.
- The Telegram interface is single-owner, not a multi-tenant hosted service.
- Rate limiting is process-local and resets when the Telegram process restarts.
- Python threads cannot forcibly terminate an in-progress synchronous HTTP
  call. User-facing deadlines return control immediately, while the bounded
  worker remains occupied until the request reaches its network timeout.
- Issue-driven repository writes remain disabled until their authorization and
  URL-validation boundary is complete.
- Checkout and order placement are not implemented.

Please review the [open issues](https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/issues)
before treating the project as production-ready.

Honesty is a feature: if you find a case where the software says something it
cannot prove, please report it.

---

## 🙌 Help build the project

This project can become a superstar repository only if it is useful,
trustworthy, and welcoming. Stars help visibility, but thoughtful
contributions build the product.

### You can help without writing code

- Reproduce an issue and describe every step clearly.
- Share sanitized HTML characteristics when FirstCry changes a page.
- Correct confusing or inaccurate documentation.
- Test setup instructions on Windows, macOS, or Linux.
- Suggest clearer Telegram messages or accessibility improvements.
- Share the repository with ethical collectors and developers.
- Star the project if you genuinely want to follow its progress.

### Development areas that need contributors

- safer URL and pincode validation;
- scraper fixtures and resilience;
- bounded network retries and run-health reporting;
- atomic configuration updates and stable product identifiers;
- Telegram responsiveness, cache freshness, and watchlist management;
- packaging, dependency locking, and reproducible installation;
- security review and threat modeling;
- documentation, onboarding, and multilingual explanations; and
- an ethical design for future checkout assistance that does not store payment
  credentials or enable bulk buying.

### A beginner-friendly contribution flow

1. Read the relevant [issue](https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/issues).
2. Comment with the approach you plan to take.
3. Fork the repository and create a focused branch.
4. Add or update a regression test.
5. Run the complete test and secret-scan commands.
6. Open a pull request explaining the behavior, evidence, and limitations.
7. Respond respectfully to review feedback.

Small, focused pull requests are easier to verify and safer to merge than one
large change that attempts to solve everything.

### Contribution principles

- Do not fabricate success, stock, prices, products, or user stories.
- Do not commit secrets, personal information, cookies, or payment data.
- Do not add retailer bypasses, aggressive scraping, or bulk-purchase features.
- Prefer conservative `unknown` results over confident guesses.
- Include tests for failure paths, not only happy paths.
- Be kind to beginners and precise during technical review.

---

## 🔐 Security and privacy

- Keep real credentials in `.env` locally or GitHub Actions secrets.
- Never include credentials in `config.yaml`, issues, screenshots, logs, or
  pull requests.
- Prefer a private fork if product interests or pincodes are sensitive.
- Rotate a credential immediately if it is exposed; deleting a commit is not
  sufficient.
- Review [`SECURITY.md`](SECURITY.md) before reporting a vulnerability.

The monitor does not need your FirstCry password, payment card, OTP, or account
session. Any feature requesting those values should be treated as suspicious.

---

## ❓ Frequently asked questions

### Does this automatically buy Hot Wheels?

No. It checks configured product pages and can send an availability alert. You
decide whether to visit FirstCry and complete checkout.

### Does an alert guarantee that I can order the product?

No. Availability can change between the check, notification delivery, and
checkout.

### Why not build a fast auto-buy bot?

The project is intended to help collectors, not automate bulk purchasing or
bypass retailer protections. Reliability, transparency, and fair use come
first.

### Can I use it without Telegram?

Yes. Configure email or WhatsApp, or combine several notification channels.

### Must my computer remain switched on?

Only for local monitoring. GitHub Actions can perform scheduled checks on
hosted runners after the repository and secrets are configured.

### Can several people share the Telegram bot?

Not safely today. The bot deliberately accepts one owner because the watchlist
is shared. True multi-user support needs per-user storage and privacy controls.

### Why did the monitor report `unknown`?

The page may have failed to load, returned a challenge, or lacked reliable
stock evidence. `Unknown` protects you from a false claim.

### Is this project production-ready?

Not yet. It has meaningful automated coverage and several reliability
improvements, but open production and security issues remain. Review them
before unattended use.

### How can I thank or support the maintainer?

Give the repository a genuine star, share a reproducible result, improve the
documentation, review an issue, or contribute a tested fix. Constructive help
is more valuable than hype.

---

## ⭐ Join the collector-and-builder community

If you are tired of learning about a Hot Wheels restock after it is already
gone, help us build something better—openly, carefully, and for the community.

- ⭐ [Star the repository](https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application)
- 🐛 [Report a reproducible problem](https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/issues/new)
- 🛠️ [Choose an issue and contribute](https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/issues)
- 🔎 [Review active pull requests](https://github.com/DineshDhanoki/Firstcry-Stock-Monitoring-Notification-Application/pulls)

Thank you to every collector, tester, developer, and supporter helping turn
this ambitious idea into a reliable open-source tool. 🚗💨
