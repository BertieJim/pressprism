#!/usr/bin/env python3
"""Send the nightly hook packet by email via the Resend HTTP API.

Reads the API key from resend.api at the project root; never prints it.
Uses curl_cffi (impersonate="chrome"), same fix as headlines/relay.py:
Resend sits behind Cloudflare, which blocks stdlib urllib's TLS fingerprint
(seen 2026-08-26 as RemoteDisconnected / SSL EOF, not just a UA-string 403).

Usage:
    daily_hook_mail.py --subject "..." --html packet.html [--to a@b.c] [img.jpg ...]
"""
import argparse
import base64
import pathlib
import sys

from curl_cffi import requests

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_TO = "bbtiggger@gmail.com"
# Same verified-domain sender prod uses (docker-compose.yml RESEND_FROM);
# an unverified sender silently falls back to account-owner-only delivery.
FROM = "Press Prism <login@pressprism.com>"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subject", required=True)
    ap.add_argument("--html", required=True, help="file with the HTML body")
    ap.add_argument("--to", default=DEFAULT_TO)
    ap.add_argument("attachments", nargs="*")
    args = ap.parse_args()

    key = (PROJECT_ROOT / "resend.api").read_text().strip()
    payload = {
        "from": FROM,
        "to": [args.to],
        "subject": args.subject,
        "html": pathlib.Path(args.html).read_text(),
        "attachments": [
            {"filename": pathlib.Path(p).name,
             "content": base64.b64encode(pathlib.Path(p).read_bytes()).decode()}
            for p in args.attachments
        ],
    }
    try:
        r = requests.post(
            "https://api.resend.com/emails",
            json=payload,
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"},
            impersonate="chrome",
            timeout=30,
        )
        r.raise_for_status()
        print(f"sent: {r.text[:200]}")
    except Exception as e:
        sys.exit(f"resend send failed: {e}")


if __name__ == "__main__":
    main()
