@echo off
REM Stop AI Gateway running in the background (Windows 10/11, no wmic)
echo ============================================================
echo   Stopping AI Gateway
echo ============================================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command "$procs = Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -like '*ai-gateway.py*' }; if ($procs) { foreach ($p in $procs) { Write-Host ('  Killing PID=' + $p.ProcessId); Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; Write-Host '  Gateway stopped successfully.' } else { Write-Host '  No gateway running.' }"

echo.
pause