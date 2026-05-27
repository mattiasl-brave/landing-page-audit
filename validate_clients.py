#!/usr/bin/env python3
"""
Pre-flight validation — ping all three platforms for every client in clients.json.

Usage:
  python validate_clients.py                    # all clients
  python validate_clients.py --client "Name"    # single client
"""

import argparse
import json
import logging
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

# Colour codes for terminal output
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
RESET = "\033[0m"


def _ok(label: str) -> str:
    return f"  {GREEN}✓{RESET} {label}"


def _fail(label: str, detail: str = "") -> str:
    suffix = f" — {detail}" if detail else ""
    return f"  {RED}✗{RESET} {label}{suffix}"


def _skip(label: str) -> str:
    return f"  {YELLOW}–{RESET} {label} (not configured)"


def validate_client(client: dict, middleware_client, all_passed: list[bool]) -> None:
    name = client["name"]
    print(f"\n{'─' * 50}")
    print(f"  {name}")
    print(f"{'─' * 50}")

    client_ok = True

    # ── GA4 ──────────────────────────────────────────────────────────────────
    from connectors.ga4 import ping as ga4_ping
    try:
        ok = ga4_ping(property_id=client["ga4_property_id"])
        if ok:
            print(_ok(f"GA4  {client['ga4_property_id']}"))
        else:
            print(_fail("GA4", "ping returned False"))
            client_ok = False
    except Exception as e:
        print(_fail("GA4", str(e)))
        client_ok = False

    # ── Google Ads middleware ─────────────────────────────────────────────────
    if client.get("google_ads_customer_id"):
        try:
            result = middleware_client.get_google_ads_paid_urls(
                customer_id=client["google_ads_customer_id"],
                start_date="yesterday",
                end_date="yesterday",
            )
            print(_ok(f"Google Ads  {client['google_ads_customer_id']}  ({len(result)} ads yesterday)"))
        except Exception as e:
            print(_fail(f"Google Ads  {client['google_ads_customer_id']}", str(e)))
            client_ok = False
    else:
        print(_skip("Google Ads"))

    # ── Meta middleware ───────────────────────────────────────────────────────
    if client.get("meta_ad_account_ids"):
        for account_id in client["meta_ad_account_ids"]:
            try:
                result = middleware_client.get_meta_paid_urls(
                    account_id=account_id,
                    start_date="yesterday",
                    end_date="yesterday",
                )
                print(_ok(f"Meta  {account_id}  ({len(result)} ads yesterday)"))
            except Exception as e:
                print(_fail(f"Meta  {account_id}", str(e)))
                client_ok = False
    else:
        print(_skip("Meta"))

    # ── Slack (once, shared) ─ handled in main()
    status = f"{GREEN}PASS{RESET}" if client_ok else f"{RED}FAIL{RESET}"
    print(f"\n  Status: {status}")
    all_passed.append(client_ok)


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate API access for all clients")
    parser.add_argument("--client", help="Validate a single client by name")
    args = parser.parse_args()

    clients_path = Path(__file__).parent / "clients.json"
    with open(clients_path) as f:
        clients = json.load(f)

    if args.client:
        clients = [c for c in clients if c["name"].lower() == args.client.lower()]
        if not clients:
            print(f"Client '{args.client}' not found in clients.json")
            sys.exit(1)

    import config
    from connectors.middleware import MiddlewareClient
    from connectors.slack import ping as slack_ping

    # Middleware connectivity
    print("\n=== Pre-flight: API Connectivity Check ===")
    print(f"  Middleware: {config.MIDDLEWARE_BASE_URL or '(not set)'}")

    try:
        middleware = MiddlewareClient(base_url=config.require_env("MIDDLEWARE_BASE_URL"))
        mw_ok = middleware.ping()
        if mw_ok:
            print(_ok("Middleware health check"))
        else:
            print(_fail("Middleware", "/health returned non-200"))
    except Exception as e:
        print(_fail("Middleware", str(e)))
        print(f"\n{RED}Cannot continue — middleware URL is required.{RESET}")
        sys.exit(1)

    # Slack connectivity
    slack_ok = slack_ping()
    if slack_ok:
        print(_ok(f"Slack  #{config.SLACK_CHANNEL_ID}"))
    else:
        print(_fail("Slack", "auth.test failed — check SLACK_BOT_TOKEN"))

    # Per-client validation
    all_passed: list[bool] = []
    for client in clients:
        validate_client(client, middleware, all_passed)

    # Summary
    print(f"\n{'═' * 50}")
    passed = sum(all_passed)
    total = len(all_passed)
    if passed == total:
        print(f"{GREEN}All {total} client(s) passed validation.{RESET}")
        sys.exit(0)
    else:
        print(f"{RED}{total - passed}/{total} client(s) FAILED validation.{RESET}")
        print("Fix the issues above before running the monthly audit.")
        sys.exit(1)


if __name__ == "__main__":
    main()
