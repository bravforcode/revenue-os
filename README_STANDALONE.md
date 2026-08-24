# Revenue OS — Standalone (C:\revenue_os)

แยกออกมาจาก \graxia/packages/revenue_os\ — E-commerce Ops Automation

## Stack
Python, FastAPI, Celery, Redis, PostgreSQL, Anthropic Claude, Resend

## Channels
Shopee / Lazada / TikTok Shop / Shopify / Amazon

## โครงสร้าง
ads/ affiliate/ agents/ api/ approvals/ celery/ channels/ core/ finance/ pricing/ services/ tests/

## Quick Start
`powershell
cd C:\revenue_os
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env  # แก้ค่า
alembic upgrade head
celery -A celery.celery_app worker --loglevel=info
uvicorn api.main:app --reload
pytest tests/ -v
`
## Origin
Source: \C:\Users\menum\graxia os\graxia\packages\revenue_os\ (345 files, 166 in counter)
Copied: 2026-08-25 01:10
