@echo off
REM Start NetPro AI Gateway Stack (Gateway + Frontend)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" start -Target all -GatewayEngine rust
pause
