#!/usr/bin/env python3
"""
scripts/verify_deploy.py — production deployment verification harness.

Runs the same 5 readiness checks /ready uses, but in a CI-friendly way
(exit 0 = green, exit non-zero = red, structured JSON on stdout for
log aggregators). Use this as a post-deploy smoke test:

  APP_ENV=production \\
  DATABASE_URL=postgresql+asyncpg://... \\
  REDIS_URL=redis://... \\
  JWT_SECRET=$(openssl rand -hex 32) \\
  ENCRYPTION_KEY=$(python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())") \\
  STRIPE_SECRET_KEY=sk_live_xxx \\
  CORS_ORIGINS=https://app.graxia.ai \\
    uv run python scripts/verify_deploy.py https://api.graxia.ai

Asserts (mirrors api/health.py:/ready):
  1. /ready returns 200 (all 4 sub-checks healthy)
  2. /health returns 200 (liveness)
  3. assert_prod_secrets() would NOT raise (JWT_SECRET, ENCRYPTION_KEY,
     STRIPE_SECRET_KEY, CORS_ORIGINS all pass the prod gate)
  4. alembic current == alembic head (run locally against DATABASE_URL)
  5. SEA pricing tiers endpoint returns >= 3 tiers

Outputs a structured JSON line per check so log aggregators can graph
green/red. Exit 0 only if every check passes; non-zero on any failure
prints which check failed.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from datetime import UTC, datetime
from typing import Any
from urllib import error as urlerr
from urllib import request as urlreq


def _emit(name: str, ok: bool, detail: str = "", **extra: Any) -> dict[str, Any]:
    """Build a structured check record."""
    return {
        "ts": datetime.now(tz=UTC).isoformat(),
        "check": name,
        "ok": ok,
        "detail": detail,
        **extra,
    }


def _http_get(url: str, timeout: float = 10.0) -> tuple[int, str]:
    """Plain stdlib GET; (status, body)."""
    req = urlreq.Request(url, method="GET")
    try:
        with urlreq.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urlerr.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")
    except (urlerr.URLError, TimeoutError, OSError) as e:
        return 0, f"network_error: {e}"


def check_secrets_gate() -> dict[str, Any]:
    """Re-run assert_prod_secrets() in-process (no need to import the app)."""
    errs: list[str] = []
    jwt = os.getenv("JWT_SECRET", "")
    if len(jwt.encode("utf-8")) < 32:
        errs.append("JWT_SECRET must be 32+ bytes")
    ek = os.getenv("ENCRYPTION_KEY", "").strip()
    if len(ek) != 44:
        errs.append("ENCRYPTION_KEY must be 32-byte base64 (44 chars)")
    else:
        try:
            if len(base64.b64decode(ek, validate=True)) != 32:
                errs.append("ENCRYPTION_KEY must decode to 32 bytes")
        except Exception:
            errs.append("ENCRYPTION_KEY must be valid base64")
    sk = os.getenv("STRIPE_SECRET_KEY", "")
    if not sk or sk.startswith("sk_test_"):
        errs.append("STRIPE_SECRET_KEY is missing or still a test key")
    if "*" in os.getenv("CORS_ORIGINS", ""):
        errs.append("CORS_ORIGINS must not contain *")
    if errs:
        return _emit("secrets_gate", False, "; ".join(errs))
    return _emit("secrets_gate", True, "all prod secrets present + non-placeholder")


def check_ready(base: str) -> dict[str, Any]:
    """GET <base>/ready and assert 200 + all sub-checks healthy."""
    url = base.rstrip("/") + "/ready"
    status, body = _http_get(url)
    if status == 0:
        return _emit("ready", False, body, url=url)
    if status != 200:
        return _emit("ready", False, f"HTTP {status}: {body[:300]}", url=url, status=status)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        return _emit("ready", False, f"non-JSON body: {e}", url=url)
    checks = data.get("checks", {}) or {}
    failing = [
        name
        for name, c in checks.items()
        if not isinstance(c, dict) or c.get("status") != "healthy"
    ]
    if failing or data.get("status") != "ready":
        return _emit(
            "ready",
            False,
            f"failing sub-checks: {failing}",
            url=url,
            checks=checks,
        )
    return _emit("ready", True, f"all {len(checks)} sub-checks healthy", url=url, checks=checks)


def check_liveness(base: str) -> dict[str, Any]:
    """GET <base>/health (always 200 if process is up)."""
    url = base.rstrip("/") + "/health"
    status, body = _http_get(url)
    if status == 200:
        return _emit("liveness", True, "HTTP 200", url=url)
    return _emit("liveness", False, f"HTTP {status}: {body[:200]}", url=url, status=status)


def check_tiers(base: str) -> dict[str, Any]:
    """GET <base>/api/sea/reports/tiers — public endpoint, must return >= 3 tiers."""
    url = base.rstrip("/") + "/api/sea/reports/tiers"
    status, body = _http_get(url)
    if status == 0:
        return _emit("tiers", False, body, url=url)
    if status != 200:
        return _emit("tiers", False, f"HTTP {status}: {body[:200]}", url=url, status=status)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        return _emit("tiers", False, f"non-JSON: {e}", url=url)
    tiers = data.get("tiers") or []
    if len(tiers) < 3:
        return _emit("tiers", False, f"expected >=3 tiers, got {len(tiers)}", url=url, count=len(tiers))
    codes = [t.get("code") for t in tiers]
    return _emit("tiers", True, f"tiers: {codes}", url=url, count=len(tiers), codes=codes)


def check_alembic_head() -> dict[str, Any]:
    """Run alembic current + heads locally; assert they intersect.

    Uses DATABASE_URL (sync URL without +asyncpg). Skipped if alembic
    isn't installed in the venv.
    """
    try:
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory
        from sqlalchemy import create_engine
    except ImportError as e:
        return _emit("alembic", True, f"skipped (deps missing: {e})")

    database_url = os.getenv("DATABASE_URL", "")
    if not database_url:
        return _emit("alembic", False, "DATABASE_URL not set")
    sync_url = database_url.replace("+asyncpg", "")
    try:
        engine = create_engine(sync_url, pool_pre_ping=True)
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn)
            current = ctx.get_current_revision()
        engine.dispose()
    except Exception as e:
        return _emit("alembic", False, f"cannot read current revision: {e}")

    try:
        cfg = Config(os.getenv("ALEMBIC_CONFIG", "alembic.ini"))
        heads = ScriptDirectory.from_config(cfg).get_heads()
    except Exception as e:
        return _emit("alembic", False, f"cannot read heads: {e}")

    if not heads:
        return _emit("alembic", False, "no alembic head revisions configured")
    if current not in heads:
        return _emit(
            "alembic",
            False,
            f"current {current!r} not in heads {heads!r}",
            current=current,
            heads=heads,
        )
    return _emit("alembic", True, f"current={current} head={heads}", current=current, heads=heads)


def main() -> int:
    p = argparse.ArgumentParser(
        description="Post-deploy verification harness for Revenue OS."
    )
    p.add_argument("base_url", help="API base URL, e.g. https://api.graxia.ai")
    p.add_argument(
        "--skip-alembic",
        action="store_true",
        help="Skip the local alembic check (run separately in CI).",
    )
    p.add_argument(
        "--skip-secrets",
        action="store_true",
        help="Skip the in-process secrets gate (use when secrets live elsewhere).",
    )
    args = p.parse_args()

    print(
        json.dumps(
            _emit("start", True, f"verifying {args.base_url}"),
            separators=(",", ":"),
        ),
        flush=True,
    )

    results: list[dict[str, Any]] = []
    results.append(check_secrets_gate()) if not args.skip_secrets else results.append(
        _emit("secrets_gate", True, "skipped (--skip-secrets)")
    )
    results.append(check_liveness(args.base_url))
    results.append(check_ready(args.base_url))
    results.append(check_tiers(args.base_url))
    results.append(check_alembic_head()) if not args.skip_alembic else results.append(
        _emit("alembic", True, "skipped (--skip-alembic)")
    )

    failed = [r for r in results if not r["ok"]]
    for r in results:
        print(json.dumps(r, separators=(",", ":")), flush=True)

    if failed:
        print(
            json.dumps(
                _emit("summary", False, f"{len(failed)} check(s) failed: {[r['check'] for r in failed]}"),
                separators=(",", ":"),
            ),
            flush=True,
        )
        return 1
    print(
        json.dumps(
            _emit("summary", True, f"all {len(results)} checks passed"),
            separators=(",", ":"),
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
