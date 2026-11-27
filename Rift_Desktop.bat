@echo off
cd /d "%~dp0"
title Rift v6 Desktop

set "PY_CMD="
where py >nul 2>&1
if not errorlevel 1 (
    py -3 --version >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    where python >nul 2>&1
    if not errorlevel 1 set "PY_CMD=python"
)

if not defined PY_CMD (
    echo [ERROR] Python 3.10+ not found!
    echo Download from https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment .venv...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -c "import flask, waitress, requests, certifi, ytmusicapi, yt_dlp" >nul 2>&1
if errorlevel 1 (
    echo [2/3] Installing core dependencies...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install core dependencies. Check your internet connection.
        pause
        exit /b 1
    )
    echo [3/3] Trying optional native window driver pywebview...
    ".venv\Scripts\python.exe" -m pip install pywebview >nul 2>&1
    if errorlevel 1 (
        echo [INFO] pywebview skipped on this Python version - Rift will use Edge/Chrome App Window mode.
    )
    echo ok > ".venv\.deps_ready_v6"
)

echo.
echo ====================================================
echo   RIFT v6 DESKTOP - Launching PC application...
echo ====================================================
echo.

".venv\Scripts\python.exe" rift_desktop.py
if errorlevel 1 pause
