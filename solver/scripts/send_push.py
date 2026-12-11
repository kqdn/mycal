"""Send a test Web Push to the installed app (Milestone 11 step a, the notifications spike).

Run from solver/:

    uv run python scripts/send_push.py init --subject mailto:<you@example.com>
    uv run python scripts/send_push.py public-key
    uv run python scripts/send_push.py send subscription.json

`init` makes a VAPID key pair once and keeps it, with the subject, in data/
(gitignored): data/vapid_private.pem and data/vapid.json. `public-key` prints
the key for web/.env.local (VITE_VAPID_PUBLIC_KEY). `send` takes the
subscription JSON copied from the app (a file, or - for stdin) and prints the
moment it was sent, so the arrival time can be compared.

Spike only: step e replaces this with subscriptions stored per user and a job.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

DATA = Path("data")
PRIVATE_KEY = DATA / "vapid_private.pem"
CONFIG = DATA / "vapid.json"
TTL_SECONDS = 4 * 60 * 60  # how long the push service keeps trying a phone that's asleep or offline


def init(subject: str) -> None:
    if PRIVATE_KEY.exists():
        sys.exit(f"{PRIVATE_KEY} already exists. Delete it first to make new keys (every subscription must then be made again).")
    if not subject.startswith(("mailto:", "https://")):
        sys.exit("The subject must start with mailto: or https://")
    DATA.mkdir(exist_ok=True)
    vapid = Vapid()
    vapid.generate_keys()
    vapid.save_key(str(PRIVATE_KEY))
    CONFIG.write_text(json.dumps({"subject": subject, "public_key": public_key(vapid)}, indent=2) + "\n")
    print(f"Saved {PRIVATE_KEY} and {CONFIG}. Put this in web/.env.local:")
    print(f"VITE_VAPID_PUBLIC_KEY={public_key(vapid)}")


def public_key(vapid: Vapid) -> str:
    """The public key as the browser wants it: the uncompressed point, base64url without padding."""
    raw = vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def load_config() -> dict[str, str]:
    if not CONFIG.exists():
        sys.exit("No VAPID keys yet. Run: uv run python scripts/send_push.py init --subject mailto:<you@example.com>")
    return json.loads(CONFIG.read_text())


def env() -> None:
    """Print the key and subject as solver/.env lines for the check-in job (VAPID_PRIVATE_KEY, VAPID_SUBJECT).

    The key is the private key's DER, base64url, which pywebpush takes as a string. Secret: put it in
    solver/.env (gitignored) or a Fly secret, never in the repo.
    """
    from cryptography.hazmat.primitives.serialization import NoEncryption, PrivateFormat

    config = load_config()
    vapid = Vapid.from_file(str(PRIVATE_KEY))
    der = vapid.private_key.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption())
    print(f"VAPID_PRIVATE_KEY={base64.urlsafe_b64encode(der).rstrip(b'=').decode()}")
    print(f"VAPID_SUBJECT={config['subject']}")


def send(source: str, body: str | None) -> None:
    config = load_config()
    subscription = json.loads(sys.stdin.read() if source == "-" else Path(source).read_text())
    sent = datetime.now().astimezone()
    payload = {
        "title": "MyCal test",
        "body": body or f"Sent at {sent:%-I:%M:%S %p}",
        "url": "/?view=today",
        "sentAt": sent.isoformat(),
    }
    try:
        response = webpush(
            subscription,
            json.dumps(payload),
            vapid_private_key=str(PRIVATE_KEY),
            vapid_claims={"sub": config["subject"]},
            ttl=TTL_SECONDS,
            headers={"Urgency": "high"},
        )
    except WebPushException as error:
        status = error.response.status_code if error.response is not None else "no response"
        gone = " The subscription is gone: subscribe again in the app." if status in (404, 410) else ""
        sys.exit(f"Push refused ({status}): {error}.{gone}")
    status = getattr(response, "status_code", "?")
    print(f"Sent at {sent:%Y-%m-%d %I:%M:%S %p %Z} (push service answered {status})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    init_parser = commands.add_parser("init", help="make and keep a VAPID key pair")
    init_parser.add_argument("--subject", required=True, help="mailto: or https: contact for the push service")
    commands.add_parser("public-key", help="print the public key for VITE_VAPID_PUBLIC_KEY")
    commands.add_parser("env", help="print VAPID_PRIVATE_KEY and VAPID_SUBJECT for solver/.env (secret)")
    send_parser = commands.add_parser("send", help="send a test push")
    send_parser.add_argument("subscription", help="subscription JSON file from the app, or - for stdin")
    send_parser.add_argument("--body", help="notification text (default: the time it was sent)")
    args = parser.parse_args()
    if args.command == "init":
        init(args.subject)
    elif args.command == "public-key":
        print(load_config()["public_key"])
    elif args.command == "env":
        env()
    else:
        send(args.subscription, args.body)


if __name__ == "__main__":
    main()
