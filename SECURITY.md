# Security policy

## Protect credentials

Keep Telegram bot tokens, SMTP passwords, Twilio credentials, and GitHub tokens
in local environment files or GitHub Actions secrets. Never put credentials in
`config.yaml`, source files, issue bodies, screenshots, logs, or pull requests.

The repository ignores real `.env` files and provides `env.example` as a safe
template. Before committing, run:

```bash
python scripts/check_secrets.py --staged
```

The same scanner runs on pull requests and pushes to `main`. It is a baseline
guard; provider-side secret scanning should remain enabled in repository
settings.

## If a credential is exposed

Deleting a secret from the latest commit does not make it safe. Treat it as
compromised immediately:

1. Revoke or rotate it with the provider (BotFather, SMTP provider, Twilio, or
   GitHub).
2. Replace the value in local environments and GitHub Actions secrets.
3. Remove the secret from Git history using an appropriate history-rewrite
   tool, coordinating with every collaborator before force-pushing.
4. Review provider audit/delivery logs for unauthorized activity.
5. Document the incident without copying the credential into an issue.

## Reporting a vulnerability

Do not publish active credentials or exploitable security details in a public
issue. Contact the repository owner privately with a minimal reproduction,
affected commit, impact, and suggested mitigation. Public disclosure should
happen only after a fix and credential rotation are complete.
