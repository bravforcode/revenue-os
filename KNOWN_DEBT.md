# Known Debt — Revenue OS

> Tracked before launch. Each item has a target date and owner.
> Checked items are resolved. Review weekly.

## Pre-Launch (must fix before deploy)

- [x] ~~Pin Python <3.14~~ — fixed 2026-08-31 (`pyproject.toml: requires-python = ">=3.11,<3.14"`)
- [x] ~~Add promptpay dependency~~ — fixed 2026-08-31 (`uv add promptpay`, 8 tests now pass)
- [ ] Set real Stripe keys in `.env` — target: pre-deploy
- [ ] Set `JWT_SECRET_KEY` to a 32+ byte random value — target: pre-deploy
- [ ] Set `CORS_ORIGINS` to production domain — target: pre-deploy

## Post-Launch Week 1

- [ ] Replace in-memory `_denylist_cache` with Redis SETEX — target: before 2nd worker
  - Current: per-process dict, 60s TTL
  - Required for: multi-worker deployment
- [ ] Add rate limit to `POST /cleanup-tokens` endpoint (1/hour per admin)
- [ ] Verify refresh token chain revocation with integration test

## Post-Launch Week 2

- [ ] Horizontal scale validation — test with 2+ uvicorn workers
- [ ] TokenRevocation table cleanup — daily GC task (Celery beat or cron)
- [ ] JWT key length: `dev-jwt-secret-CHANGE-IN-PRODUCTION` is <32 bytes
  - PyJWT warns: "InsecureKeyLengthWarning: HMAC key is 31 bytes"
  - Fix: generate 64-byte random secret for production

## Not Blocking

- [ ] Python 3.14 + asyncpg protocol cleanup bug (test-only, not production)
  - TestClient closes event loop while asyncpg connection is pending
  - Mitigated by Python pin <3.14
- [ ] 1 failing PKCE e2e test (`test_complete_pkce_flow_public_client`)
  - Same Python 3.14 issue. Manual curl test passes.
