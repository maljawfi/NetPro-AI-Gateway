@echo off
REM ============================================================
REM   NetPro AI Gateway - Windows Management Launcher
REM ============================================================
cd /d "%~dp0..\.."

if "%~1"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0manage.ps1" status
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0manage.ps1" %*
)
exit /b %ERRORLEVEL%
