@echo off
echo Stopping Rift processes...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*rift*.py*' -or $_.Name -eq 'Rift.exe' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo Done. Rift stopped.
timeout /t 2 /nobreak >nul
