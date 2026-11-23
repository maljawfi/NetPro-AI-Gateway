@echo off
REM وضع الحارس والمراقبة التلقائية للخدمات (Watchdog Supervisor)
echo ============================================================
echo   مراقبة وإعادة تشغيل ذاتية للخدمات (Watchdog)
echo ============================================================
echo اضغط Ctrl+C لإنهاء المراقبة
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" watch -Target all -GatewayEngine rust
pause
