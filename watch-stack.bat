@echo off
REM Watchdog supervisor for NetPro AI Gateway Stack
echo Press Ctrl+C to stop monitoring.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" watch -Target all -GatewayEngine rust
pause
