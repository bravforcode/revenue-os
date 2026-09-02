"""
tests/test_sea_db_readonly_provisioning.py — Phase 7+ CI guard.

OPT-IN: requires RUN_READONLY_PROVISIONING_TEST=1 + the Postgres env vars
to be set. Used in CI before a deploy with DATABASE_READONLY_URL set.

In dev, this test is skipped.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_verify_readonly_role_script_passes():
    """Run scripts/verify_readonly_role.sh against a real Postgres.

    Required env (all must be set):
      RUN_READONLY_PROVISIONING_TEST=1
      PGHOST, PGPORT, PGMIGRATION_PASSWORD, READONLY_ROLE_PASSWORD
    """
    if os.getenv("RUN_READONLY_PROVISIONING_TEST") != "1":
        pytest.skip(
            "RUN_READONLY_PROVISIONING_TEST != 1; "
            "set this in CI before deploy to enable the guard"
        )

    required = [
        "PGHOST", "PGPORT", "PGMIGRATION_PASSWORD",
        "READONLY_ROLE_PASSWORD", "READONLY_ROLE_NAME",
    ]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        pytest.skip(f"missing required env vars: {missing}")

    script = REPO_ROOT / "scripts" / "verify_readonly_role.sh"
    if not script.exists():
        pytest.fail(f"script not found: {script}")
    if not shutil.which("psql"):
        pytest.skip("psql not installed on this runner")

    result = subprocess.run(
        ["bash", str(script)],
        cwd=str(REPO_ROOT),
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        pytest.fail(
            f"verify_readonly_role.sh exited {result.returncode}\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )
    assert "OK: role is SELECT-only" in result.stdout
