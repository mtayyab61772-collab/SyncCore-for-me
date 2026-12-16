[Reading 121 lines from start (total: 121 lines, 0 remaining)]

@echo off
setlocal EnableExtensions
title NEXAFAB SyncCore - One Click Launcher
cd /d "%~dp0"

echo.
echo  ==========================================
echo       NEXAFAB SYNCCORE - STARTUP
echo  ==========================================
echo.

set "ENV_FILE=%USERPROFILE%\.nexafab-synccore\.env"
set "FRONTEND_PORT=5174"

REM Keep the separate application already using port 5173 untouched.
REM SyncCore dashboard runs locally on 5174. This launcher does not start ngrok.

if not exist "%ENV_FILE%" (
    echo [ERROR] Required local configuration was not found:
    echo         %ENV_FILE%
    echo.
    echo Create/restore this file using your real credentials.
    echo Do NOT copy placeholder credentials from .env.example.
    echo Once restored, run this launcher again.
    pause
    exit /b 1
)

where docker >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Docker CLI is not installed or is not on PATH.
    pause
    exit /b 1
)

docker info >nul 2>&1
if errorlevel 1 (
    echo [INFO] Docker engine is not ready. Trying to open Docker Desktop...
    if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" (
        start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
    ) else (
        echo [ERROR] Docker Desktop was not found in the standard install folder.
        echo Start Docker Desktop manually, then run this file again.
        pause
        exit /b 1
    )

    echo [INFO] Waiting up to 120 seconds for Docker engine...
    for /L %%i in (1,1,60) do (
        docker info >nul 2>&1
        if not errorlevel 1 goto :docker_ready
        timeout /t 2 /nobreak >nul
    )
    echo [ERROR] Docker engine did not become ready within 120 seconds.
    echo Check Docker Desktop, then run this file again.
    pause
    exit /b 1
)

:docker_ready
echo [OK] Docker engine is ready.

REM Avoid accidentally binding SyncCore to the port used by another app.
powershell -NoProfile -Command "if (Get-NetTCPConnection -State Listen -LocalPort %FRONTEND_PORT% -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
    echo [ERROR] Port %FRONTEND_PORT% is already in use.
    echo Close the process using that port or ask to configure another port.
    pause
    exit /b 1
)

echo.
echo [INFO] Starting PostgreSQL, RabbitMQ, Redis, API and worker...
docker compose up -d --build
if errorlevel 1 (
    echo.
    echo [ERROR] Docker Compose failed. Review the Docker Desktop logs.
    pause
    exit /b 1
)

echo.
echo [INFO] Checking the SyncCore API health endpoint...
set "API_READY=0"
for /L %%i in (1,1,45) do (
    powershell -NoProfile -Command "try { Invoke-RestMethod -Uri 'http://127.0.0.1:8001/health' -TimeoutSec 2 ^| Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
    if not errorlevel 1 (
        set "API_READY=1"
        goto :api_checked
    )
    timeout /t 2 /nobreak >nul
)

:api_checked
if "%API_READY%"=="1" (
    echo [OK] API is responding at http://127.0.0.1:8001/health
) else (
    echo [WARNING] API did not become healthy within 90 seconds.
    echo The dashboard will still open; inspect Docker logs for the API error.
)

echo.
echo [INFO] Starting the SyncCore dashboard on port %FRONTEND_PORT%...
start "NEXAFAB SyncCore Dashboard" cmd /k "cd /d ""%~dp0frontend"" && npx vite --host 127.0.0.1 --port %FRONTEND_PORT% --strictPort"

timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:%FRONTEND_PORT%"

echo.
echo  ==========================================
echo   Startup sequence completed.
echo   Dashboard: http://127.0.0.1:%FRONTEND_PORT%
echo   API:       http://127.0.0.1:8001/health
echo   RabbitMQ:  http://127.0.0.1:15672
echo  ==========================================
echo.
echo Keep the dashboard terminal window open while using SyncCore.
echo This launcher leaves cross-system write protections unchanged.
echo The ngrok public tunnel is intentionally not started.
echo.
pause

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]