#!/usr/bin/env python3
"""Send a Codex task-completion summary email via Gmail SMTP.

Secrets are read from macOS Keychain. Do not store Gmail passwords in files.
"""

from __future__ import annotations

import argparse
import os
import smtplib
import subprocess
import sys
from email.message import EmailMessage
from pathlib import Path


DEFAULT_SERVICE = "codex-email"
DEFAULT_SUBJECT = "[Codex] Task complete"


def env_first(*names: str) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send a concise completion summary email using Gmail SMTP."
    )
    parser.add_argument(
        "--sender",
        default=env_first("FINISH_EMAIL_SENDER", "GMAIL_CODEX_EMAIL_ADDRESS"),
        help="Sender Gmail address.",
    )
    parser.add_argument(
        "--recipient",
        default=env_first(
            "FINISH_EMAIL_RECIPIENT",
            "GMAIL_CODEX_COMPLETION_TO",
            "GMAIL_CODEX_ALLOWED_FROM",
        ),
        help="Recipient email address.",
    )
    parser.add_argument(
        "--subject",
        default=DEFAULT_SUBJECT,
        help="Email subject.",
    )
    parser.add_argument("--body", help="Email body text.")
    parser.add_argument("--body-file", type=Path, help="Path to a UTF-8 body text file.")
    parser.add_argument(
        "--keychain-service",
        default=env_first(
            "FINISH_EMAIL_KEYCHAIN_SERVICE", "GMAIL_CODEX_KEYCHAIN_SERVICE"
        )
        or DEFAULT_SERVICE,
        help="macOS Keychain service name.",
    )
    parser.add_argument(
        "--keychain-account",
        default=None,
        help="macOS Keychain account name. Defaults to --sender.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the composed email without reading Keychain or sending.",
    )
    parser.add_argument(
        "--check-keychain",
        action="store_true",
        help="Validate that the Keychain password exists and is not empty, then exit.",
    )
    return parser.parse_args()


def require_value(name: str, value: str | None, hint: str) -> str:
    if value and value.strip():
        return value.strip()
    raise SystemExit(f"Missing {name}. {hint}")


def get_body(args: argparse.Namespace) -> str:
    if args.body and args.body_file:
        raise SystemExit("Use only one of --body or --body-file.")
    if args.body_file:
        return args.body_file.read_text(encoding="utf-8").strip()
    if args.body:
        return args.body.strip()
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()
    raise SystemExit("Provide the email body with --body, --body-file, or stdin.")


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
    except FileNotFoundError as exc:
        raise SystemExit("macOS security command was not found.") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.strip() or exc.stdout.strip()
        message = (
            f"No Keychain password found for service '{service}' and account "
            f"'{account}'."
        )
        if detail:
            message += f" security said: {detail}"
        raise SystemExit(message) from exc

    password = result.stdout.rstrip("\n")
    if not password:
        raise SystemExit(
            f"Keychain password for service '{service}' and account '{account}' is empty. "
            "Store a Gmail app password before sending."
        )
    return password


def build_message(sender: str, recipient: str, subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    return message


def send_message(message: EmailMessage, password: str) -> None:
    sender = str(message["From"])
    recipient = str(message["To"])
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(sender, password)
        smtp.send_message(message, from_addr=sender, to_addrs=[recipient])


def main() -> int:
    args = parse_args()
    sender = require_value(
        "sender",
        args.sender,
        "Pass --sender or set FINISH_EMAIL_SENDER/GMAIL_CODEX_EMAIL_ADDRESS.",
    )
    recipient = require_value(
        "recipient",
        args.recipient,
        "Pass --recipient or set FINISH_EMAIL_RECIPIENT/GMAIL_CODEX_COMPLETION_TO.",
    )
    account = args.keychain_account or sender

    if args.check_keychain:
        read_keychain_password(args.keychain_service, account)
        print("Keychain password exists and is non-empty.")
        return 0

    body = get_body(args)
    if not body:
        raise SystemExit("Email body is empty.")

    message = build_message(sender, recipient, args.subject, body)

    if args.dry_run:
        print("Dry run only. No Keychain access and no email sent.")
        print(f"From: {sender}")
        print(f"To: {recipient}")
        print(f"Subject: {args.subject}")
        print()
        print(body)
        return 0

    password = read_keychain_password(args.keychain_service, account)
    send_message(message, password)
    print(f"Sent completion summary to {recipient}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
