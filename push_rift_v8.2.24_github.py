#!/usr/bin/env python3
"""
Rift v8.2.24 — Скрипт для заливки на GitHub и запуска сборки (Windows EXE + Android APK).

Однострочник для PowerShell (в папке C:\claudecode):
git add .; git commit -m "Rift v8.2.24: instant SoundCloud start (direct progressive MP3 + streaming HLS)"; git push origin main; git tag -f v8.2.24; git push -f origin v8.2.24
"""

import os
import subprocess
import sys

COMMANDS = [
    ["git", "add", "."],
    ["git", "commit", "-m", "Rift v8.2.24: instant SoundCloud start (direct progressive MP3 + streaming HLS)"],
    ["git", "push", "origin", "main"],
    ["git", "tag", "-f", "v8.2.24"],
    ["git", "push", "-f", "origin", "v8.2.24"],
]


def main() -> None:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    print("=== Заливка Rift v8.2.24 на GitHub ===\n")
    for cmd in COMMANDS:
        print(">", " ".join(cmd))
        res = subprocess.run(cmd)
        if res.returncode != 0 and cmd[1] != "commit":
            print(f"Ошибка на команде: {' '.join(cmd)}")
            input("\nНажми Enter для выхода...")
            sys.exit(res.returncode)
    print("\n=== Готово! Проверь GitHub Actions для сборки EXE / APK ===")
    input("Нажми Enter для выхода...")


if __name__ == "__main__":
    main()
