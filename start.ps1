# Start Revenue OS Standalone (uv-based; `python` is not on PATH on this machine)
Set-Location -LiteralPath "C:\revenue_os"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { Write-Error "uv not found: https://docs.astral.sh/uv/"; exit 1 }

uv sync --extra dev
if (-not (Test-Path ".env")) { Copy-Item .env.example .env; Write-Host "Created .env from example - review values" }

Write-Host "Done. Run:" -ForegroundColor Green
Write-Host "  docker compose up -d                                                    # PG16 + Redis7" -ForegroundColor Green
Write-Host "  uv run uvicorn api.main:app --reload                                    # API" -ForegroundColor Green
Write-Host "  cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app worker    # worker (from PARENT dir!)" -ForegroundColor Green
Write-Host "  cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app beat      # beat" -ForegroundColor Green
Write-Host "  uv run pytest tests/ -q                                                 # tests" -ForegroundColor Green
