# Gmail Codex Agent

Gmail Codex Agent is a small local automation bridge: send an email from an
allowlisted address, and this agent turns that email into a local Codex CLI
job. It polls Gmail over IMAP, extracts the command text, runs Codex in a
configured working directory, and sends a single completion summary email when
the job finishes.

It is meant for lightweight remote "vibe coding" from places where opening a
full development environment would be annoying: the subway, bed, a cafe line,
or a laptop running in clamshell mode.

## What It Does

- Polls Gmail for unread messages with a configured subject token.
- Accepts commands only from one allowlisted sender address.
- Sends completion summaries to a configured recipient address.
- Reads runtime settings from `.env`, environment variables, or CLI flags.
- Reads the Gmail app password from macOS Keychain.
- Runs Codex locally with full filesystem access:

```bash
codex exec --sandbox danger-full-access --skip-git-repo-check -C <codex-workdir>
```

- Sends exactly one completion notification through the installed
  `finish-email` skill script after Codex finishes.
- Does not store Gmail passwords in the repo or in `.env`.

## Requirements

- macOS with the `security` Keychain CLI.
- Python 3.
- Gmail IMAP enabled for the sender/login Gmail account.
- A Gmail app password for that account.
- Codex CLI installed and authenticated:

```bash
codex login
```

- Codex Python SDK installed from the official Codex repository:
  <https://github.com/openai/codex/tree/main/sdk/python>
- The bundled `finish-email` skill installed locally.

The SDK README currently documents this source install flow:

```bash
git clone https://github.com/openai/codex.git
cd codex/sdk/python
uv sync
source .venv/bin/activate
```

Install the bundled `finish-email` skill into your local Codex skills folder:

```bash
mkdir -p ~/.codex/skills
rsync -a skills/finish-email/ ~/.codex/skills/finish-email/
chmod +x ~/.codex/skills/finish-email/scripts/send_finish_email.py
```

The agent calls this local script after each Codex job:

```text
~/.codex/skills/finish-email/scripts/send_finish_email.py
```

## Setup

Create a local `.env` file:

```bash
cp .env.example .env
```

Edit `.env`. `GMAIL_CODEX_EMAIL_ADDRESS` is the Gmail mailbox the agent polls
and the outgoing From address. `GMAIL_CODEX_COMPLETION_TO` is the outgoing To
address for completion summaries.

```env
GMAIL_CODEX_EMAIL_ADDRESS=your-name@gmail.com
GMAIL_CODEX_ALLOWED_FROM=your-remote-email@example.com
GMAIL_CODEX_COMPLETION_TO=your-remote-email@example.com
GMAIL_CODEX_KEYCHAIN_SERVICE=codex-email
GMAIL_CODEX_LABEL=[Codex]
GMAIL_CODEX_SUBJECT_TOKEN=[Codex]
GMAIL_CODEX_POLL_INTERVAL=30
GMAIL_CODEX_CODEX_COMMAND=codex
GMAIL_CODEX_JOB_TIMEOUT=1800

# Optional. Defaults to the current user's home directory.
# GMAIL_CODEX_CODEX_WORKDIR=/path/to/workspace

# Optional. Leave empty to use the Codex CLI default model.
# GMAIL_CODEX_CODEX_MODEL=
```

Create a Gmail app password from Google Account settings:
<https://myaccount.google.com/apppasswords>

Store that Gmail app password in Keychain. Replace the address and password
with your real values, but do not commit them anywhere:

```bash
security add-generic-password \
  -a your-name@gmail.com \
  -s codex-email \
  -w "GMAIL_APP_PASSWORD" \
  -U
```

If you prefer to source `.env` first:

```bash
set -a
source .env
set +a

security add-generic-password \
  -a "$GMAIL_CODEX_EMAIL_ADDRESS" \
  -s "${GMAIL_CODEX_KEYCHAIN_SERVICE:-codex-email}" \
  -w "GMAIL_APP_PASSWORD" \
  -U
```

Settings precedence is CLI flag, then environment variable or `.env`, then
built-in default.

## Configuration

Required:

- `GMAIL_CODEX_EMAIL_ADDRESS`: Gmail login address for the polling agent. Also
  used as the outgoing From address for completion summaries.
- `GMAIL_CODEX_ALLOWED_FROM`: the only incoming email From address allowed to
  send commands.

Optional:

- `GMAIL_CODEX_COMPLETION_TO`: where completion summaries are sent. Default:
  `GMAIL_CODEX_ALLOWED_FROM`.
- `GMAIL_CODEX_KEYCHAIN_SERVICE`: Keychain service name. Default:
  `codex-email`.
- `GMAIL_CODEX_KEYCHAIN_ACCOUNT`: Keychain account name. Default:
  `GMAIL_CODEX_EMAIL_ADDRESS`.
- `GMAIL_CODEX_LABEL`: Gmail label/mailbox to select. Default: `[Codex]`.
- `GMAIL_CODEX_SUBJECT_TOKEN`: required subject substring. Default: `[Codex]`.
- `GMAIL_CODEX_POLL_INTERVAL`: polling interval in seconds. Default: `30`.
- `GMAIL_CODEX_CODEX_COMMAND`: Codex executable. Default: `codex`.
- `GMAIL_CODEX_CODEX_WORKDIR`: Codex working directory. Default: current
  user's home directory.
- `GMAIL_CODEX_CODEX_MODEL`: optional model override passed to Codex.
- `GMAIL_CODEX_JOB_TIMEOUT`: Codex job timeout in seconds. Default: `1800`.
- `GMAIL_CODEX_STATE_DIR`: state directory. Default: this repo's `.state`.

## Run

Check configuration, Keychain access, Codex CLI availability, and Gmail login:

```bash
python3 gmail_codex_agent.py --check
```

Preview one poll without executing Codex or marking mail handled:

```bash
python3 gmail_codex_agent.py --once --dry-run
```

Run in the foreground:

```bash
python3 gmail_codex_agent.py
```

Run in the background:

```bash
./start_agent.sh
```

Stop the background agent:

```bash
./stop_agent.sh
```

Watch logs:

```bash
tail -f logs/agent.log
```

## Email Command Format

Send or reply from `GMAIL_CODEX_ALLOWED_FROM` to
`GMAIL_CODEX_EMAIL_ADDRESS` with `[Codex]` in the subject. After Codex
finishes, the agent sends the summary email From `GMAIL_CODEX_EMAIL_ADDRESS`
To `GMAIL_CODEX_COMPLETION_TO`.

Recommended body:

```text
CODEX:
In /path/to/some-project, run the tests and fix the smallest failing issue.
```

If `CODEX:` is missing, the agent uses the visible reply body before quoted
previous mail.

## Completion Email Style

The agent asks Codex to return an email-ready Korean summary instead of raw
logs. Completion emails include:

- Status and original subject.
- A concise result summary.
- A short request preview.
- Exit code only when the Codex run fails.

## Usage Examples

Subject:

```text
[Codex] Clamshell subway vibe coding
```

Body:

```text
CODEX:
In /Users/me/code/my-app, run the tests, fix the smallest failing issue, and
send me the short version. I am standing on the subway pretending this is a
normal way to ship software.
```

Subject:

```text
[Codex] Bed-mode refactor
```

Body:

```text
CODEX:
In /Users/me/code/my-app, simplify the settings parser without changing
behavior. Keep the diff tiny. I am horizontal and emotionally committed to not
opening my laptop.
```
