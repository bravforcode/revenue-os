# Revenue OS — Standalone (C:\revenue_os)

แยกออกมาจาก `graxia/packages/revenue_os` — E-commerce Ops Automation

## Stack
Python 3.11+ (uv), FastAPI, SQLAlchemy 2 async, Celery+Redis, PostgreSQL 16, Anthropic Claude, Resend

## Channels
Shopee / Lazada / TikTok Shop / Shopify / Amazon

## โครงสร้าง
ads/ affiliate/ agents/ api/ approvals/ worker/ channels/ core/ finance/ pricing/ services/ tests/ graxia/(shim) alembic/

## Quick Start
```powershell
cd C:\revenue_os
copy .env.example .env            # dev defaults match docker-compose.yml
docker compose up -d              # postgres:16 + redis:7
docker compose exec -T postgres psql -U graxia -d graxia_dev -c "CREATE DATABASE revenue_os_test;"  # once, for pytest
uv sync --extra dev

# API (18 paths + /health)
uv run uvicorn api.main:app --reload

# Celery worker/beat — MUST run from the PARENT dir (task modules need 4-level depth)
cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app worker --loglevel=info
cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app beat   --loglevel=info

# Tests (357 tests; needs PG+Redis up)
uv run pytest tests/ -q
```

## Origin
Source: `C:\Users\menum\graxia os\graxia\packages\revenue_os\` (345 files)
Copied: 2026-08-25 01:10 · Made runnable: 2026-08-25
