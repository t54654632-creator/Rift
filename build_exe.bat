@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Rift v8.0 - Build Portable Windows EXE

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Creating .venv...
    py -3 -m venv .venv 2>nul || python -m venv .venv
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

set "WV_ARGS="
".venv\Scripts\python.exe" -c "import webview" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install pywebview >nul 2>&1
)
".venv\Scripts\python.exe" -c "import webview" >nul 2>&1
if not errorlevel 1 set "WV_ARGS=--collect-all webview --hidden-import webview"
".venv\Scripts\python.exe" -c "import clr, pythonnet, clr_loader" >nul 2>&1
if not errorlevel 1 set "WV_ARGS=%WV_ARGS% --hidden-import clr --collect-all pythonnet --collect-all clr_loader"

if exist "build" rmdir /s /q "build"
if exist "dist\Rift" rmdir /s /q "dist\Rift"

".venv\Scripts\python.exe" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --windowed ^
    --onedir ^
    --name "Rift" ^
    --icon "rift_icon.ico" ^
    --add-data "rift_icon.ico;." ^
    --add-data "web;web" ^
    --collect-all "requests" ^
    --collect-all "certifi" ^
    --collect-data "ytmusicapi" ^
    --collect-submodules "yt_dlp" ^
    --hidden-import "config" ^
    --hidden-import "logger" ^
    --hidden-import "db" ^
    --hidden-import "discord_rpc" ^
    --hidden-import "lyrics" ^
    --hidden-import "providers" ^
    --hidden-import "providers.yandex" ^
    --hidden-import "providers.soundcloud" ^
    --hidden-import "providers.youtube" ^
    --hidden-import "flask" ^
    --hidden-import "waitress" ^
    --hidden-import "requests" ^
    --hidden-import "urllib3" ^
    --hidden-import "charset_normalizer" ^
    --hidden-import "idna" ^
    --hidden-import "certifi" ^
    --hidden-import "ytmusicapi" ^
    --hidden-import "yt_dlp" ^
    --hidden-import "yandex_music" ^
    --hidden-import "tkinter" ^
    %WV_ARGS% ^
    rift_desktop.py

if errorlevel 1 (
    echo [ERROR] PyInstaller build failed!
    pause
    exit /b 1
)

for %%F in (ym_token.txt discord_rpc.json rift_library.db island_pos.json rift_icon.ico) do (
    if exist "%%F" copy /y "%%F" "dist\Rift\%%F" >nul
)

echo.
echo READY! Portable build: dist\Rift\Rift.exe
pause
