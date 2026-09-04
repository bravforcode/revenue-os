#!/usr/bin/env bash
#
# scripts/provision_readonly_docker.sh — one-command DBA task to provision
# the revenue_os_readonly role, run from any machine with Docker.
#
# Requires: Docker, the production DB reachable from this Docker host
# (or `docker compose` running the same network), and the env vars
# PGHOST/PGPORT/PGUSER/PGDATABASE/READONLY_ROLE_PASSWORD.
#
# Behavior:
#   1. Run scripts/provision_readonly_role.sh in a postgres:16 container
#      against the same DATABASE_URL the app uses.
#   2. Run scripts/verify_readonly_role.sh in the same container.
#   3. Print the DATABASE_READONLY_URL env var the operator must add
#      to the production environment.
#
# Usage (from repo root, with .env populated):
#   uv run scripts/provision_readonly_docker.sh
#
# Or with explicit env:
#   PGHOST=db.example.com \
#   PGPORT=5432 \
#   PGUSER=admin \
#   PGDATABASE=revenue_os \
#   READONLY_ROLE_PASSWORD="$(openssl rand -hex 24)" \
#     uv run scripts/provision_readonly_docker.sh
#
# Idempotent: re-running is safe; the role password is reset each time
# (so a leaked secret can be rotated by re-running with a new password).

set -euo pipefail

# ── Load .env if present (best-effort, don't override caller-supplied) ──
if [ -f ".env" ] && [ -z "${PGHOST:-}" ]; then
  set -a
  # shellcheck disable=SC1091
  . .env
  set +a
fi

: "${PGHOST:?PGHOST is required (e.g. db.example.com or 'postgres' for docker compose)}"
: "${PGPORT:=5432}"
: "${PGUSER:?PGUSER is required (e.g. graxia)}"
: "${PGPASSWORD:?PGPASSWORD is required (admin password)}"
: "${PGDATABASE:?PGDATABASE is required (e.g. revenue_os)}"
: "${READONLY_ROLE_PASSWORD:?READONLY_ROLE_PASSWORD is required (use: openssl rand -hex 24)}"
: "${READONLY_ROLE_NAME:=revenue_os_readonly}"

# Use the official postgres:16 client image (matches docker-compose.yml).
PG_IMAGE="${PG_IMAGE:-postgres:16}"

echo "[provision_readonly_docker] Using ${PG_IMAGE} (PGHOST=${PGHOST}:${PGPORT} DB=${PGDATABASE})"
echo "[provision_readonly_docker] Provisioning role ${READONLY_ROLE_NAME}..."

# ── Run provision step ───────────────────────────────────────────────
docker run --rm \
  -e PGHOST="${PGHOST}" \
  -e PGPORT="${PGPORT}" \
  -e PGUSER="${PGUSER}" \
  -e PGPASSWORD="${PGPASSWORD}" \
  -e PGDATABASE="${PGDATABASE}" \
  -e READONLY_ROLE_PASSWORD="${READONLY_ROLE_PASSWORD}" \
  -e READONLY_ROLE_NAME="${READONLY_ROLE_NAME}" \
  -v "$(pwd)/scripts:/scripts:ro" \
  "${PG_IMAGE}" \
  bash /scripts/provision_readonly_role.sh

# ── Run verify step (the same role must be SELECT-only) ──────────────
echo
echo "[provision_readonly_docker] Verifying role is SELECT-only..."
docker run --rm \
  -e PGHOST="${PGHOST}" \
  -e PGPORT="${PGPORT}" \
  -e PGPASSWORD="${READONLY_ROLE_PASSWORD}" \
  -e PGUSER="${PGUSER}" \
  -e PGMIGRATION_PASSWORD="${PGPASSWORD}" \
  -e PGDATABASE="${PGDATABASE}" \
  -e READONLY_ROLE_NAME="${READONLY_ROLE_NAME}" \
  -v "$(pwd)/scripts:/scripts:ro" \
  "${PG_IMAGE}" \
  bash /scripts/verify_readonly_role.sh

# ── Print the connection string the operator must add to prod env ────
CONN_STR="postgresql+asyncpg://${READONLY_ROLE_NAME}:${READONLY_ROLE_PASSWORD}@${PGHOST}:${PGPORT}/${PGDATABASE}"

cat <<EOF

[provision_readonly_docker] DONE.

Set the following env var in your production environment
(then redeploy so the SEA API picks it up):

  export DATABASE_READONLY_URL='${CONN_STR}'

Confirm with:
  curl -fsS https://<your-api>/api/sea/reports/tiers | jq .tiers[].code
  (the tiers endpoint does NOT require auth, so this is a safe check)

EOF
