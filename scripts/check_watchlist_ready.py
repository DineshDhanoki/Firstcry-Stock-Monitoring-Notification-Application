#!/usr/bin/env python3
"""Gate scheduled monitoring on a validated, non-empty watchlist."""

import argparse
import os
from pathlib import Path
import sys


APP_DIRECTORY = Path(__file__).resolve().parents[1] / "hotwheels-monitor"
sys.path.insert(0, str(APP_DIRECTORY))

from config_validation import ConfigValidationError, load_config_file  # noqa: E402


NOTIFICATION_CHANNELS = {
    "Telegram": ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"),
    "email": ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL", "SMTP_TO_EMAILS"),
    "WhatsApp": ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM", "TWILIO_WHATSAPP_TO"),
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    try:
        config = load_config_file(args.path)
    except (ConfigValidationError, OSError) as error:
        print(f"Invalid watchlist: {error}", file=sys.stderr)
        return 1

    ready = bool(config["products"])
    if ready and os.environ.get("GITHUB_ACTIONS") == "true":
        ready = any(
            all(os.environ.get(name, "").strip() for name in required)
            for required in NOTIFICATION_CHANNELS.values()
        )
        if not ready:
            print(
                "No complete notification channel is configured. Add all required "
                "GitHub Actions secrets for Telegram, email, or WhatsApp.",
                file=sys.stderr,
            )
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"ready={'true' if ready else 'false'}\n")
    if ready:
        print("Validated watchlist has products; monitor will run.")
        return 0
    if config["products"]:
        return 1
    message = "No products configured. Add and validate a watchlist before monitoring."
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        print(f"Scheduled check skipped: {message}")
        return 0
    print(message, file=sys.stderr)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
