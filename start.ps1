# Start Revenue OS Standalone (uv-based; `python` is not on PATH on this machine)
Set-Location -LiteralPath "C:\revenue_os"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { Write-Error "uv not found: https://docs.astral.sh/uv/"; exit 1 }
if (-not (Test-Path ".venv")) { uv venv }
uv pip install -r requirements.txt
Write-Host "Done. Run:" -ForegroundColor Green
Write-Host "  celery -A celery.entrypoint:app worker --loglevel=info" -ForegroundColor Green
Write-Host "  celery -A celery.entrypoint:app beat --loglevel=info" -ForegroundColor Green
