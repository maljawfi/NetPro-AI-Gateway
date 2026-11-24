@echo off
REM Restart NetPro AI Gateway Stack (Gateway + Frontend)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" restart -Target all -GatewayEngine rust
pause
