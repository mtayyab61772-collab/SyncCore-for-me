[Reading 17 lines from start (total: 17 lines, 0 remaining)]

﻿$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$secretEnv = Join-Path $env:USERPROFILE ".nexafab-synccore\.env"
if (-not (Test-Path -LiteralPath $secretEnv)) {
    throw "Missing local environment file: $secretEnv. Copy .env.example there first."
}
Write-Host "Starting SyncCore infrastructure and API..." -ForegroundColor Cyan
Push-Location $projectRoot
try {
    docker compose --env-file $secretEnv up -d --build
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed to start." }
}
finally { Pop-Location }
Write-Host "Starting dashboard (ngrok launches automatically before Vite)..." -ForegroundColor Cyan
Push-Location (Join-Path $projectRoot "frontend")
try { npm run dev }
finally { Pop-Location }
