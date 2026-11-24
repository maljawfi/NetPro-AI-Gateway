@echo off
REM Stop NetPro AI Gateway Stack (Gateway + Frontend)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" stop -Target all
pause
