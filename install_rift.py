#!/usr/bin/env python3
"""
Rift v8.0 — Надёжный установщик полноценного приложения Windows (Rift.exe).
Без багов cmd.exe, без кракозябр, без самозавершения процесса и без молчаливого закрытия окна.
"""

import os
import shutil
import subprocess
import sys

# Для запуска десктопной версии из исходников на ПК требуется Python 3.14 или выше
if not getattr(sys, "frozen", False) and sys.version_info < (3, 14):
    print("[Rift] Внимание: для корректной работы ПК-версии нужен Python не ниже 3.14 (скачать: https://www.python.org/downloads/)")
import tempfile
import time
import traceback

APP_NAME = "Rift"
APP_DISPLAY_NAME = "Rift Music Player"
APP_VERSION = "8.1.6"
USER_DATA_FILES = (
    "ym_token.txt",
    "discord_rpc.json",
    "rift_library.db",
    "rift_library.db-wal",
    "rift_library.db-shm",
    "island_pos.json",
)


def setup_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def run_cmd(cmd: list[str], cwd: str, quiet: bool = False) -> int:
    if quiet:
        res = subprocess.run(
            cmd,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return res.returncode
    res = subprocess.run(cmd, cwd=cwd)
    return res.returncode


def check_module(py_exe: str, mod_name: str, cwd: str) -> bool:
    code = f"import {mod_name}"
    res = subprocess.run(
        [py_exe, "-c", code],
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


def stop_running_rift() -> None:
    """Останавливает старые процессы Rift.exe / rift.py / rift_desktop.py, НЕ трогая сам установщик."""
    if sys.platform != "win32":
        return
    my_pid = os.getpid()
    parent_pid = os.getppid()
    ps = (
        f"$skip = @({my_pid}, {parent_pid}); "
        "Get-CimInstance Win32_Process | "
        "Where-Object { "
        "  ($skip -notcontains $_.ProcessId) -and ("
        "    $_.Name -eq 'Rift.exe' -or "
        "    ($_.CommandLine -match '(^|[\\\\/\\s\"])rift(_desktop)?\\.py([\\s\"]|$)' -and $_.CommandLine -notlike '*install_rift.py*')"
        "  )"
        "} | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.4)


def create_shortcuts_and_uninstall(install_dir: str) -> bool:
    exe_path = os.path.join(install_dir, "Rift.exe")
    ico_path = os.path.join(install_dir, "rift_icon.ico")
    uninst_path = os.path.join(install_dir, "Uninstall_Rift.bat")

    uninst_bat = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        'powershell -NoProfile -Command "Get-Process -Name Rift -ErrorAction SilentlyContinue | Stop-Process -Force"\r\n'
        'del /f /q "%USERPROFILE%\\Desktop\\Rift.lnk" 2>nul\r\n'
        'del /f /q "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Rift.lnk" 2>nul\r\n'
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Rift" /f 2>nul\r\n'
        f'start "" /b cmd /c "timeout /t 2 /nobreak >nul & rmdir /s /q ""{install_dir}"""\r\n'
    )
    with open(uninst_path, "w", encoding="utf-8", newline="") as f:
        f.write(uninst_bat)

    def ps_esc(s: str) -> str:
        return s.replace("'", "''")

    ps_script = f"""$ErrorActionPreference = 'Stop'
$installDir = '{ps_esc(install_dir)}'
$exe = '{ps_esc(exe_path)}'
$ico = '{ps_esc(ico_path)}'
$uninst = '{ps_esc(uninst_path)}'

$ws = New-Object -ComObject WScript.Shell
$desk = [Environment]::GetFolderPath('Desktop')
$startMenu = Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs'

foreach ($dir in @($desk, $startMenu)) {{
    if (Test-Path $dir) {{
        $lnk = $ws.CreateShortcut((Join-Path $dir 'Rift.lnk'))
        $lnk.TargetPath = $exe
        $lnk.WorkingDirectory = $installDir
        if (Test-Path $ico) {{ $lnk.IconLocation = $ico }}
        $lnk.Description = 'Rift — Яндекс Музыка, SoundCloud и YouTube Music'
        $lnk.Save()
    }}
}}

$reg = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Rift'
New-Item -Path $reg -Force | Out-Null
Set-ItemProperty -Path $reg -Name 'DisplayName' -Value '{APP_DISPLAY_NAME}'
Set-ItemProperty -Path $reg -Name 'DisplayVersion' -Value '{APP_VERSION}'
Set-ItemProperty -Path $reg -Name 'Publisher' -Value '{APP_NAME}'
if (Test-Path $ico) {{ Set-ItemProperty -Path $reg -Name 'DisplayIcon' -Value $ico }}
Set-ItemProperty -Path $reg -Name 'InstallLocation' -Value $installDir
Set-ItemProperty -Path $reg -Name 'UninstallString' -Value ('"' + $uninst + '"')
"""
    fd, ps_path = tempfile.mkstemp(prefix="rift_setup_", suffix=".ps1")
    os.close(fd)
    try:
        with open(ps_path, "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(ps_script)
        rc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path]
        ).returncode
        return rc == 0
    finally:
        try:
            os.remove(ps_path)
        except OSError:
            pass


def main() -> int:
    setup_utf8_console()
    base_dir = os.path.dirname(os.path.abspath(__file__))
    py_exe = sys.executable

    print("==============================================================")
    print(f"  RIFT v{APP_VERSION} — СБОРКА И УСТАНОВКА ПРИЛОЖЕНИЯ WINDOWS (Rift.exe)")
    print("==============================================================")
    print()

    if not os.path.exists(os.path.join(base_dir, "rift_desktop.py")) or not os.path.exists(os.path.join(base_dir, "rift.py")):
        print("[ОШИБКА] Запусти установщик из папки с rift.py и rift_desktop.py!")
        return 1

    print("[1/5] Останавливаю старые процессы Rift...")
    stop_running_rift()

    print("[2/5] Проверяю и устанавливаю зависимости + PyInstaller...")
    req_file = os.path.join(base_dir, "requirements.txt")
    pip_args = [py_exe, "-m", "pip", "install"]
    if os.path.exists(req_file):
        pip_args += ["-r", req_file]
    else:
        pip_args += ["flask", "waitress", "requests", "certifi", "ytmusicapi", "yt-dlp", "yandex-music"]
    pip_args.append("pyinstaller")

    if run_cmd(pip_args, cwd=base_dir) != 0:
        print("\n[ОШИБКА] Не удалось установить зависимости через pip. Проверь интернет.")
        return 1

    wv_args: list[str] = []
    if not check_module(py_exe, "webview", base_dir):
        print("      Пробую установить pywebview (нативное окно WebView2)...")
        run_cmd([py_exe, "-m", "pip", "install", "pywebview"], cwd=base_dir, quiet=True)

    if check_module(py_exe, "webview", base_dir):
        wv_args += ["--collect-all", "webview", "--collect-submodules", "webview", "--hidden-import", "webview", "--hidden-import", "bottle", "--hidden-import", "proxy_tools", "--hidden-import", "typing_extensions", "--hidden-import", "cffi"]
        for opt_mod, flag in (("clr", "--hidden-import"), ("pythonnet", "--collect-all"), ("clr_loader", "--collect-all")):
            if check_module(py_exe, opt_mod, base_dir):
                wv_args += [flag, opt_mod]
        print("[OK] Нативный движок pywebview WebView2 подключён.")
    else:
        print("[INFO] pywebview не поддерживается этой версией Python — будет режим окна Edge/Chrome + Островок.")

    print("\n[3/5] Компилирую Rift.exe (1–2 минуты, подожди)...")
    for clean_dir in ("build", os.path.join("dist", "Rift")):
        full = os.path.join(base_dir, clean_dir)
        if os.path.exists(full):
            shutil.rmtree(full, ignore_errors=True)

    ico_src = os.path.join(base_dir, "rift_icon.ico")
    pyi_cmd = [
        py_exe, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name", "Rift",
        "--collect-all", "requests",
        "--collect-all", "certifi",
        "--collect-data", "ytmusicapi",
        "--collect-submodules", "yt_dlp",
        "--hidden-import", "flask",
        "--hidden-import", "waitress",
        "--hidden-import", "requests",
        "--hidden-import", "urllib3",
        "--hidden-import", "charset_normalizer",
        "--hidden-import", "idna",
        "--hidden-import", "certifi",
        "--hidden-import", "ytmusicapi",
        "--hidden-import", "yt_dlp",
        "--hidden-import", "yandex_music",
        "--hidden-import", "tkinter",
    ]
    web_src = os.path.join(base_dir, "web")
    if os.path.isdir(web_src):
        pyi_cmd += ["--add-data", f"{web_src};web"]
    if os.path.exists(ico_src):
        pyi_cmd += ["--icon", ico_src, "--add-data", f"{ico_src};."]
    for mod in (
        "config",
        "logger",
        "db",
        "discord_rpc",
        "lyrics",
        "providers",
        "providers.yandex",
        "providers.soundcloud",
        "providers.youtube",
    ):
        pyi_cmd += ["--hidden-import", mod]
    pyi_cmd += wv_args
    pyi_cmd.append(os.path.join(base_dir, "rift_desktop.py"))

    if run_cmd(pyi_cmd, cwd=base_dir) != 0:
        print("\n[ОШИБКА] PyInstaller завершился с ошибкой (смотри текст выше).")
        return 1

    dist_dir = os.path.join(base_dir, "dist", "Rift")
    built_exe = os.path.join(dist_dir, "Rift.exe")
    if not os.path.exists(built_exe):
        print(f"\n[ОШИБКА] Файл {built_exe} не найден после сборки.")
        return 1

    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    install_dir = os.path.join(local_app_data, "Rift")
    print(f"\n[4/5] Устанавливаю Rift.exe в {install_dir}...")

    backup_dir = tempfile.mkdtemp(prefix="rift_userdata_")
    try:
        for fname in USER_DATA_FILES:
            for src_root in (install_dir, base_dir):
                src = os.path.join(src_root, fname)
                dst = os.path.join(backup_dir, fname)
                if os.path.exists(src) and not os.path.exists(dst):
                    shutil.copy2(src, dst)

        if os.path.exists(install_dir):
            shutil.rmtree(install_dir, ignore_errors=True)
        shutil.copytree(dist_dir, install_dir, dirs_exist_ok=True)
        if os.path.exists(ico_src):
            shutil.copy2(ico_src, os.path.join(install_dir, "rift_icon.ico"))
        cfg_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<configuration><runtime><loadFromRemoteSources enabled="true"/></runtime></configuration>\n'
        )
        with open(os.path.join(install_dir, "Rift.exe.config"), "w", encoding="utf-8") as _cf:
            _cf.write(cfg_xml)

        for fname in USER_DATA_FILES:
            src = os.path.join(backup_dir, fname)
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(install_dir, fname))
    finally:
        shutil.rmtree(backup_dir, ignore_errors=True)

    print("[5/5] Создаю ярлыки (Рабочий стол + Пуск) и регистрирую в Windows...")
    ok_links = create_shortcuts_and_uninstall(install_dir)
    if not ok_links:
        print(f"[ВНИМАНИЕ] Ярлыки не создались автоматически, но приложение установлено в: {install_dir}")

    print()
    print("==============================================================")
    print(f"  ГОТОВО! Rift v{APP_VERSION} установлен как полноценное приложение!")
    print("  - Ярлык на Рабочем столе: Rift")
    print("  - В меню Пуск: Rift")
    print(f"  - Папка приложения: {install_dir}")
    print("  Можешь закрепить на панели задач и больше не трогать .bat!")
    print("==============================================================")
    print()

    try:
        os.startfile(os.path.join(install_dir, "Rift.exe"))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    rc = 1
    try:
        rc = main()
    except Exception:
        print("\n[КРИТИЧЕСКАЯ ОШИБКА]")
        traceback.print_exc()
        rc = 1
    print()
    try:
        input("Нажми Enter, чтобы закрыть это окно...")
    except EOFError:
        pass
    sys.exit(rc)
