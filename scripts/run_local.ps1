# Runs the API at http://localhost:8010 (the web app's default API URL) against the local
# Docker Postgres, with local file storage. It never uses the RDS or S3 settings in .env:
# the variables below override .env for this process only.
#
# By default every AI provider is a mock. -RealProviders switches on the real ones (Claude
# for content, news and every language, FLUX via Replicate for images) using the keys in
# .env. Those calls cost money; the database and storage stay local either way.
#
# Usage, from the repo root:
#   powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1 -RealProviders

param([switch]$RealProviders)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$env:DATABASE_URL = "postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe"
$env:RDS_HOST = ""
$env:RDS_READ_HOST = ""
$env:RDS_CLUSTER_IDENTIFIER = ""
$env:RDS_IAM_AUTH = "false"
$env:STORAGE_PROVIDER = "local"
$env:PUBLIC_BASE_URL = "http://localhost:8010"
$env:PAYMENT_PROVIDER = "mock"
$env:SOCIAL_PROVIDER = "mock"
if ($RealProviders) {
    $env:CONTENT_PROVIDER = "anthropic"
    $env:IMAGE_PROVIDER = "replicate"
    $env:NEWS_PROVIDER = "claude"
    Write-Host "Real providers ON: Claude (content + news), FLUX via Replicate. These calls are billed." -ForegroundColor Yellow
} else {
    $env:CONTENT_PROVIDER = "mock"
    $env:IMAGE_PROVIDER = "mock"
    $env:NEWS_PROVIDER = "mock"
}

docker compose up -d --wait postgres
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload
