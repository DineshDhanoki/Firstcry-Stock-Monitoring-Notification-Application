import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_secrets.py"
SPEC = importlib.util.spec_from_file_location("check_secrets", SCRIPT)
assert SPEC and SPEC.loader
check_secrets = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_secrets)


class SecretScanTests(unittest.TestCase):
    def test_rejects_real_dotenv_names_at_any_depth(self):
        self.assertTrue(check_secrets.is_forbidden_env_path(".env"))
        self.assertTrue(check_secrets.is_forbidden_env_path("hotwheels-monitor/.env.local"))
        self.assertFalse(check_secrets.is_forbidden_env_path("hotwheels-monitor/env.example"))
        self.assertFalse(check_secrets.is_forbidden_env_path(".env.example"))

    def test_allows_documented_placeholders(self):
        text = "\n".join(
            [
                "TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here",
                "SMTP_PASSWORD=<replace-me>",
                "TWILIO_AUTH_TOKEN=${TWILIO_AUTH_TOKEN}",
            ]
        )
        self.assertEqual([], check_secrets.scan_text("env.example", text))

    def test_detects_project_credentials(self):
        telegram_token = "123456789" + ":" + ("A" * 35)
        twilio_sid = "AC" + ("a" * 32)
        telegram_name = "TELEGRAM_BOT_" + "TOKEN"
        twilio_name = "TWILIO_ACCOUNT_" + "SID"
        text = f"{telegram_name}={telegram_token}\n{twilio_name}={twilio_sid}\n"
        findings = check_secrets.scan_text("accidental.env", text)
        self.assertTrue(any("Telegram bot token" in finding for finding in findings))
        self.assertTrue(any("Twilio Account SID" in finding for finding in findings))

    def test_detects_non_placeholder_sensitive_assignment(self):
        variable = "SMTP_" + "PASSWORD"
        findings = check_secrets.scan_text("settings.yaml", f"{variable}=correct-horse-battery-staple")
        self.assertIn("settings.yaml: SMTP_PASSWORD has a non-placeholder value", findings)

    def test_detects_private_key_header(self):
        header = "-----BEGIN " + "PRIVATE KEY-----"
        findings = check_secrets.scan_text("server.pem", header)
        self.assertEqual(["server.pem: possible private key"], findings)


if __name__ == "__main__":
    unittest.main()
