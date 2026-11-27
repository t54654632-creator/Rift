@echo off
cd /d "%~dp0"
title Rift v6 + Cloudflare Tunnel

if not exist ".venv\.deps_ready_v6" (
    echo Run Rift_Desktop.bat once first to install dependencies!
    pause
    exit /b 1
)

where cloudflared >nul 2>&1
if errorlevel 1 (
    echo [!] cloudflared not found. Install in PowerShell:
    echo     winget install Cloudflare.cloudflared
    pause
    exit /b 1
)

echo Starting Rift server in background...
start "" /b ".venv\Scripts\pythonw.exe" rift.py
timeout /t 2 /nobreak >nul
echo Opening Cloudflare HTTPS tunnel...
cloudflared tunnel --url http://127.0.0.1:8000
