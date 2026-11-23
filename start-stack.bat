@echo off
REM التشغيل الشامل لمنظومة NetPro AI Gateway (الواجهة والمحرك معاً)
echo ============================================================
echo   تشغيل NetPro AI Gateway Stack (Gateway + Frontend)
echo ============================================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" start -Target all -GatewayEngine rust
pause
