"""Конфигурация путей, лимитов, атомарной записи и сетевой сессии Rift."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

APP_NAME = "Rift"
APP_VERSION = "8.2.27-vpn"


def _is_writable_dir(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".rift_write_probe")
        with open(probe, "wb") as f:
            f.write(b"1")
        os.remove(probe)
        return True
    except OSError:
        return False


IS_ANDROID = os.environ.get("RIFT_PLATFORM", "").strip().lower() == "android"


def _resolve_dirs() -> tuple[str, str]:
    """Разделяет APP_DIR (шаблоны/статика, включая _MEIPASS) и DATA_DIR (БД, конфиги, логи)."""
    env_data_dir = os.environ.get("RIFT_DATA_DIR", "").strip()
    if env_data_dir:
        app_dir = os.path.dirname(os.path.abspath(__file__))
        os.makedirs(env_data_dir, exist_ok=True)
        return app_dir, env_data_dir

    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        app_dir = getattr(sys, "_MEIPASS", exe_dir)
        # Если рядом с Rift.exe (например, %LOCALAPPDATA%\Rift) можно писать — храним там;
        # если приложение в Program Files (read-only) — уводим данные в %LOCALAPPDATA%\Rift.
        if _is_writable_dir(exe_dir):
            data_dir = exe_dir
        else:
            local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            data_dir = os.path.join(local_app, APP_NAME)
            os.makedirs(data_dir, exist_ok=True)
        return app_dir, data_dir

    app_dir = os.path.dirname(os.path.abspath(__file__))
    return app_dir, app_dir


APP_DIR, DATA_DIR = _resolve_dirs()
BASE_DIR = DATA_DIR  # обратная совместимость с внешними скриптами

WEB_TEMPLATES_DIR = os.path.join(APP_DIR, "web", "templates")
WEB_STATIC_DIR = os.path.join(APP_DIR, "web", "static")

DB_PATH = os.path.join(DATA_DIR, "rift_library.db")
YM_TOKEN_FILE = os.path.join(DATA_DIR, "ym_token.txt")
DISCORD_RPC_FILE = os.path.join(DATA_DIR, "discord_rpc.json")
ISLAND_POS_FILE = os.path.join(DATA_DIR, "island_pos.json")
UI_SETTINGS_FILE = os.path.join(DATA_DIR, "ui_settings.json")
CUSTOM_THEME_FILE = os.path.join(DATA_DIR, "custom_theme.json")
WIFI_ACCOUNT_FILE = os.path.join(DATA_DIR, "wifi_account.json")
AUDIO_CACHE_DIR = os.path.join(DATA_DIR, "audio_cache")
OFFLINE_DIR = os.path.join(DATA_DIR, "offline_music")
OFFLINE_COVERS_DIR = os.path.join(OFFLINE_DIR, "_covers")
CUSTOM_MEDIA_DIR = os.path.join(DATA_DIR, "custom_media")
LOGS_DIR = os.path.join(DATA_DIR, "logs")

# Кэш и таймауты
STREAM_CACHE_TTL = 1800  # 30 минут
DATA_CACHE_TTL = 600     # 10 минут
AUDIO_DISK_CACHE_MAX_BYTES = 140 * 1024 * 1024  # 140 МБ лимит кэша на диске
AUDIO_MEM_CACHE_MAX_ITEMS = 2                   # в ОЗУ держим только текущий + следующий трек (остальное с диска)
AUDIO_PREFETCH_MAX_BYTES = 10 * 1024 * 1024     # до 10 МБ кэшируем трек целиком
HLS_AUDIO_CACHE_MAX_ITEMS = 2                   # не копим десятки треков в ОЗУ
HLS_AUDIO_MAX_BYTES = 14 * 1024 * 1024          # 14 МБ лимит на буферизацию одного трека

HTTP_TIMEOUT_FAST = (6, 10)    # (connect, read) для API и обложек
HTTP_TIMEOUT_STREAM = (10, 30) # (connect, read) для аудиопотоков

ALLOWED_IMAGE_HOST_SUFFIXES = (
    "googleusercontent.com",
    "ytimg.com",
    "ggpht.com",
    "yandex.net",
    "sndcdn.com",
    "soundcloud.com",
    "gstatic.com",
    "youtube.com",
    "hitmotop.com",
    "hitmo.net",
    "muzofond.fm",
    "muzofond.org",
    "mp3party.net",
)


def atomic_write_text(path: str, content: str, encoding: str = "utf-8") -> None:
    """Атомарно записывает текстовый файл через временный файл + os.replace()."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".rift_tmp_", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def atomic_write_json(path: str, data: Any) -> None:
    """Атомарно сохраняет JSON-конфиг без риска получить обрезанный файл при сбое питания."""
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text, encoding="utf-8")


def build_http_session() -> requests.Session:
    """Единая HTTP-сессия с пулом соединений и аккуратными ретраями на сетевые сбои."""
    session = requests.Session()
    retry = Retry(
        total=2,
        connect=2,
        read=1,
        backoff_factor=0.35,
        status_forcelist=(429, 502, 503, 504),
        allowed_methods=frozenset(["GET", "HEAD", "OPTIONS"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(pool_connections=12, pool_maxsize=24, max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/128.0.0.0 Safari/537.36"
            )
        }
    )
    return session


HTTP_SESSION = build_http_session()
