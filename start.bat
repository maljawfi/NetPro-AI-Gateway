@echo off
setlocal EnableDelayedExpansion
REM ============================================================
REM   NetPro AI Gateway - one command to run everything
REM   Usage:    start.bat            (production mode)
REM             start.bat --dev      (dev mode for the frontend)
REM   Stop all: stop.bat
REM ============================================================
cd /d "%~dp0"

set "GW_HOST=127.0.0.1"
set "GW_PORT=8787"
set "FE_PORT=3000"
set "MODE=prod"
if /i "%~1"=="--dev" set "MODE=dev"

echo ============================================================
echo   NetPro AI Gateway - unified startup
echo ============================================================
echo.

REM ---- 1) find python ----
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py"
if not defined PY (
    echo [X] Python not found. Install it from https://python.org
    pause & exit /b 1
)

REM ---- 2) start the gateway if not already running ----
netstat -ano | findstr /R /C:":%GW_PORT% .*LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo [OK] Gateway already running on http://%GW_HOST%:%GW_PORT%
) else (
    echo [..] Starting gateway on http://%GW_HOST%:%GW_PORT% ...
    start "NetPro Gateway (Python)" /min %PY% ai-gateway.py --host %GW_HOST% --port %GW_PORT%
)

REM ---- 3) wait for gateway readiness ----
set /a WAITED=0
:wait_gw
powershell -NoProfile -Command "Start-Sleep -Milliseconds 1000" >nul 2>nul
%PY% -c "import urllib.request;urllib.request.urlopen('http://%GW_HOST%:%GW_PORT%/health',timeout=1)" >nul 2>nul
if errorlevel 1 (
    set /a WAITED+=1
    if !WAITED! LSS 15 goto wait_gw
    echo [!] Could not confirm gateway readiness after 15s - continuing anyway.
) else (
    echo [OK] Gateway is ready.
)

REM ---- 4) prepare the Next.js frontend ----
cd edge-frontend
if not exist node_modules (
    echo [..] Installing npm packages - first run...
    call npm install
    if errorlevel 1 (
        echo [X] npm install failed.
        pause & exit /b 1
    )
)

REM ---- 5) start the frontend ----
netstat -ano | findstr /R /C:":%FE_PORT% .*LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo [OK] Frontend already running on http://localhost:%FE_PORT%
) else if "%MODE%"=="dev" (
    echo [..] Starting frontend - dev mode - on http://localhost:%FE_PORT% ...
    start "NetPro Dashboard (dev)" /min cmd /c "npm run dev"
) else (
    if not exist .next\BUILD_ID (
        echo [..] Building production bundle - first run...
        call npm run build
        if errorlevel 1 (
            echo [X] Build failed - try: start.bat --dev
            pause & exit /b 1
        )
    )
    echo [..] Starting frontend on http://localhost:%FE_PORT% ...
    start "NetPro Dashboard" /min cmd /c "npm start"
)

REM ---- 6) open the browser ----
powershell -NoProfile -Command "Start-Sleep -Milliseconds 3000" >nul 2>nul
start "" http://localhost:%FE_PORT%

echo.
echo ============================================================
echo   Ready!
echo   Dashboard  : http://localhost:%FE_PORT%
echo   OpenAI API : http://%GW_HOST%:%GW_PORT%/v1
echo.
echo   To stop everything: stop.bat
echo ============================================================
echo.
echo The gateway and frontend run in minimized windows.
echo You can close this window at any time.
pause
