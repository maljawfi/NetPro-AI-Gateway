@echo off
REM فحص ومراقبة حالة NetPro AI Gateway والواجهة
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\manage.ps1" status
pause
