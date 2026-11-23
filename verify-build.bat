@echo off
REM ============================================================
REM   NetPro AI Gateway - Unified Build & Offline Verifier (Batch)
REM ============================================================
echo.

cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0verify-build.ps1" %*
exit /b %ERRORLEVEL%
