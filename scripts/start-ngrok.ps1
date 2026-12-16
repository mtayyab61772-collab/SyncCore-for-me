[Reading 27 lines from start (total: 27 lines, 0 remaining)]

﻿$ErrorActionPreference = "Stop"
$publicDomain = "radiance-ensnare-king.ngrok-free.dev"
$ngrok = Get-Command ngrok -ErrorAction SilentlyContinue
if (-not $ngrok) { throw "ngrok is not installed or not on PATH." }
try {
    $tunnels = Invoke-RestMethod -Uri "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 1
    $existing = $tunnels.tunnels | Where-Object { $_.public_url -eq "https://$publicDomain" -and $_.config.addr -match ":5173$" }
} catch { $existing = $null }
if (-not $existing) {
    $other = Get-Process ngrok -ErrorAction SilentlyContinue
    if ($other) {
        # Reuse a running ngrok agent only if it exposes the required frontend tunnel.
        throw "ngrok is already running but the required frontend tunnel is not registered. Close the old ngrok session, then run npm run dev again."
    }
    Start-Process -FilePath $ngrok.Source -ArgumentList @("http", "--domain=$publicDomain", "5173") -WindowStyle Hidden
}
$ready = $false
for ($i=0; $i -lt 20; $i++) {
    try {
        $tunnels = Invoke-RestMethod -Uri "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 2
        $match = $tunnels.tunnels | Where-Object { $_.public_url -eq "https://$publicDomain" -and $_.config.addr -match ":5173$" }
        if ($match) { $ready=$true; break }
    } catch { }
    Start-Sleep -Seconds 1
}
if (-not $ready) { throw "Could not verify ngrok https://$publicDomain -> localhost:5173. Check your reserved ngrok domain/account." }
Write-Host "SyncCore ngrok tunnel ready: https://$publicDomain" -ForegroundColor Green
