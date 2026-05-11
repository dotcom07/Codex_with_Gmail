---
name: finish-email
description: Send a concise task-completion summary email after Codex finishes work, using Gmail SMTP and a Gmail app password stored in macOS Keychain.
---

# Finish Email

## Workflow

At the end of a Codex task, prepare a short completion summary and send it with
`scripts/send_finish_email.py`.

Include only useful end-of-task facts:

- What was completed.
- Files changed, when relevant.
- Verification performed, when relevant.
- Blockers or incomplete items, when relevant.

Do not include secrets, API keys, passwords, private tokens, or long raw logs in
the email body.

## Install Locally

From this repository root:

```bash
mkdir -p ~/.codex/skills
rsync -a skills/finish-email/ ~/.codex/skills/finish-email/
chmod +x ~/.codex/skills/finish-email/scripts/send_finish_email.py
```

The Gmail Codex Agent looks for this script at:

```text
~/.codex/skills/finish-email/scripts/send_finish_email.py
```

## Credentials

Never store the Gmail app password in this skill, source files, `.env`, or chat.
Read it from macOS Keychain.

The script accepts these settings:

- `--sender`, `FINISH_EMAIL_SENDER`, or `GMAIL_CODEX_EMAIL_ADDRESS`
- `--recipient`, `FINISH_EMAIL_RECIPIENT`, `GMAIL_CODEX_COMPLETION_TO`, or
  `GMAIL_CODEX_ALLOWED_FROM`
- `--keychain-service`, `FINISH_EMAIL_KEYCHAIN_SERVICE`, or
  `GMAIL_CODEX_KEYCHAIN_SERVICE` (default: `codex-email`)
- `--keychain-account` (default: sender address)

Store the Gmail app password with placeholders replaced:

```bash
security add-generic-password \
  -a your-name@gmail.com \
  -s codex-email \
  -w "GMAIL_APP_PASSWORD" \
  -U
```

## Usage

Prefer a body file for multi-line summaries:

```bash
python ~/.codex/skills/finish-email/scripts/send_finish_email.py \
  --sender your-name@gmail.com \
  --recipient your-remote-email@example.com \
  --subject "[Codex] Task complete" \
  --body-file /path/to/summary.txt
```

For a safe preview without Keychain access or sending:

```bash
python ~/.codex/skills/finish-email/scripts/send_finish_email.py \
  --sender your-name@gmail.com \
  --recipient your-remote-email@example.com \
  --dry-run \
  --body "Task complete."
```

To check whether the Keychain password exists and is non-empty:

```bash
python ~/.codex/skills/finish-email/scripts/send_finish_email.py \
  --sender your-name@gmail.com \
  --check-keychain
```
