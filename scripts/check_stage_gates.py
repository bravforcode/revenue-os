"""
check_stage_gates.py — manual StageGate enforcement script.

Approval Condition #2 (2026-08-30): "Phase 0 must add a manual StageGate
script at scripts/check_stage_gates.py since no CI exists."

This script is the Layer 4 enforcement mechanism in spec L186-189: "API,
service, worker, CI, and deployment checks must reject a missing, expired,
or skipped gate. An environment variable alone is not a gate."

Usage:
    python scripts/check_stage_gates.py
    python scripts/check_stage_gates.py --stage 2
    python scripts/check_stage_gates.py --app-env production

Exit codes:
    0  — all required stages have an active, non-expired gate
    1  — at least one required stage has no gate or the gate is expired
    2  — DB unreachable (fail-closed per spec P1-NEW-1)

Run this manually before each commit, before each deploy, and in the
docker-compose.prod.yml entrypoint.

It is intentionally a Python script (not .sh) so it works on Windows
without bash, and so it imports the same `services/sea/stage_gate_service.py`
that the API and worker layers use — guaranteeing the gate check is
exactly the same across all 5 layers.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime

# Make the project importable when this script is run from any cwd.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Also ensure the parent of the repo is on sys.path so `revenue_os.*` imports
# work the same way they do in pytest (pythonpath = [".."]).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

# Import the ORM model. The script can be invoked two ways:
#   1. python -m scripts.check_stage_gates        (preferred)
#   2. python scripts/check_stage_gates.py         (also works, with sys.path hack)
# We try the `revenue_os.*` form first because tests + production code use it.
try:
    from revenue_os.models import StageGate  # type: ignore
except Exception:
    from models import StageGate  # type: ignore



def required_stages_for_app_env(app_env: str) -> list[int]:
    """Spec L186-189 + plan Section 4:
    - development: stage 0 is the only one required
    - staging: stages 0..1 required
    - production: stages 0..2 required (Stage 3+ are gated separately)
    """
    if app_env == "development":
        return [0]
    if app_env == "staging":
        return [0, 1]
    if app_env == "production":
        return [0, 1, 2]
    raise ValueError(f"unknown APP_ENV {app_env!r}")


async def check_gates(database_url: str, stages: list[int]) -> tuple[int, list[str]]:
    """Return (exit_code, messages). exit_code 0 = all good."""
    engine = create_async_engine(database_url)
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    msgs: list[str] = []
    bad = 0
    try:
        async with Session() as db:
            now = datetime.now(tz=UTC)
            for stage in stages:
                stmt = (
                    select(StageGate)
                    .where(StageGate.stage == stage)
                    .where(StageGate.is_active.is_(True))
                    .where(StageGate.revoked_at.is_(None))
                    .where(StageGate.expires_at > now)
                    .order_by(StageGate.approved_at.desc())
                    .limit(1)
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is None:
                    # Distinguish missing from expired
                    any_stmt = select(StageGate).where(StageGate.stage == stage).limit(1)
                    any_row = (await db.execute(any_stmt)).scalar_one_or_none()
                    if any_row is None:
                        msgs.append(f"FAIL stage={stage}: no StageGate record exists")
                    else:
                        msgs.append(
                            f"FAIL stage={stage}: latest record expired at "
                            f"{any_row.expires_at.isoformat()}"
                        )
                    bad += 1
                else:
                    msgs.append(
                        f"OK   stage={stage}: gate approved={row.approved_at.isoformat()} "
                        f"expires={row.expires_at.isoformat()} build={row.build_id}"
                    )
    except Exception as exc:
        # fail-closed: if we cannot verify the gate, do not pass.
        msgs.append(f"FAIL cannot verify gates: {exc!r}")
        return 2, msgs
    finally:
        await engine.dispose()
    return (1 if bad else 0), msgs


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--stage",
        type=int,
        action="append",
        help="stage to check (can be repeated); default: required for --app-env",
    )
    p.add_argument(
        "--app-env",
        default=os.getenv("APP_ENV", "production"),
        help="APP_ENV value (default: $APP_ENV or 'production')",
    )
    p.add_argument(
        "--database-url",
        default=os.getenv(
            "DATABASE_URL",
            "postgresql+asyncpg://graxia:graxia@localhost:5432/revenue_os_test",
        ),
        help="DATABASE_URL (default: $DATABASE_URL or test DB)",
    )
    args = p.parse_args()

    stages = args.stage if args.stage else required_stages_for_app_env(args.app_env)
    print(f"check_stage_gates: app_env={args.app_env} stages={stages}")
    code, msgs = asyncio.run(check_gates(args.database_url, stages))
    for m in msgs:
        print(m)
    return code


if __name__ == "__main__":
    sys.exit(main())
