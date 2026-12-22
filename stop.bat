@echo off
REM إيقاف كل شيء (البوابة + واجهة Next.js) بأمر واحد
echo ============================================================
echo   إيقاف NetPro AI Gateway بالكامل
echo ============================================================
echo.

echo [..] إيقاف البوابة (ai-gateway.py)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$procs = Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -like '*ai-gateway.py*' }; if ($procs) { foreach ($p in $procs) { Write-Host ('  تم إنهاء PID=' + $p.ProcessId); Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; Write-Host '  [OK] أُوقفت البوابة.' } else { Write-Host '  [i] البوابة غير مشغلة.' }"

echo [..] إيقاف واجهة Next.js (المنفذ 3000)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$conns = Get-NetTCPConnection -LocalPort 3000 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique; if ($conns) { foreach ($procId in $conns) { $p = Get-Process -Id $procId -ErrorAction SilentlyContinue; if ($p) { Write-Host ('  تم إنهاء ' + $p.ProcessName + ' PID=' + $procId); Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue } }; Write-Host '  [OK] أُوقفت الواجهة.' } else { Write-Host '  [i] الواجهة غير مشغلة.' }"

echo.
echo تم — لإعادة التشغيل: start.bat
echo.
pause
