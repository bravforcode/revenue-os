#!/usr/bin/env bash
#
# scripts/provision_readonly_role.sh — Provision the revenue_os_readonly role
# in production Postgres (Layer 3 of the 3-layer defense per spec L266-269).
#
# Idempotent: safe to re-run.
#
# Required env vars:
#   PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE
#   READONLY_ROLE_PASSWORD  (the password for the new role; REQUIRED)
#
# Optional env vars:
#   READONLY_ROLE_NAME     (default: revenue_os_readonly)
#
# After this script completes, the operator MUST set:
#   export DATABASE_READONLY_URL=postgresql+asyncpg://${READONLY_ROLE_NAME}:${READONLY_ROLE_PASSWORD}@${PGHOST}:${PGPORT}/${PGDATABASE}
#
# Usage:
#   READONLY_ROLE_PASSWORD='strongpass123' ./scripts/provision_readonly_role.sh

set -euo pipefail

# ── Validate env ─────────────────────────────────────────────────────
: "${PGHOST:?PGHOST is required}"
: "${PGPORT:=5432}"
: "${PGUSER:?PGUSER is required}"
: "${PGPASSWORD:?PGPASSWORD is required}"
: "${PGDATABASE:?PGDATABASE is required}"
: "${READONLY_ROLE_PASSWORD:?READONLY_ROLE_PASSWORD is required}"
: "${READONLY_ROLE_NAME:=revenue_os_readonly}"

export PGPASSWORD="${PGPASSWORD}"

echo "[provision_readonly_role] Creating role ${READONLY_ROLE_NAME} on ${PGHOST}:${PGPORT}/${PGDATABASE}..."

# ── Idempotent CREATE ROLE + GRANT SELECT ───────────────────────────
# Postgres does not have CREATE ROLE IF NOT EXISTS, so we wrap in DO.
psql -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" -d "${PGDATABASE}" -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${READONLY_ROLE_NAME}') THEN
        CREATE ROLE ${READONLY_ROLE_NAME} LOGIN PASSWORD '${READONLY_ROLE_PASSWORD}';
    ELSE
        ALTER ROLE ${READONLY_ROLE_NAME} WITH LOGIN PASSWORD '${READONLY_ROLE_PASSWORD}';
    END IF;
END
\$\$;

-- Revoke all default privileges, then grant SELECT on existing tables.
REVOKE ALL ON DATABASE ${PGDATABASE} FROM ${READONLY_ROLE_NAME};
REVOKE ALL ON SCHEMA public FROM ${READONLY_ROLE_NAME};
GRANT USAGE ON SCHEMA public TO ${READONLY_ROLE_NAME};
GRANT SELECT ON ALL TABLES IN SCHEMA public TO ${READONLY_ROLE_NAME};
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO ${READONLY_ROLE_NAME};

-- For future tables created by the migration role, set defaults.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO ${READONLY_ROLE_NAME};
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON SEQUENCES TO ${READONLY_ROLE_NAME};
SQL

echo "[provision_readonly_role] Role ${READONLY_ROLE_NAME} provisioned with SELECT-only privileges."

# ── Print the connection string ─────────────────────────────────────
CONN_STR="postgresql+asyncpg://${READONLY_ROLE_NAME}:${READONLY_ROLE_PASSWORD}@${PGHOST}:${PGPORT}/${PGDATABASE}"
echo
echo "============================================================"
echo "  Set the following env var in your production environment:"
echo "  export DATABASE_READONLY_URL='${CONN_STR}'"
echo "============================================================"
echo
echo "[provision_readonly_role] Done."
