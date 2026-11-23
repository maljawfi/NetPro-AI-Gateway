@echo off
REM إعادة تشغيل شامل لمنظومة NetPro AI Gateway
echo ============================================================
echo   إعادة تشغيل NetPro AI Gateway Stack
echo ============================================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" restart -Target all -GatewayEngine rust
pause
