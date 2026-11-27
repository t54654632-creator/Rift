@echo off
cd /d "%~dp0"
title Rift v6 - Update Dependencies

if not exist ".venv\Scripts\pip.exe" (
    echo Run Rift_Desktop.bat first to create .venv.
    pause
    exit /b 1
)

echo Updating all Rift v6 dependencies...
".venv\Scripts\pip.exe" install -U -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Update failed.
    pause
    exit /b 1
)
echo ok > ".venv\.deps_ready_v6"
echo Update complete!
pause
