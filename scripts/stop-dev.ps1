[Reading 9 lines from start (total: 9 lines, 0 remaining)]

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $projectRoot
try {
    docker compose down
}
finally {
    Pop-Location
}
