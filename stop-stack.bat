@echo off
REM إيقاف شامل لمنظومة NetPro AI Gateway (المحرك والواجهة)
echo ============================================================
echo   إيقاف NetPro AI Gateway Stack
echo ============================================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" stop -Target all
pause
