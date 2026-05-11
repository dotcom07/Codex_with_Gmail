#!/usr/bin/env python3
"""Poll Gmail for allowed commands and run them through Codex CLI."""

from __future__ import annotations

import argparse
import html
import imaplib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from email import policy
from email.message import Message
from email.parser import BytesParser
from email.utils import parseaddr
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
ENV_FILE = PROJECT_DIR / ".env"
DEFAULT_STATE_DIR = PROJECT_DIR / ".state"
DEFAULT_KEYCHAIN_SERVICE = "codex-email"
DEFAULT_GMAIL_LABEL = "[Codex]"
DEFAULT_SUBJECT_TOKEN = "[Codex]"
DEFAULT_POLL_INTERVAL_SECONDS = 30
DEFAULT_CODEX_COMMAND = "codex"
DEFAULT_CODEX_WORKDIR = str(Path.home())
DEFAULT_JOB_TIMEOUT_SECONDS = 1800
REQUEST_PREVIEW_LIMIT = 500
RESULT_EMAIL_LIMIT = 4000
FINISH_EMAIL_SCRIPT = (
    Path.home() / ".codex" / "skills" / "finish-email" / "scripts" / "send_finish_email.py"
)


@dataclass(frozen=True)
class Config:
    email_address: str
    allowed_from: str
    completion_to: str
    keychain_service: str
    keychain_account: str
    gmail_label: str
    subject_token: str
    poll_interval_seconds: int
    codex_command: str
    codex_workdir: str
    codex_model: str
    job_timeout_seconds: int
    state_dir: Path


@dataclass(frozen=True)
class IncomingCommand:
    uid: str
    mailbox: str
    sender: str
    subject: str
    message_id: str
    references: str
    body: str
    command: str


@dataclass(frozen=True)
class CodexResult:
    ok: bool
    returncode: int | None
    timed_out: bool
    text: str


def log(message: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def load_dotenv(path: Path = ENV_FILE) -> None:
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue

        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ.setdefault(key, value)


def env(name: str) -> str | None:
    return os.environ.get(name)


def required_setting(flag: str, env_name: str, value: str | None) -> str:
    if value and value.strip():
        return value.strip()
    raise SystemExit(f"Missing required setting. Set {flag} or {env_name}.")


def int_setting(name: str, value: int | str | None, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer.") from exc


def config_from_args(args: argparse.Namespace) -> Config:
    email_address = required_setting(
        "--email-address",
        "GMAIL_CODEX_EMAIL_ADDRESS",
        args.email_address or env("GMAIL_CODEX_EMAIL_ADDRESS"),
    )
    allowed_from = required_setting(
        "--allowed-from",
        "GMAIL_CODEX_ALLOWED_FROM",
        args.allowed_from or env("GMAIL_CODEX_ALLOWED_FROM"),
    ).lower()
    keychain_service = (
        args.keychain_service
        or env("GMAIL_CODEX_KEYCHAIN_SERVICE")
        or DEFAULT_KEYCHAIN_SERVICE
    )
    keychain_account = (
        args.keychain_account or env("GMAIL_CODEX_KEYCHAIN_ACCOUNT") or email_address
    )
    env_subject_token = env("GMAIL_CODEX_SUBJECT_TOKEN")
    env_state_dir = env("GMAIL_CODEX_STATE_DIR")
    return Config(
        email_address=email_address,
        allowed_from=allowed_from,
        completion_to=(
            args.completion_to or env("GMAIL_CODEX_COMPLETION_TO") or allowed_from
        ).strip().lower(),
        keychain_service=keychain_service,
        keychain_account=keychain_account,
        gmail_label=args.label or env("GMAIL_CODEX_LABEL") or DEFAULT_GMAIL_LABEL,
        subject_token=args.subject_token
        if args.subject_token is not None
        else (env_subject_token if env_subject_token is not None else DEFAULT_SUBJECT_TOKEN),
        poll_interval_seconds=int_setting(
            "poll interval",
            args.poll_interval
            if args.poll_interval is not None
            else env("GMAIL_CODEX_POLL_INTERVAL"),
            DEFAULT_POLL_INTERVAL_SECONDS,
        ),
        codex_command=args.codex_command
        or env("GMAIL_CODEX_CODEX_COMMAND")
        or DEFAULT_CODEX_COMMAND,
        codex_workdir=args.codex_workdir
        or env("GMAIL_CODEX_CODEX_WORKDIR")
        or DEFAULT_CODEX_WORKDIR,
        codex_model=args.codex_model or env("GMAIL_CODEX_CODEX_MODEL") or "",
        job_timeout_seconds=int_setting(
            "job timeout",
            args.job_timeout
            if args.job_timeout is not None
            else env("GMAIL_CODEX_JOB_TIMEOUT"),
            DEFAULT_JOB_TIMEOUT_SECONDS,
        ),
        state_dir=args.state_dir
        or (Path(env_state_dir) if env_state_dir else DEFAULT_STATE_DIR),
    )


def read_keychain_password(service: str, account: str) -> str:
    try:
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-a",
                account,
                "-s",
                service,
                "-w",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.strip() or exc.stdout.strip()
        raise SystemExit(
            f"Keychain password not found for service '{service}' and account '{account}'. "
            f"{detail}"
        ) from exc

    password = result.stdout.rstrip("\n")
    if not password:
        raise SystemExit(
            f"Keychain password for service '{service}' and account '{account}' is empty."
        )
    return password


def imap_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', r"\"")
    return f'"{escaped}"'


def load_state(state_dir: Path) -> dict[str, list[str]]:
    path = state_dir / "processed.json"
    if not path.exists():
        return {"handled": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"handled": []}
    handled = data.get("handled", [])
    if not isinstance(handled, list):
        handled = []
    return {"handled": [str(item) for item in handled]}


def save_state(state_dir: Path, state: dict[str, list[str]]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    handled = state.get("handled", [])[-1000:]
    path = state_dir / "processed.json"
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps({"handled": handled}, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def connect_imap(config: Config, password: str) -> imaplib.IMAP4_SSL:
    mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
    mail.login(config.email_address, password)
    return mail


def select_mailbox(mail: imaplib.IMAP4_SSL, preferred_label: str) -> str:
    for mailbox in (preferred_label, "INBOX"):
        status, _ = mail.select(imap_quote(mailbox))
        if status == "OK":
            return mailbox
    raise RuntimeError(f"Could not select Gmail label '{preferred_label}' or INBOX.")


def search_unseen_uids(mail: imaplib.IMAP4_SSL) -> list[str]:
    status, data = mail.uid("SEARCH", None, "UNSEEN")
    if status != "OK" or not data or data[0] is None:
        return []
    return [uid.decode("ascii") for uid in data[0].split()]


def fetch_message(mail: imaplib.IMAP4_SSL, uid: str) -> Message | None:
    status, data = mail.uid("FETCH", uid, "(BODY.PEEK[])")
    if status != "OK":
        return None
    for item in data:
        if isinstance(item, tuple):
            return BytesParser(policy=policy.default).parsebytes(item[1])
    return None


def sender_address(message: Message) -> str:
    return parseaddr(str(message.get("From", "")))[1].lower()


def plain_text_from_html(value: str) -> str:
    value = re.sub(r"(?is)<(br|/p|/div|/li)\b[^>]*>", "\n", value)
    value = re.sub(r"(?is)<style\b.*?</style>|<script\b.*?</script>", "", value)
    value = re.sub(r"(?s)<[^>]+>", "", value)
    return html.unescape(value)


def message_body(message: Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if message.is_multipart():
        for part in message.walk():
            if part.is_multipart():
                continue
            disposition = str(part.get_content_disposition() or "")
            if disposition == "attachment":
                continue
            content_type = part.get_content_type()
            try:
                content = part.get_content()
            except LookupError:
                continue
            if not isinstance(content, str):
                continue
            if content_type == "text/plain":
                plain_parts.append(content)
            elif content_type == "text/html":
                html_parts.append(plain_text_from_html(content))
    else:
        try:
            content = message.get_content()
        except LookupError:
            content = ""
        if isinstance(content, str):
            if message.get_content_type() == "text/html":
                html_parts.append(plain_text_from_html(content))
            else:
                plain_parts.append(content)

    return "\n".join(plain_parts or html_parts).strip()


def extract_command(body: str) -> str:
    text = body.replace("\r\n", "\n").replace("\r", "\n").strip()

    marker_match = re.search(r"(?im)^\s*(CODEX|COMMAND|명령)\s*:\s*$", text)
    if marker_match:
        text = text[marker_match.end() :].strip()

    stop_patterns = [
        r"(?im)^\s*On .+ wrote:\s*$",
        r"(?im)^\s*-{2,}\s*Original Message\s*-{2,}\s*$",
        r"(?im)^\s*From:\s*.+$",
        r"(?im)^\s*보낸 사람:\s*.+$",
        r"(?m)^\s*>.*$",
    ]
    stop_at = len(text)
    for pattern in stop_patterns:
        match = re.search(pattern, text)
        if match:
            stop_at = min(stop_at, match.start())

    lines = []
    for line in text[:stop_at].splitlines():
        if line.strip() == "--":
            break
        if line.strip() in {
            "네이버 메일 앱에서 보냈습니다.",
            "Sent from my iPhone",
            "Sent from my iPad",
        }:
            break
        lines.append(line)
    return "\n".join(lines).strip()


def build_incoming_command(
    uid: str, mailbox: str, message: Message, config: Config
) -> IncomingCommand | None:
    sender = sender_address(message)
    subject = str(message.get("Subject", ""))

    if sender != config.allowed_from:
        log(f"Skipping UID {uid}: sender '{sender}' is not allowlisted.")
        return None
    if config.subject_token and config.subject_token not in subject:
        log(f"Skipping UID {uid}: subject does not contain {config.subject_token!r}.")
        return None

    body = message_body(message)
    command = extract_command(body)
    return IncomingCommand(
        uid=uid,
        mailbox=mailbox,
        sender=sender,
        subject=subject,
        message_id=str(message.get("Message-ID", "")),
        references=str(message.get("References", "")),
        body=body,
        command=command,
    )


def truncate(value: str, limit: int = 12000) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + f"\n\n[truncated {len(value) - limit} characters]"


def run_codex(command_text: str, config: Config, job_id: str) -> CodexResult:
    config.state_dir.mkdir(parents=True, exist_ok=True)
    output_file = config.state_dir / f"{job_id}_last_message.txt"
    prompt = (
        "The following request arrived by email from the configured allowlisted user.\n\n"
        "Handle it as a Codex task. Your final answer will be sent directly as a "
        "plain-text completion email, so make it polished and easy to read.\n\n"
        "Final answer requirements:\n"
        "- Write in Korean.\n"
        "- Start with one short status sentence.\n"
        "- Then use this compact structure when relevant: 완료한 일, 변경 파일, 검증, 참고.\n"
        "- Keep it under 8 short bullet lines unless there is a real blocker.\n"
        "- Do not paste raw command output, stack traces, or long diffs unless they are essential.\n"
        "- Explicitly say when tests were not run or something could not be completed.\n"
        "- Do not send any completion email yourself; the Gmail polling wrapper will "
        "call the finish-email skill script exactly once after you finish.\n\n"
        "User request:\n"
        f"{command_text}"
    )

    cmd = [
        config.codex_command,
        "exec",
        "--sandbox",
        "danger-full-access",
        "--skip-git-repo-check",
        "--color",
        "never",
        "--output-last-message",
        str(output_file),
        "-C",
        config.codex_workdir,
    ]
    if config.codex_model:
        cmd.extend(["-m", config.codex_model])
    cmd.append(prompt)

    log(f"Running Codex for job {job_id} in {config.codex_workdir}")
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=config.job_timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        text = (exc.stdout or "") + "\n" + (exc.stderr or "")
        return CodexResult(
            ok=False,
            returncode=None,
            timed_out=True,
            text=truncate(text.strip() or "Codex execution timed out."),
        )

    final_text = ""
    if output_file.exists():
        final_text = output_file.read_text(encoding="utf-8", errors="replace").strip()
    if not final_text:
        final_text = (result.stdout + "\n" + result.stderr).strip()

    return CodexResult(
        ok=result.returncode == 0,
        returncode=result.returncode,
        timed_out=False,
        text=truncate(final_text or "(Codex finished without output.)"),
    )


def mark_seen(mail: imaplib.IMAP4_SSL, uid: str) -> None:
    mail.uid("STORE", uid, "+FLAGS", r"(\Seen)")


def email_excerpt(value: str, limit: int) -> str:
    text = value.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n... ({len(text) - limit}자 생략)"


def completion_email_body(incoming: IncomingCommand, result: CodexResult) -> str:
    status = "성공" if result.ok else "실패"
    if result.timed_out:
        status = "시간 초과"

    request_preview = email_excerpt(
        incoming.command or "(명령 본문 없음)", REQUEST_PREVIEW_LIMIT
    )
    result_summary = email_excerpt(result.text, RESULT_EMAIL_LIMIT)

    lines = [
        "Codex 작업 결과",
        "",
        f"상태: {status}",
        f"제목: {incoming.subject}",
        "",
        "요약:",
        result_summary,
        "",
        "요청 미리보기:",
        request_preview,
    ]
    if result.returncode is not None and not result.ok:
        lines.extend(["", f"Exit code: {result.returncode}"])
    return "\n".join(lines)


def send_completion_email(
    incoming: IncomingCommand, result: CodexResult, config: Config
) -> bool:
    if not FINISH_EMAIL_SCRIPT.exists():
        log(f"Finish-email script not found: {FINISH_EMAIL_SCRIPT}")
        return False

    subject = "[Codex] 작업 완료 요약"
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(FINISH_EMAIL_SCRIPT),
                "--sender",
                config.email_address,
                "--recipient",
                config.completion_to,
                "--keychain-service",
                config.keychain_service,
                "--keychain-account",
                config.keychain_account,
                "--subject",
                subject,
                "--body",
                completion_email_body(incoming, result),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        log("Finish-email script timed out.")
        return False

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        log(f"Finish-email script failed: {detail}")
        return False

    log("Sent completion email via finish-email skill script.")
    return True


def handle_one(
    mail: imaplib.IMAP4_SSL,
    incoming: IncomingCommand,
    config: Config,
    dry_run: bool,
) -> CodexResult:
    if not incoming.command:
        result = CodexResult(
            ok=False,
            returncode=None,
            timed_out=False,
            text="No command text was found in the email body.",
        )
    elif dry_run:
        result = CodexResult(
            ok=True,
            returncode=0,
            timed_out=False,
            text=f"Dry run: would execute this command:\n\n{incoming.command}",
        )
    else:
        result = run_codex(incoming.command, config, incoming.uid)

    if dry_run:
        log(f"Dry run result for UID {incoming.uid}:\n{result.text}")
    else:
        send_completion_email(incoming, result, config)
        mark_seen(mail, incoming.uid)
        log(
            f"Marked UID {incoming.uid} handled. "
            "Notification was delegated to the finish-email skill script."
        )
    return result


def poll_once(config: Config, password: str, dry_run: bool) -> int:
    state = load_state(config.state_dir)
    handled = set(state["handled"])
    processed = 0

    mail = connect_imap(config, password)
    try:
        mailbox = select_mailbox(mail, config.gmail_label)
        uids = search_unseen_uids(mail)
        log(f"Found {len(uids)} unseen message(s) in {mailbox}.")

        for uid in uids:
            state_key = f"{mailbox}:{uid}"
            if state_key in handled:
                continue
            message = fetch_message(mail, uid)
            if message is None:
                continue
            incoming = build_incoming_command(uid, mailbox, message, config)
            if incoming is None:
                if not dry_run:
                    state["handled"].append(state_key)
                    save_state(config.state_dir, state)
                continue

            log(f"Processing UID {uid}: {incoming.subject}")
            handle_one(mail, incoming, config, dry_run)
            processed += 1
            if not dry_run:
                state["handled"].append(state_key)
                save_state(config.state_dir, state)
    finally:
        try:
            mail.close()
        except imaplib.IMAP4.error:
            pass
        mail.logout()

    return processed


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Poll Gmail for [Codex] commands from an allowlisted sender."
    )
    parser.add_argument("--email-address")
    parser.add_argument("--allowed-from")
    parser.add_argument("--completion-to")
    parser.add_argument("--keychain-service")
    parser.add_argument("--keychain-account")
    parser.add_argument("--label")
    parser.add_argument(
        "--subject-token",
        default=None,
        help="Required subject substring. Set to an empty string to disable.",
    )
    parser.add_argument("--poll-interval", type=int)
    parser.add_argument("--codex-command")
    parser.add_argument("--codex-workdir")
    parser.add_argument("--codex-model")
    parser.add_argument("--job-timeout", type=int)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--once", action="store_true", help="Poll once and exit.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read matching mail and show what would run, but do not execute or mark handled.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check config, Keychain, and codex CLI availability, then exit.",
    )
    return parser.parse_args()


def check_ready(config: Config, password: str) -> None:
    subprocess.run([config.codex_command, "--version"], check=True, capture_output=True, text=True)
    connect_imap(config, password).logout()
    log("Config, Keychain, codex CLI, and Gmail login are ready.")


def main() -> int:
    args = parse_args()
    load_dotenv()
    config = config_from_args(args)
    password = read_keychain_password(config.keychain_service, config.keychain_account)

    if args.check:
        check_ready(config, password)
        return 0

    log(
        "Starting Gmail Codex agent "
        f"(allowed_from={config.allowed_from}, completion_to={config.completion_to}, "
        f"label={config.gmail_label}, workdir={config.codex_workdir}, "
        f"dry_run={args.dry_run})"
    )
    while True:
        try:
            count = poll_once(config, password, args.dry_run)
            if count:
                log(f"Processed {count} message(s).")
        except KeyboardInterrupt:
            log("Stopped by user.")
            return 0
        except Exception as exc:
            log(f"Error: {exc}")

        if args.once:
            return 0
        time.sleep(config.poll_interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
