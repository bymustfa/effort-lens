#!/usr/bin/env python3
"""Set up a Zendesk account for EffortLens.

UNTESTED AGAINST A LIVE ZENDESK ACCOUNT. This script was only exercised
against mocked HTTP responses. Run it with --dry-run first, read what it
plans to do, and check the result in Admin Center afterwards. See
docs/zendesk.md for the manual alternative and the exact API calls.

What it does (each step is skipped if the object already exists):
  1. Creates the custom ticket fields "Effort Score" (decimal),
     "Effort Category" (text) and "Effort Confidence" (decimal).
  2. Creates a webhook "EffortLens" that POSTs JSON to {public-url}/webhooks/zendesk.
  3. Creates a trigger that fires on ticket create/update when a public
     comment is added, except for updates made by the API user running
     this script (the integration user), and sends
     {"ticket_id": "{{ticket.id}}",
      "event_id": "{{ticket.id}}-{{ticket.updated_at_with_timestamp}}",
      "updater_email": "{{current_user.email}}"}.

Environment: ZENDESK_SUBDOMAIN, ZENDESK_EMAIL, ZENDESK_API_TOKEN and,
optionally, ZENDESK_WEBHOOK_SECRET (only compared with the webhook's
signing secret, which Zendesk generates itself).

Usage:
  python scripts/setup_zendesk.py --public-url https://effortlens.example.com --dry-run
  python scripts/setup_zendesk.py --public-url https://effortlens.example.com
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import sys
from typing import Any

import httpx

# Keep in sync with effortlens.adapters.sources.zendesk (looked up by title).
FIELDS: list[tuple[str, str, str]] = [
    ("Effort Score", "decimal", "EffortLens Customer Effort Score, 1.0 (low) to 7.0 (high)."),
    ("Effort Category", "text", "EffortLens topic category (billing, hardware, ...)."),
    ("Effort Confidence", "decimal", "EffortLens label confidence, 0.0 to 1.0."),
]
WEBHOOK_NAME = "EffortLens"
TRIGGER_TITLE = "EffortLens: score ticket on public comment"
PAYLOAD = json.dumps(
    {
        "ticket_id": "{{ticket.id}}",
        "event_id": "{{ticket.id}}-{{ticket.updated_at_with_timestamp}}",
        "updater_email": "{{current_user.email}}",
    }
)

JSON = dict[str, Any]


class Zendesk:
    def __init__(self, subdomain: str, email: str, token: str, client: httpx.Client) -> None:
        self.base = f"https://{subdomain}.zendesk.com/api/v2"
        self.auth = httpx.BasicAuth(f"{email}/token", token)
        self.client = client

    def call(self, method: str, path: str, body: JSON | None = None) -> JSON:
        url = path if path.startswith("https://") else self.base + path
        resp = self.client.request(method, url, json=body, auth=self.auth)
        if resp.status_code >= 400:
            # Never echo the request (it carries the credentials header).
            raise SystemExit(
                f"Zendesk returned {resp.status_code} for {method} {httpx.URL(url).path}: "
                f"{resp.text[:300]}"
            )
        data = resp.json() if resp.content else {}
        return data if isinstance(data, dict) else {}

    def list_all(self, path: str, key: str) -> list[JSON]:
        items: list[JSON] = []
        url: str | None = path
        for _ in range(100):
            if url is None:
                break
            data = self.call("GET", url)
            items.extend(data.get(key) or [])
            meta, links = data.get("meta"), data.get("links")
            if isinstance(meta, dict) and "has_more" in meta:
                url = links.get("next") if meta["has_more"] and isinstance(links, dict) else None
            else:
                url = data.get("next_page")
        return items


def run(zd: Zendesk | None, public_url: str, *, dry_run: bool, secret: str | None) -> None:
    """Create whatever is missing. With zd=None (dry run, no credentials), assume nothing exists."""
    endpoint = public_url.rstrip("/") + "/webhooks/zendesk"
    prefix = "[dry-run] would" if dry_run else "->"

    # The integration user: its own updates must not fire the trigger.
    me: JSON = zd.call("GET", "/users/me.json").get("user", {}) if zd else {}
    me_id = str(me.get("id") or "<integration-user-id>")
    print(f"Integration user: {me.get('email', '<ZENDESK_EMAIL>')} (id {me_id})")

    # 1. Custom ticket fields.
    existing = (
        {f.get("title") for f in zd.list_all("/ticket_fields.json", "ticket_fields")}
        if zd
        else set()
    )
    for title, kind, description in FIELDS:
        if title in existing:
            print(f"ok  ticket field '{title}' already exists")
            continue
        print(f"{prefix} create ticket field '{title}' ({kind})")
        if not dry_run and zd:
            zd.call(
                "POST",
                "/ticket_fields.json",
                {"ticket_field": {"type": kind, "title": title, "description": description}},
            )

    # 2. Webhook.
    hooks = zd.list_all("/webhooks", "webhooks") if zd else []
    hook = next((h for h in hooks if h.get("name") == WEBHOOK_NAME), None)
    if hook:
        print(f"ok  webhook '{WEBHOOK_NAME}' already exists (id {hook.get('id')})")
        if hook.get("endpoint") != endpoint:
            print(
                f"    warning: it points to {hook.get('endpoint')}, not {endpoint}; fix it by hand"
            )
    else:
        print(f"{prefix} create webhook '{WEBHOOK_NAME}' -> POST {endpoint}")
        if not dry_run and zd:
            hook = zd.call(
                "POST",
                "/webhooks",
                {
                    "webhook": {
                        "name": WEBHOOK_NAME,
                        "status": "active",
                        "endpoint": endpoint,
                        "http_method": "POST",
                        "request_format": "json",
                        "subscriptions": ["conditional_ticket_events"],
                    }
                },
            ).get("webhook")
    hook_id = str((hook or {}).get("id") or "<webhook-id>")

    if hook and zd and not dry_run:
        signing = zd.call("GET", f"/webhooks/{hook_id}/signing_secret").get("signing_secret", {})
        actual = str(signing.get("secret") or "")
        if secret and actual:
            match = hmac.compare_digest(secret, actual)
            print(
                "ok  ZENDESK_WEBHOOK_SECRET matches the webhook signing secret"
                if match
                else "!!  ZENDESK_WEBHOOK_SECRET does NOT match the webhook signing secret"
            )
        else:
            print(
                "    Set ZENDESK_WEBHOOK_SECRET to the webhook's signing secret: Admin Center >"
                " Apps and integrations > Webhooks > EffortLens > Signing secret > Reveal."
            )

    # 3. Trigger.
    triggers = zd.list_all("/triggers.json", "triggers") if zd else []
    if any(t.get("title") == TRIGGER_TITLE for t in triggers):
        print(f"ok  trigger '{TRIGGER_TITLE}' already exists")
    else:
        trigger = {
            "title": TRIGGER_TITLE,
            "active": True,
            "conditions": {
                # No "Ticket is Created/Updated" condition: the trigger runs on both.
                "all": [
                    {"field": "comment_is_public", "operator": "is", "value": "true"},
                    {"field": "current_user", "operator": "is_not", "value": me_id},
                ],
                "any": [],
            },
            "actions": [{"field": "notification_webhook", "value": [hook_id, PAYLOAD]}],
        }
        print(f"{prefix} create trigger '{TRIGGER_TITLE}'")
        print("    " + json.dumps(trigger))
        if not dry_run and zd:
            zd.call("POST", "/triggers.json", {"trigger": trigger})

    print("Done." if not dry_run else "Dry run: nothing was changed.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create the EffortLens fields, webhook and trigger in Zendesk "
        "(untested against a live account; try --dry-run first)."
    )
    parser.add_argument(
        "--public-url",
        required=True,
        help="EffortLens base URL, e.g. https://effortlens.example.com",
    )
    parser.add_argument("--dry-run", action="store_true", help="print what would be done")
    args = parser.parse_args(argv)

    if not args.public_url.startswith("https://"):
        print("warning: --public-url should be https:// so Zendesk can deliver securely")

    subdomain = os.environ.get("ZENDESK_SUBDOMAIN", "").strip().lower()
    email = os.environ.get("ZENDESK_EMAIL", "").strip()
    token = os.environ.get("ZENDESK_API_TOKEN", "").strip()
    secret = os.environ.get("ZENDESK_WEBHOOK_SECRET") or None

    if not (subdomain and email and token):
        if args.dry_run:
            print("No Zendesk credentials in the environment: showing the full plan.")
            run(None, args.public_url, dry_run=True, secret=secret)
            return 0
        print("Set ZENDESK_SUBDOMAIN, ZENDESK_EMAIL and ZENDESK_API_TOKEN.", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", subdomain):
        print("ZENDESK_SUBDOMAIN must be the bare account name, e.g. 'acme'.", file=sys.stderr)
        return 2

    with httpx.Client(timeout=30.0) as client:
        run(
            Zendesk(subdomain, email, token, client),
            args.public_url,
            dry_run=args.dry_run,
            secret=secret,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
