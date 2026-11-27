@echo off
cd /d "%~dp0"
title Rift v7.7 - Build Portable Windows EXE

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

if not exist ".venv\Scripts\python.exe" (
    if not defined PY_CMD (
        echo [ERROR] Python 3.10+ not found!
        pause
        exit /b 1
    )
    echo [0/4] Creating .venv...
    %PY_CMD% -m venv .venv
)

echo [1/4] Installing dependencies and PyInstaller...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies or PyInstaller.
    pause
    exit /b 1
)

echo [2/4] Checking pywebview...
set "WV_ARGS="
".venv\Scripts\python.exe" -c "import webview" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install pywebview >nul 2>&1
)
".venv\Scripts\python.exe" -c "import webview" >nul 2>&1
if not errorlevel 1 (
    set "WV_ARGS=--collect-all webview --hidden-import webview --hidden-import clr --collect-all pythonnet --collect-all clr_loader"
    echo [OK] pywebview available - bundling native WebView2 window.
) else (
    echo [INFO] pywebview unavailable - bundling Edge/Chrome App Window mode.
)

echo [3/4] Compiling dist\Rift\Rift.exe...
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
    --collect-all "requests" ^
    --collect-all "certifi" ^
    --collect-data "ytmusicapi" ^
    --collect-submodules "yt_dlp" ^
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

echo [4/4] Copying config and library files into dist\Rift...
for %%F in (ym_token.txt discord_rpc.json rift_library.db island_pos.json rift_icon.ico) do (
    if exist "%%F" copy /y "%%F" "dist\Rift\%%F" >nul
)

echo.
echo ====================================================
echo   READY! Portable app: dist\Rift\Rift.exe
echo   For full Windows install (Start Menu + Desktop),
echo   run Install_Rift_App.bat instead.
echo ====================================================
echo.
pause
