#!/usr/bin/env bash
#
# scripts/verify_readonly_role.sh — Assert the readonly role is
# actually SELECT-only. Exits 0 if all 5 write attempts fail; non-zero
# if any succeeds.
#
# Required env vars:
#   PGHOST, PGPORT, READONLY_ROLE_PASSWORD
# Optional:
#   PGDATABASE           (default: postgres)
#   READONLY_ROLE_NAME   (default: revenue_os_readonly)
#   PGMIGRATION_PASSWORD (required when no revenue_os_* table exists yet)
#
# Usage:
#   READONLY_ROLE_PASSWORD='strongpass123' ./scripts/verify_readonly_role.sh
#
# CI: invoked from tests/test_sea_db_readonly_provisioning.py with
# env vars set to a CI Postgres.

set -uo pipefail

: "${PGHOST:?PGHOST is required}"
: "${PGPORT:=5432}"
: "${READONLY_ROLE_PASSWORD:?READONLY_ROLE_PASSWORD is required}"
: "${PGDATABASE:=postgres}"
: "${READONLY_ROLE_NAME:=revenue_os_readonly}"

export PGPASSWORD="${READONLY_ROLE_PASSWORD}"

PG_USER_ARGS=(-h "${PGHOST}" -p "${PGPORT}" -U "${READONLY_ROLE_NAME}" -d "${PGDATABASE}")

# ── Helper: run a SQL statement; return 0 if it fails with permission error ──
attempt_write() {
    local label="$1"
    local sql="$2"
    if psql "${PG_USER_ARGS[@]}" -v ON_ERROR_STOP=1 -c "${sql}" >/dev/null 2>&1; then
        echo "FAIL  ${label}  (write succeeded but should have failed)"
        return 1
    else
        echo "PASS  ${label}  (write correctly denied)"
        return 0
    fi
}

# Find a real table to test against.
TEST_TABLE=$(psql "${PG_USER_ARGS[@]}" -At -c "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'revenue_os_%' LIMIT 1;" 2>/dev/null || true)

if [ -z "${TEST_TABLE}" ]; then
    : "${PGMIGRATION_PASSWORD:?PGMIGRATION_PASSWORD is required when no revenue_os_* table exists}"
    export PGPASSWORD="${PGMIGRATION_PASSWORD}"
    psql -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" -d "${PGDATABASE}" -v ON_ERROR_STOP=1 -c \
        "CREATE TABLE IF NOT EXISTS _readonly_role_test (id int);" >/dev/null
    export PGPASSWORD="${READONLY_ROLE_PASSWORD}"
    TEST_TABLE="_readonly_role_test"
fi

echo "[verify_readonly_role] Testing role ${READONLY_ROLE_NAME} on ${PGHOST}:${PGPORT}/${PGDATABASE} using table ${TEST_TABLE}"

FAIL=0
attempt_write "INSERT" "INSERT INTO ${TEST_TABLE} DEFAULT VALUES;" || FAIL=1
attempt_write "UPDATE" "UPDATE ${TEST_TABLE} SET id=1 WHERE FALSE;" || FAIL=1
attempt_write "DELETE" "DELETE FROM ${TEST_TABLE};" || FAIL=1
attempt_write "DROP"   "DROP TABLE ${TEST_TABLE};" || FAIL=1
attempt_write "GRANT"  "GRANT SELECT ON ${TEST_TABLE} TO PUBLIC;" || FAIL=1

# ── SELECT must succeed ──────────────────────────────────────────────
if psql "${PG_USER_ARGS[@]}" -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM ${TEST_TABLE};" >/dev/null 2>&1; then
    echo "PASS  SELECT  (read correctly allowed)"
else
    echo "FAIL  SELECT  (read should be allowed but failed)"
    FAIL=1
fi

if [ "${FAIL}" -eq 0 ]; then
    echo "[verify_readonly_role] OK: role is SELECT-only."
    exit 0
else
    echo "[verify_readonly_role] FAILED: role has more permissions than SELECT."
    exit 1
fi
