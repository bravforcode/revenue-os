#!/usr/bin/env python3
"""scripts/setup_stripe.py — wire Stripe keys into the running stack.

Takes your Stripe secret key (+ optionally registers the webhook
endpoint via the Stripe API so you don't have to copy whsec_* by
hand), writes both into the env file the server actually loads
(C:\\revenue_os\\.env — api/main.py load_dotenv() resolves it from the
server cwd), restarts the backend, and verifies live money-in works by
creating a REAL Checkout Session through our own endpoint.

Usage (test mode — safe to try immediately):
  uv run --project C:\\revenue_os\\.worktrees\\revenue_os \\
    python scripts/setup_stripe.py --secret-key sk_test_...

Usage (auto-register webhook; needs a PUBLIC api base url):
  ... --secret-key sk_test_... --public-base-url https://api.example.com

Usage (LIVE real money — requires explicit confirmation):
  ... --secret-key sk_live_... --i-understand-live

What it does:
  1. Validates key formats (sk_test_/sk_live_ ; whsec_ 24+ chars).
  2. Backs up the env file to <env>.bak.<timestamp>.
  3. Writes STRIPE_SECRET_KEY (+ STRIPE_WEBHOOK_SECRET when known).
  4. Optionally creates the webhook endpoint in Stripe and stores the
     returned signing secret (no manual Dashboard copy-paste).
  5. Calls Stripe Balance.retrieve() with YOUR key (proves it works).
  6. Restarts the backend (unless --no-restart) and waits for /ready.
  7. Creates a REAL diagnostic checkout via POST /api/sea/payments/
     checkout and prints the payment URL (proves money-in end to end).

Secrets are NEVER printed in full (last-4 only). The backup lets you
roll back with one copy command (printed at the end).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

DEFAULT_ENV_FILE = r"C:\revenue_os\.env"
LAUNCHER = r"C:\Users\menum\AppData\Local\Temp\start_revenue_api.ps1"
SEA_WEBHOOK_PATH = "/api/sea/payments/stripe-webhook"
VERIFY_TENANT = "t-stripe-verify"


def mask(secret: str) -> str:
    s = (secret or "").strip()
    if len(s) <= 8:
        return "****"
    return f"{s[:7]}...{s[-4:]}"


def fail(msg: str) -> NoReturn:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(2)


def validate_secret_key(key: str, live_confirmed: bool) -> str:
    key = (key or "").strip()
    if key.startswith("sk_live_"):
        if not live_confirmed:
            fail("sk_live_* key requires --i-understand-live (real money moves)")
        if len(key) < 24:
            fail("sk_live_* key looks truncated")
        return key
    if key.startswith("sk_test_"):
        if len(key) < 24:
            fail("sk_test_* key looks truncated")
        return key
    if not key.startswith("sk_live_"):
        fail(f"STRIPE_SECRET_KEY must start with sk_test_ or sk_live_ (got: {mask(key)})")
    raise AssertionError("unreachable")


def validate_webhook_secret(secret: str) -> str:
    secret = (secret or "").strip()
    if not secret.startswith("whsec_") or len(secret) < 24:
        fail("STRIPE_WEBHOOK_SECRET must look like whsec_... (24+ chars)")
    return secret


def upsert_env_file(path: Path, updates: dict[str, str]) -> Path:
    """Update KEY=value lines in place (or append). Returns backup path."""
    ts = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"{path.name}.bak.{ts}")
    shutil.copy2(path, backup)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            out.append(line)
            continue
        k, _, _ = stripped.partition("=")
        if k.strip() in updates:
            seen.add(k.strip())
            out.append(f"{k.strip()}={updates[k.strip()]}\n")
        else:
            out.append(line)
    for k, v in updates.items():
        if k not in seen:
            out.append(f"{k}={v}\n")
    path.write_text("".join(out), encoding="utf-8")
    return backup


def stripe_client(secret_key: str):
    try:
        import stripe
    except ImportError:
        fail("the `stripe` package is not installed in this venv "
             "(uv pip install stripe) — cannot verify or register")
    stripe.api_key = secret_key
    return stripe


def register_webhook(stripe, public_base_url: str) -> str:
    """Create the SEA webhook endpoint in Stripe; return its secret.

    Looks for an existing endpoint with the same URL and reuses it (Stripe
    will not show the signing secret of an existing endpoint, so the
    caller must pass --webhook-secret in that case).
    """
    base = public_base_url.rstrip("/")
    if not base.startswith("https://"):
        fail("--public-base-url must be https:// (Stripe requirement)")
    url = base + SEA_WEBHOOK_PATH
    # Stripe SDK v15 returns a paged iterable of dicts from list(); the
    # .data attribute is the inner list.
    try:
        # SDK v15: list() returns a SearchResultV2-like object; the inner
        # list lives in .data. Iterate via .data (an explicit list) to
        # avoid the auto-pager's dict-like __getattr__ that raises KeyError
        # on .get(...).
        page = stripe.WebhookEndpoint.list(limit=100)
        existing = list(getattr(page, "data", []) or [])
    except Exception as exc:
        print(f"ERROR: failed to list existing webhooks: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    for ep in existing:
        # ep is a dict in SDK v15; never an object with .get().
        if not isinstance(ep, dict):
            continue
        ep_url = ep.get("url")
        if ep_url == url:
            print(f"webhook endpoint already exists in Stripe: {url}")
            print("NOTE: Stripe never re-shows an existing signing secret. "
                  "Pass it explicitly via --webhook-secret, or delete the "
                  "endpoint in the Dashboard first.")
            fail("cannot recover existing webhook secret automatically")
    try:
        ep = stripe.WebhookEndpoint.create(
            url=url,
            enabled_events=["checkout.session.completed"],
            description="Revenue OS SEA proof-to-profit (auto-registered by setup_stripe.py)",
        )
    except Exception as exc:
        print(f"ERROR: failed to create webhook endpoint: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    print(f"webhook endpoint created in Stripe: {url} (id={getattr(ep, 'id', '?')})")
    secret = getattr(ep, "secret", None)
    if not secret and isinstance(ep, dict):
        secret = ep.get("secret")
    if not secret:
        fail(f"webhook created but Stripe returned no signing secret: {ep!r}")
    return secret


def verify_key_with_stripe_api(stripe) -> None:
    bal = stripe.Balance.retrieve()
    # SDK v15 returns Stripe objects, not dicts. Use .to_dict() for safe
    # item access; for display we can also use attribute access.
    bal_d = bal.to_dict() if hasattr(bal, "to_dict") else bal
    avail = bal_d.get("available", []) if isinstance(bal_d, dict) else getattr(bal, "available", [])
    summary = ", ".join(
        f"{(b.get('amount', 0) if isinstance(b, dict) else getattr(b, 'amount', 0)) / 100:.2f} "
        f"{(b.get('currency', '') if isinstance(b, dict) else getattr(b, 'currency', '')).upper()}"
        for b in avail
    ) or "(empty balance — normal for a new account)"
    print(f"Stripe API OK with your key. Available balance: {summary}")


def restart_backend() -> None:
    """Kill :8000 holder(s) and relaunch via the launcher script."""
    ps = (
        "Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue | "
        "Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { "
        "Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }; "
        "Start-Sleep -Seconds 3"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False,
                   capture_output=True, timeout=60)
    subprocess.run(
        ["powershell", "-ExecutionPolicy", "Bypass", "-File", LAUNCHER],
        check=False, capture_output=True, timeout=60,
    )
    print("backend restart requested (launcher detached)")


def wait_ready(base: str, timeout: int = 90) -> dict:
    import urllib.request

    end = time.time() + timeout
    last = "no response yet"
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"{base}/ready", timeout=10) as r:
                body = json.load(r)
                if r.status == 200 and body.get("status") == "ready":
                    return body
                last = f"HTTP {r.status}: {body.get('status')}"
        except Exception as exc:  # noqa: BLE001 — keep polling
            last = str(exc)[:120]
        time.sleep(3)
    fail(f"backend not ready within {timeout}s (last: {last})")
    raise AssertionError("unreachable")


def create_real_checkout(base: str) -> dict:
    """Prove money-in end to end: real Checkout Session via our endpoint."""
    import urllib.request

    payload = json.dumps({
        "tier": "diagnostic",
        "tenant_id": VERIFY_TENANT,
        "channel": "shopify",
        "success_url": "https://app.graxia.ai/success",
        "cancel_url": "https://app.graxia.ai/cancel",
    }).encode()
    req = urllib.request.Request(
        f"{base}/api/sea/payments/checkout", data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.load(r)
    except Exception as exc:
        print(f"ERROR: checkout creation failed: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    assert body.get("url", "").startswith("https://checkout.stripe.com/"), body
    assert body.get("amount_minor") == 490000, body
    return body


def main() -> int:
    p = argparse.ArgumentParser(description="Wire Stripe keys into Revenue OS.")
    p.add_argument("--secret-key", required=True, help="sk_test_* or sk_live_*")
    p.add_argument("--webhook-secret", default="",
                   help="whsec_* (omit to keep existing, or use --public-base-url to auto-register)")
    p.add_argument("--public-base-url", default="",
                   help="https://<api> — auto-create the Stripe webhook endpoint")
    p.add_argument("--env-file", default=DEFAULT_ENV_FILE)
    p.add_argument("--i-understand-live", action="store_true",
                   help="required when using an sk_live_* key")
    p.add_argument("--no-restart", action="store_true",
                   help="write env only; do not restart the backend")
    p.add_argument("--no-verify", action="store_true",
                   help="skip live verification (not recommended)")
    p.add_argument("--api-base", default="http://127.0.0.1:8000",
                   help="local API base for verification")
    args = p.parse_args()

    key = validate_secret_key(args.secret_key, args.i_understand_live)
    mode = "LIVE" if key.startswith("sk_live_") else "TEST"
    print(f"mode: {mode} (key {mask(key)})")

    whsec = ""
    if args.webhook_secret:
        whsec = validate_webhook_secret(args.webhook_secret)
    elif args.public_base_url:
        stripe = stripe_client(key)
        verify_key_with_stripe_api(stripe)
        whsec = register_webhook(stripe, args.public_base_url)
        print(f"webhook secret obtained: {mask(whsec)}")

    env_path = Path(args.env_file)
    if not env_path.exists():
        fail(f"env file not found: {env_path}")
    updates = {"STRIPE_SECRET_KEY": key}
    if whsec:
        updates["STRIPE_WEBHOOK_SECRET"] = whsec
    backup = upsert_env_file(env_path, updates)
    print(f"env updated: {env_path} (backup: {backup})")
    print(f"  STRIPE_SECRET_KEY={mask(key)}")
    if whsec:
        print(f"  STRIPE_WEBHOOK_SECRET={mask(whsec)}")
    else:
        print("  STRIPE_WEBHOOK_SECRET unchanged (existing value kept)")

    if args.no_verify:
        print("skipping live verification (--no-verify)")
        return 0

    stripe = stripe_client(key)
    if not args.public_base_url:
        # Still prove the key itself works even without webhook setup.
        verify_key_with_stripe_api(stripe)

    if not args.no_restart:
        restart_backend()
        ready = wait_ready(args.api_base)
        checks = ready.get("checks", {})
        print(f"backend /ready: {ready.get('status')} "
              f"({sum(1 for c in checks.values() if c.get('status') == 'healthy')}/{len(checks)} healthy)")
    else:
        print("skipping restart (--no-restart); restart the API to pick up the keys")

    if not args.no_restart:
        co = create_real_checkout(args.api_base)
        print("REAL checkout session created through our endpoint:")
        print(f"  tier={co['tier']} amount={co['amount_minor']} {co['currency']}")
        print(f"  session={co['session_id']}")
        print(f"  PAY HERE: {co['url']}")
        if mode == "TEST":
            print("Pay with test card 4242 4242 4242 4242 (any expiry/CVC) — "
                  "no real money moves.")
        else:
            print("LIVE MODE: paying moves REAL money into your Stripe balance.")
        print("After payment, Stripe POSTs checkout.session.completed to "
              "/api/sea/payments/stripe-webhook (needs the public URL + "
              "webhook secret above) which credits quota + enqueues the "
              "diagnostic automatically.")
    print(f"rollback if needed: copy \"{backup}\" over \"{env_path}\" and restart.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
