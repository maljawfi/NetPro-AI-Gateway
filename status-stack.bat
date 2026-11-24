@echo off
REM Check status of NetPro AI Gateway and Next.js frontend
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" status
pause
