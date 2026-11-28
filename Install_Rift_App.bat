@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Rift v8.0 - Installer

if exist ".venv\Scripts\python.exe" goto :run_py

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
    echo [ERROR] Python 3.10+ not found! Install Python from python.org and retry.
    pause
    exit /b 1
)

echo Creating .venv...
%PY_CMD% -m venv .venv
if errorlevel 1 (
    echo [ERROR] Failed to create .venv
    pause
    exit /b 1
)

:run_py
if not exist "install_rift.py" (
    echo [ERROR] install_rift.py not found in this folder!
    pause
    exit /b 1
)

".venv\Scripts\python.exe" install_rift.py
if errorlevel 1 pause
