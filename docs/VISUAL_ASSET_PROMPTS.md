# Visual asset production brief

This file contains the production prompts and capture rules for README visuals.
The goal is a persuasive project page without inventing product behavior,
retailer screens, purchases, testimonials, or success evidence.

## 1. Hero banner prompt

Use this prompt with a high-quality image generator:

```text
Use case: ads-marketing
Asset type: GitHub README hero banner for an ethical open-source collector tool

Primary request:
Create a premium ultra-wide 3:1 banner that instantly communicates this flow:
a collector chooses a generic die-cast toy car, open-source software monitors
availability, and a notification reaches the collector. The result must feel
exciting, trustworthy, community-built, and technically polished—not like a
commercial advertisement or an automatic purchasing bot.

Scene/backdrop:
Deep midnight-navy to indigo gradient with subtle code-grid lines, soft signal
arcs, restrained particles, and generous negative space.

Subject:
One original generic die-cast toy car with realistic metal and plastic texture;
a clean monitoring pulse or scan motif; a smartphone-shaped availability alert;
small collaboration nodes suggesting an open-source community.

Style/medium:
Sophisticated 3D illustration blended with clean vector-like interface motifs;
polished GitHub open-source aesthetic; high contrast and readable at small size.

Composition:
Ultra-wide panoramic 3:1 layout. Car on the left, monitoring engine in the
center, notification on the right. Keep every important object inside the
central safe area so GitHub/mobile cropping does not remove the story.

Lighting and palette:
Friendly cinematic rim lighting. Midnight navy, indigo, electric cyan, warm
amber, and restrained red accents.

Constraints:
No words, letters, numbers, logos, trademarks, official brand marks,
recognizable commercial packaging, watermark, fake retailer interface,
checkout button, cart, payment card, CAPTCHA bypass, or guaranteed-stock claim.
The car must be an original generic design. Do not imply automatic purchasing.
```

Current project asset:
`docs/assets/collector-stock-alerts-banner.png` at 2172×724 pixels.

## 2. Screenshot capture prompt

Do not ask an image generator to fabricate screenshots. Give the following
brief to a contributor or a browser/desktop capture agent:

```text
Capture three genuine, sanitized screenshots from the working repository.

Screenshot A — notification outcome:
- Trigger the project's test notification using a dedicated demo bot/account.
- Show one Telegram alert with a clearly fictional product title such as
  "DEMO — Collector Car" and a non-sensitive example pincode.
- Crop away the Telegram account name, personal avatar, chat list, timestamps
  unrelated to the demo, tokens, IDs, and other conversations.
- Add a small visible "DEMO" label outside the app UI; do not alter the message
  to look like a real FirstCry purchase confirmation.

Screenshot B — successful automation:
- Capture a genuine green GitHub Actions monitor/test run from the repository.
- Show the workflow name and successful checks.
- Hide account notifications, unrelated repository tabs, commit emails,
  secrets, runner tokens, and private browser content.
- Do not claim that a green workflow proves a product was purchased.

Screenshot C — monitor decision:
- Run the deterministic test/demo path against a sanitized local fixture.
- Capture concise terminal output showing a product check, conservative stock
  classification, and notification result.
- Use a clean terminal theme at readable size; hide usernames, home paths,
  environment variables, tokens, and unrelated commands.

Output requirements:
- PNG, minimum 1600 px wide for desktop captures.
- Consistent dark theme and 16–24 px safe margins.
- No promotional annotations beyond a small "DEMO" label and short caption.
- Preserve the real interface; never invent metrics, orders, users, or alerts.
```

Suggested paths:

```text
docs/assets/demo-telegram-alert.png
docs/assets/demo-github-actions.png
docs/assets/demo-monitor-terminal.png
```

## 3. Demo GIF production prompt

Give this prompt to a screen-recording/video agent. The GIF must be assembled
from a real sanitized demo, not generated as fictional evidence.

```text
Create a 10–12 second silent demo of the FirstCry Hot Wheels Stock Monitor.
Use only the repository's deterministic demo/test data; do not scrape or imply
a live purchase. Record at 1440×900 or 1280×720 and export an optimized GIF
under 10 MB plus an MP4 source file.

Storyboard:
0.0–2.0 seconds — Show a sanitized config entry containing a fictional demo
product, an example FirstCry-shaped URL clearly marked as a fixture, and the
pincode 400001.

2.0–5.0 seconds — Run the monitor's deterministic demo/test command. Highlight
the sequence "Checking" → "IN STOCK" → "Notification delivered". Do not show
tokens, local usernames, home paths, or unrelated terminal content.

5.0–8.5 seconds — Transition to the genuine demo Telegram notification. Keep a
visible "DEMO" label and show that this is an availability alert, not an order
confirmation.

8.5–12.0 seconds — End on a clean card reading:
"Monitor → Alert → You decide"
"Open source • Collector-first"

Motion and style:
- Smooth cursor movement and two restrained zooms maximum.
- No rapid flashing, fake loading bars, fake purchase success, cart animation,
  payment screen, retailer login, or copyrighted music.
- Use the same midnight navy, cyan, and warm amber visual palette as the hero.
- Captions must be large enough to read on GitHub without opening the asset.
- Loop cleanly by fading from the closing card back to the config view.
```

Suggested paths:

```text
docs/assets/stock-monitor-demo.gif
docs/assets/stock-monitor-demo.mp4
```

## 4. README placement after assets are verified

Place the hero above the project title. Place the GIF immediately after the
four-step summary table. Put the three screenshots in a compact section titled
`See real project output`, each with a factual one-sentence caption.

Never merge README references to screenshots or a GIF before those files exist
and have been checked for secrets, personal data, fabricated claims, and
readability on both desktop and mobile.
