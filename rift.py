#!/usr/bin/env python3
"""
Rift v7.7 — Музыкальный портал (ЯМ 320k + SoundCloud Fixed + YTM + Discord RPC)
Стек: Python 3.10+, Flask, SQLite, Range-стриминг (206 Partial Content), полная настройка Моей волны ЯМ.
"""

import gzip
import hashlib
import json
import os
import random
import re
import atexit
import socket
import sqlite3
import struct
import sys
import threading
import time
import urllib.parse
import uuid
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor

import requests
from requests.adapters import HTTPAdapter
import yt_dlp
from flask import Flask, Response, jsonify, request, stream_with_context
from ytmusicapi import YTMusic

try:
    from yandex_music import Client as YMClient
except ImportError:
    YMClient = None



app = Flask(__name__)


@app.after_request
def compress_json_and_html(resp: Response) -> Response:
    try:
        if (
            resp.status_code == 200
            and not resp.direct_passthrough
            and "gzip" in (request.headers.get("Accept-Encoding") or "").lower()
            and "Content-Encoding" not in resp.headers
        ):
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if ctype.startswith(("application/json", "text/html", "text/css", "application/javascript")):
                data = resp.get_data()
                if len(data) > 1024:
                    compressed = gzip.compress(data, compresslevel=5)
                    resp.set_data(compressed)
                    resp.headers["Content-Encoding"] = "gzip"
                    resp.headers["Content-Length"] = str(len(compressed))
                    resp.headers["Vary"] = "Accept-Encoding"
    except Exception:
        pass
    return resp


_desktop_theme_hook = None


def set_desktop_theme_hook(cb) -> None:
    global _desktop_theme_hook
    _desktop_theme_hook = cb


_desktop_window_hook = None


def set_desktop_window_hook(cb) -> None:
    global _desktop_window_hook
    _desktop_window_hook = cb


@app.route("/api/health")
def api_health():
    return jsonify({"ok": True, "version": "7.7"})


@app.route("/api/desktop/island/<action>", methods=["POST", "GET"])
def api_desktop_island(action: str):
    act = action.strip().lower()
    if act == "status":
        return jsonify({"ok": True, "visible": _island_visible_state["visible"], "supported": _desktop_island_hook is not None})
    if act not in ("toggle", "show", "hide"):
        return jsonify({"ok": False, "error": "invalid action"}), 400
    if _desktop_island_hook is not None:
        try:
            vis = _desktop_island_hook(act)
            if isinstance(vis, bool):
                _island_visible_state["visible"] = vis
            elif act == "show":
                _island_visible_state["visible"] = True
            elif act == "hide":
                _island_visible_state["visible"] = False
            else:
                _island_visible_state["visible"] = not _island_visible_state["visible"]
            return jsonify({"ok": True, "visible": _island_visible_state["visible"]})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": False, "error": "Запустите Rift как ПК-приложение (Rift_Desktop.bat / Rift.exe)"}), 404


@app.route("/api/player/state", methods=["GET", "POST"])
def api_player_state():
    global _player_state_version
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        with _state_cond:
            for k in ("id", "title", "artist", "album", "cover", "source", "playing", "current_time", "duration", "liked", "disliked", "rgb", "volume", "muted", "theme"):
                if k in data:
                    _player_live_state[k] = data[k]
            _player_state_version += 1
            _player_live_state["ver"] = _player_state_version
            _player_live_state["updated_at"] = time.time()
            snap_for_rpc = dict(_player_live_state)
            _state_cond.notify_all()
        notify_discord_rpc(snap_for_rpc)
        return jsonify({"ok": True, "ver": _player_state_version})

    since = int(request.args.get("since", -1) or -1)
    wait_s = min(12.0, max(0.0, float(request.args.get("wait", 0.0) or 0.0)))
    with _state_cond:
        if since >= 0 and wait_s > 0 and _player_state_version <= since:
            _state_cond.wait(timeout=wait_s)
        snap = dict(_player_live_state)
    if snap.get("playing") and snap.get("updated_at"):
        elapsed = max(0.0, time.time() - float(snap["updated_at"]))
        cur = float(snap.get("current_time") or 0.0) + elapsed
        dur = float(snap.get("duration") or 0.0)
        if dur > 0:
            cur = min(cur, dur)
        snap["current_time"] = round(cur, 2)
    return jsonify(snap)


@app.route("/api/player/command", methods=["POST"])
def api_player_command():
    data = request.get_json(silent=True) or {}
    cmd = str(data.get("cmd") or "").strip().lower()
    if cmd not in ("toggle", "next", "prev", "like", "dislike", "focus", "seek", "volume", "mute"):
        return jsonify({"ok": False}), 400
    if cmd == "focus" and _desktop_window_hook is not None:
        try:
            _desktop_window_hook("focus")
        except Exception:
            pass
        return jsonify({"ok": True})
    payload = {"cmd": cmd}
    if "value" in data:
        payload["value"] = data["value"]
    with _cmd_cond:
        _player_cmd_queue.append(payload)
        _cmd_cond.notify_all()
    return jsonify({"ok": True})


@app.route("/api/player/commands")
def api_player_commands():
    wait_s = min(15.0, max(0.0, float(request.args.get("wait", 0.0) or 0.0)))
    cmds = []
    with _cmd_cond:
        if not _player_cmd_queue and wait_s > 0:
            _cmd_cond.wait(timeout=wait_s)
        while _player_cmd_queue:
            cmds.append(_player_cmd_queue.popleft())
    return jsonify({"commands": cmds})


@app.route("/api/desktop/theme", methods=["POST"])
def api_desktop_theme():
    global _player_state_version
    data = request.get_json(silent=True) or {}
    theme = "dark" if str(data.get("theme") or "oled").strip().lower() == "dark" else "oled"
    with _state_cond:
        if _player_live_state.get("theme") != theme:
            _player_live_state["theme"] = theme
            _player_state_version += 1
            _player_live_state["ver"] = _player_state_version
            _state_cond.notify_all()
    if _desktop_theme_hook is not None:
        try:
            _desktop_theme_hook(theme)
        except Exception:
            pass
    return jsonify({"ok": True, "theme": theme})


@app.route("/api/desktop/window/<action>", methods=["POST"])
def api_desktop_window(action: str):
    act = action.strip().lower()
    if act not in ("minimize", "maximize", "close"):
        return jsonify({"ok": False, "error": "invalid action"}), 400
    if _desktop_window_hook is not None:
        try:
            _desktop_window_hook(act)
            return jsonify({"ok": True, "action": act})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": False, "error": "not running in desktop window"}), 404

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "rift_library.db")
YM_TOKEN_FILE = os.path.join(BASE_DIR, "ym_token.txt")
DISCORD_RPC_FILE = os.path.join(BASE_DIR, "discord_rpc.json")


STREAM_CACHE_TTL = 1800  # 30 минут
DATA_CACHE_TTL = 600   # 10 минут
AUDIO_CACHE_DIR = os.path.join(BASE_DIR, "audio_cache")
AUDIO_DISK_CACHE_MAX_BYTES = 220 * 1024 * 1024  # 220 МБ кэш треков на диске
AUDIO_MEM_CACHE_MAX_ITEMS = 12
AUDIO_PREFETCH_MAX_BYTES = 16 * 1024 * 1024     # до 16 МБ кэшируем трек целиком

ALLOWED_IMAGE_HOST_SUFFIXES = (
    "googleusercontent.com",
    "ytimg.com",
    "ggpht.com",
    "yandex.net",
    "sndcdn.com",
    "soundcloud.com",
)

_cache_lock = threading.Lock()
_stream_cache: dict[str, tuple[dict, float]] = {}
_data_cache: dict[str, tuple[object, float]] = {}
_hls_audio_cache: OrderedDict[str, tuple[bytes, str, float]] = OrderedDict()
_hls_track_locks: dict[str, threading.Lock] = {}
HLS_AUDIO_CACHE_MAX_ITEMS = 12
HLS_AUDIO_MAX_BYTES = 25 * 1024 * 1024  # 25 МБ лимит на буферизацию одного трека
_audio_disk_lock = threading.Lock()
_audio_prefetch_inflight: set[str] = set()

# Live Dynamic Island state & command bridge (event-driven long-polling -> ~0% idle CPU)
_island_lock = threading.Lock()
_state_cond = threading.Condition(_island_lock)
_cmd_cond = threading.Condition(_island_lock)
_desktop_island_hook = None
_island_visible_state = {"visible": True}
_player_state_version = 0
_player_live_state: dict = {
    "ver": 0,
    "id": "",
    "title": "Портал Rift готов",
    "artist": "Выберите трек или Волну",
    "album": "",
    "cover": "",
    "source": "ytm",
    "playing": False,
    "current_time": 0.0,
    "duration": 0.0,
    "liked": False,
    "disliked": False,
    "rgb": "0, 245, 212",
    "volume": 0.9,
    "muted": False,
    "theme": "oled",
    "updated_at": 0.0,
}
_player_cmd_queue: deque = deque(maxlen=40)


def set_desktop_island_hook(cb) -> None:
    global _desktop_island_hook
    _desktop_island_hook = cb


# ==============================================================================
# BUILT-IN DISCORD RICH PRESENCE (ZERO-DEPENDENCY LOCAL IPC PIPE: LISTENING)
# ==============================================================================


class DiscordRPCManager:
    """Нативный клиент Discord IPC (\\.\pipe\discord-ipc-0..9 / Unix socket) без внешних библиотек."""

    def __init__(self, config_path: str):
        self.config_path = config_path
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._pipe = None
        self._is_socket = False
        self._connected = False
        self._connected_client_id = ""
        self._last_error = ""
        self._last_connect_try = 0.0
        self._last_pushed_sig = None
        self._latest_snap: dict | None = None
        self._running = True

        self.enabled = False
        self.client_id = ""
        self.display_mode = "app"  # "app" -> Слушает Rift, "artist" -> Слушает <Артист>, "track" -> Слушает <Трек>
        self._load_config()

        self._thread = threading.Thread(target=self._worker_loop, name="rift-discord-rpc", daemon=True)
        self._thread.start()

    def _load_config(self) -> None:
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                self.enabled = bool(d.get("enabled", False))
                self.client_id = re.sub(r"\D+", "", str(d.get("client_id") or ""))
                dm = str(d.get("display_mode") or "app").strip().lower()
                self.display_mode = dm if dm in ("app", "artist", "track") else "app"
        except Exception:
            pass

    def _save_config(self) -> None:
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "enabled": self.enabled,
                        "client_id": self.client_id,
                        "display_mode": self.display_mode,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception:
            pass

    def get_status(self) -> dict:
        with self._lock:
            return {
                "enabled": self.enabled,
                "client_id": self.client_id,
                "client_id_set": bool(self.client_id),
                "display_mode": self.display_mode,
                "connected": self._connected,
                "error": self._last_error,
            }

    def configure(self, enabled=None, client_id=None, display_mode=None) -> dict:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if client_id is not None:
                self.client_id = re.sub(r"\D+", "", str(client_id).strip())
            if display_mode is not None:
                dm = str(display_mode).strip().lower()
                if dm in ("app", "artist", "track"):
                    self.display_mode = dm
            self._save_config()
            self._last_pushed_sig = None
            self._last_connect_try = 0.0
            if not self.enabled:
                self._last_error = ""
            elif not self.client_id:
                self._last_error = "Укажите Discord Application ID"
            else:
                self._last_error = ""
            self._wake.set()
        return self.get_status()

    def notify(self, snap: dict) -> None:
        with self._lock:
            self._latest_snap = dict(snap)
            if self.enabled and self.client_id:
                self._wake.set()

    def shutdown(self) -> None:
        self._running = False
        self._wake.set()
        try:
            if self._connected:
                self._send_clear()
        except Exception:
            pass
        self._close_pipe()

    def _close_pipe(self) -> None:
        p = self._pipe
        self._pipe = None
        self._connected = False
        self._connected_client_id = ""
        self._last_pushed_sig = None
        if p is not None:
            try:
                p.close()
            except Exception:
                pass

    def _write_exact(self, data: bytes) -> None:
        if self._pipe is None:
            raise OSError("IPC pipe is closed")
        if self._is_socket:
            self._pipe.sendall(data)
        else:
            self._pipe.write(data)
            self._pipe.flush()

    def _read_exact(self, size: int) -> bytes:
        if self._pipe is None:
            raise OSError("IPC pipe is closed")
        buf = bytearray()
        while len(buf) < size:
            chunk = self._pipe.recv(size - len(buf)) if self._is_socket else self._pipe.read(size - len(buf))
            if not chunk:
                raise EOFError("Discord IPC disconnected")
            buf.extend(chunk)
        return bytes(buf)

    def _send_frame(self, opcode: int, payload: dict) -> dict | None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        header = struct.pack("<II", opcode, len(raw))
        self._write_exact(header + raw)
        # Вычитываем ответ Discord, чтобы буфер IPC-канала никогда не переполнялся
        resp_hdr = self._read_exact(8)
        _op, length = struct.unpack("<II", resp_hdr)
        if 0 < length <= 65536:
            body = self._read_exact(length)
            try:
                return json.loads(body.decode("utf-8", errors="ignore"))
            except Exception:
                return None
        return None

    def _open_pipe(self) -> bool:
        if sys.platform == "win32":
            for i in range(10):
                pipe_path = rf"\\.\pipe\discord-ipc-{i}"
                try:
                    self._pipe = open(pipe_path, "r+b", buffering=0)
                    self._is_socket = False
                    return True
                except OSError:
                    continue
            return False

        # Linux / macOS Unix domain sockets
        base_dirs = [
            os.environ.get("XDG_RUNTIME_DIR"),
            os.environ.get("TMPDIR"),
            os.environ.get("TMP"),
            os.environ.get("TEMP"),
            "/tmp",
        ]
        for base in base_dirs:
            if not base:
                continue
            for sub in ("", "app/com.discordapp.Discord", "snap.discord"):
                for i in range(10):
                    sock_path = os.path.join(base, sub, f"discord-ipc-{i}") if sub else os.path.join(base, f"discord-ipc-{i}")
                    if not os.path.exists(sock_path):
                        continue
                    try:
                        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        s.settimeout(3.0)
                        s.connect(sock_path)
                        self._pipe = s
                        self._is_socket = True
                        return True
                    except OSError:
                        try:
                            s.close()
                        except Exception:
                            pass
        return False

    def _ensure_connected(self, cid: str) -> bool:
        if self._connected and self._connected_client_id == cid and self._pipe is not None:
            return True
        if self._pipe is not None:
            self._close_pipe()
        now = time.time()
        if now - self._last_connect_try < 8.0:
            return False
        self._last_connect_try = now

        if not self._open_pipe():
            with self._lock:
                self._last_error = "Discord не запущен на ПК"
            return False
        try:
            resp = self._send_frame(0, {"v": 1, "client_id": cid})
            if isinstance(resp, dict) and resp.get("evt") == "ERROR":
                msg = (resp.get("data") or {}).get("message") or "Неверный Application ID"
                self._close_pipe()
                with self._lock:
                    self._last_error = str(msg)
                return False
            self._connected = True
            self._connected_client_id = cid
            with self._lock:
                self._last_error = ""
            return True
        except Exception as exc:
            self._close_pipe()
            with self._lock:
                self._last_error = f"Ошибка Discord IPC: {exc}"
            return False

    def _send_clear(self) -> None:
        if not self._connected:
            return
        self._send_frame(
            1,
            {
                "cmd": "SET_ACTIVITY",
                "args": {"pid": os.getpid(), "activity": None},
                "nonce": str(uuid.uuid4()),
            },
        )

    @staticmethod
    def _clamp_field(text: str, fallback: str = "Rift") -> str:
        s = str(text or "").strip()
        if not s:
            s = fallback
        if len(s) < 2:
            s = s + " "
        return s[:128]

    def _build_activity(self, snap: dict, display_mode: str) -> tuple[dict | None, tuple]:
        if not snap or not snap.get("playing") or not snap.get("id"):
            return None, ("idle",)

        title = self._clamp_field(snap.get("title") or "Rift")
        artist = self._clamp_field(snap.get("artist") or "Rift")
        album = str(snap.get("album") or "").strip()
        src = str(snap.get("source") or "ytm")
        src_label = (
            "Яндекс Музыка · 320k"
            if src == "ym"
            else ("SoundCloud" if src == "sc" else "YouTube Music")
        )
        large_text = self._clamp_field(
            album if (album and album not in ("SoundCloud", "YouTube Music")) else f"Rift · {src_label}",
            "Rift Music Player",
        )
        cover = str(snap.get("cover") or "").strip()
        large_image = cover if (cover.startswith(("http://", "https://")) and len(cover) <= 256) else "rift_logo"

        now = time.time()
        updated_at = float(snap.get("updated_at") or now)
        elapsed = max(0.0, now - updated_at)
        cur = max(0.0, float(snap.get("current_time") or 0.0) + elapsed)
        dur = float(snap.get("duration") or 0.0)
        if dur > 0:
            cur = min(cur, dur)
        start_ts = int(now - cur)
        timestamps = {"start": start_ts}
        if dur >= 2.0:
            timestamps["end"] = int(start_ts + dur)

        disp_map = {"app": 0, "artist": 1, "track": 2}
        activity = {
            "type": 2,  # Listening
            "status_display_type": disp_map.get(display_mode, 0),
            "details": title,
            "state": artist,
            "timestamps": timestamps,
            "assets": {
                "large_image": large_image,
                "large_text": large_text,
            },
        }
        # Квантуем start_ts до 2 секунд, чтобы мелкий джиттер не слал лишние кадры, но seek срабатывал мгновенно
        sig = ("playing", str(snap.get("id")), title, artist, large_image, start_ts // 2, int(dur), display_mode)
        return activity, sig

    def _worker_loop(self) -> None:
        while self._running:
            self._wake.wait(timeout=12.0)
            self._wake.clear()
            if not self._running:
                break

            with self._lock:
                enabled = self.enabled
                cid = self.client_id
                dm = self.display_mode
                snap = dict(self._latest_snap) if self._latest_snap else None

            if not enabled or not cid:
                if self._connected:
                    try:
                        self._send_clear()
                    except Exception:
                        pass
                    self._close_pipe()
                continue

            if not self._ensure_connected(cid):
                continue

            activity, sig = self._build_activity(snap or {}, dm)
            if sig == self._last_pushed_sig:
                continue

            try:
                if activity is None:
                    self._send_clear()
                else:
                    self._send_frame(
                        1,
                        {
                            "cmd": "SET_ACTIVITY",
                            "args": {"pid": os.getpid(), "activity": activity},
                            "nonce": str(uuid.uuid4()),
                        },
                    )
                self._last_pushed_sig = sig
            except Exception as exc:
                self._close_pipe()
                with self._lock:
                    self._last_error = f"Переподключение к Discord ({exc})"


_discord_rpc = DiscordRPCManager(DISCORD_RPC_FILE)
atexit.register(_discord_rpc.shutdown)


def notify_discord_rpc(snap: dict) -> None:
    try:
        _discord_rpc.notify(snap)
    except Exception:
        pass


def shutdown_discord_rpc() -> None:
    try:
        _discord_rpc.shutdown()
    except Exception:
        pass


_ytm_lock = threading.Lock()
_ytm_instance: YTMusic | None = None

_ym_lock = threading.Lock()
_ym_instance = None
_ym_error: str | None = None



_prefetch_pool = ThreadPoolExecutor(max_workers=3)
_search_pool = ThreadPoolExecutor(max_workers=4)

HTTP_SESSION = requests.Session()
_http_adapter = HTTPAdapter(pool_connections=32, pool_maxsize=64, max_retries=1)
HTTP_SESSION.mount("http://", _http_adapter)
HTTP_SESSION.mount("https://", _http_adapter)
HTTP_SESSION.headers.update(
    {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        )
    }
)


# ==============================================================================
# DATABASE (SQLite)
# ==============================================================================


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def init_db() -> None:
    with get_db() as conn:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA cache_size = -16000")
        except Exception:
            pass
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tracks (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL DEFAULT 'ytm',
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT DEFAULT '',
                duration INTEGER DEFAULT 0,
                cover TEXT DEFAULT '',
                webpage_url TEXT DEFAULT '',
                artist_id TEXT DEFAULT '',
                album_id TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS likes (
                track_id TEXT PRIMARY KEY,
                added_at REAL NOT NULL,
                FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS dislikes (
                track_id TEXT PRIMARY KEY,
                added_at REAL NOT NULL,
                FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS playlist_tracks (
                playlist_id INTEGER NOT NULL,
                track_id TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                added_at REAL NOT NULL,
                PRIMARY KEY (playlist_id, track_id),
                FOREIGN KEY (playlist_id) REFERENCES playlists(id) ON DELETE CASCADE,
                FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track_id TEXT NOT NULL,
                played_at REAL NOT NULL,
                FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_history_played_at ON history(played_at DESC);

            CREATE TABLE IF NOT EXISTS taste_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track_id TEXT NOT NULL,
                artist_norm TEXT NOT NULL,
                artist_display TEXT NOT NULL,
                title TEXT DEFAULT '',
                source TEXT DEFAULT 'ytm',
                score REAL NOT NULL,
                event_type TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS taste_pairs (
                artist_a TEXT NOT NULL,
                artist_b TEXT NOT NULL,
                weight REAL NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL,
                PRIMARY KEY (artist_a, artist_b)
            );

            CREATE INDEX IF NOT EXISTS idx_taste_created ON taste_signals(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_taste_artist ON taste_signals(artist_norm);
            """
        )
        # Оставляем в базе Яндекс Музыку (ym), SoundCloud (sc) и YouTube Music (ytm)
        try:
            conn.execute(
                """
                DELETE FROM taste_signals
                WHERE source NOT IN ('ym', 'ytm', 'sc')
                   OR track_id LIKE 'dz_%'
                   OR track_id LIKE 'vk_%' OR track_id LIKE 'bili_%'
                   OR track_id LIKE 'radio_%'
                """
            )
            conn.execute(
                """
                DELETE FROM tracks
                WHERE source NOT IN ('ym', 'ytm', 'sc')
                   OR id LIKE 'dz_%'
                   OR id LIKE 'vk_%' OR id LIKE 'bili_%'
                   OR id LIKE 'radio_%'
                """
            )
        except Exception:
            pass


def upsert_track(conn: sqlite3.Connection, track: dict) -> None:
    tid = str(track.get("id") or "").strip()
    if not tid:
        return
    conn.execute(
        """
        INSERT INTO tracks (id, source, title, artist, album, duration, cover, webpage_url, artist_id, album_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            source = COALESCE(NULLIF(excluded.source, ''), tracks.source),
            title = COALESCE(NULLIF(excluded.title, ''), tracks.title),
            artist = COALESCE(NULLIF(excluded.artist, ''), tracks.artist),
            album = CASE WHEN excluded.album != '' THEN excluded.album ELSE tracks.album END,
            duration = CASE WHEN excluded.duration > 0 THEN excluded.duration ELSE tracks.duration END,
            cover = CASE WHEN excluded.cover != '' THEN excluded.cover ELSE tracks.cover END,
            webpage_url = CASE WHEN excluded.webpage_url != '' THEN excluded.webpage_url ELSE tracks.webpage_url END,
            artist_id = CASE WHEN excluded.artist_id != '' THEN excluded.artist_id ELSE tracks.artist_id END,
            album_id = CASE WHEN excluded.album_id != '' THEN excluded.album_id ELSE tracks.album_id END
        """,
        (
            tid,
            str(track.get("source") or "ytm"),
            str(track.get("title") or "Без названия"),
            str(track.get("artist") or "Неизвестный исполнитель"),
            str(track.get("album") or ""),
            int(track.get("duration") or 0),
            str(track.get("cover") or ""),
            str(track.get("webpage_url") or ""),
            str(track.get("artist_id") or ""),
            str(track.get("album_id") or ""),
        ),
    )


def save_tracks_bulk(tracks: list[dict]) -> None:
    if not tracks:
        return
    try:
        with get_db() as conn:
            for t in tracks:
                upsert_track(conn, t)
    except Exception:
        pass


def row_to_track(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "source": row["source"],
        "title": row["title"],
        "artist": row["artist"],
        "album": row["album"] or "",
        "duration": int(row["duration"] or 0),
        "cover": row["cover"] or "",
        "webpage_url": row["webpage_url"] or "",
        "artist_id": row["artist_id"] or "",
        "album_id": row["album_id"] or "",
    }


# ==============================================================================
# CACHE HELPERS
# ==============================================================================


def cache_get(store: dict, key: str):
    now = time.time()
    with _cache_lock:
        entry = store.get(key)
        if not entry:
            return None
        value, expires_at = entry
        if expires_at <= now:
            store.pop(key, None)
            return None
        return value


def cache_set(store: dict, key: str, value, ttl: int) -> None:
    now = time.time()
    with _cache_lock:
        if len(store) > 600:
            expired = [k for k, v in store.items() if v[1] <= now]
            for k in expired:
                store.pop(k, None)
            if len(store) > 600:
                oldest = sorted(store.items(), key=lambda kv: kv[1][1])[:120]
                for k, _ in oldest:
                    store.pop(k, None)
        store[key] = (value, now + ttl)


def cache_delete(store: dict, key: str) -> None:
    with _cache_lock:
        store.pop(key, None)


# ==============================================================================
# YANDEX MUSIC INTEGRATION (OPTIONAL VIA YM_TOKEN / ym_token.txt)
# ==============================================================================


def extract_clean_ym_token(raw: str) -> str:
    if not raw:
        return ""
    lines = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not lines:
        return ""
    text = lines[0]
    m = re.search(r"access_token=([^&\s#]+)", text)
    if m:
        return urllib.parse.unquote(m.group(1)).strip()
    return text


def load_ym_token_raw() -> str:
    env_tok = os.environ.get("YM_TOKEN", "").strip()
    if env_tok:
        return extract_clean_ym_token(env_tok)
    if os.path.exists(YM_TOKEN_FILE):
        try:
            with open(YM_TOKEN_FILE, "r", encoding="utf-8") as f:
                return extract_clean_ym_token(f.read())
        except Exception:
            return ""
    return ""


def get_ym_client():
    global _ym_instance, _ym_error
    if YMClient is None:
        _ym_error = "Библиотека yandex-music не установлена"
        return None
    with _ym_lock:
        if _ym_instance is not None:
            return _ym_instance
        token = load_ym_token_raw()
        if not token:
            _ym_error = "Токен не задан (ym_token.txt или YM_TOKEN)"
            return None
        try:
            _ym_instance = YMClient(token).init()
            _ym_error = None
            return _ym_instance
        except Exception as e:
            _ym_error = f"Ошибка авторизации ЯМ: {e}"
            return None


def normalize_ym_tracks(track_list) -> list[dict]:
    results = []
    seen = set()
    for item in track_list or []:
        if not item:
            continue
        t = getattr(item, "track", item)
        tid = getattr(t, "id", None)
        if not t or not tid:
            continue
        albums = getattr(t, "albums", None) or []
        album_obj = albums[0] if albums else None
        album_id = getattr(album_obj, "id", None) if album_obj else getattr(item, "album_id", None)
        album_title = getattr(album_obj, "title", "") if album_obj else ""

        full_ym_id = f"ym_{tid}:{album_id}" if album_id else f"ym_{tid}"
        if full_ym_id in seen:
            continue
        seen.add(full_ym_id)

        artists_list = getattr(t, "artists", None) or []
        artists = (
            ", ".join(a.name for a in artists_list if getattr(a, "name", None))
            or "Неизвестный исполнитель"
        )
        first_aid = ""
        for a in artists_list:
            aid_val = getattr(a, "id", None)
            if aid_val:
                first_aid = f"ym_{aid_val}"
                break
        cover_uri = getattr(t, "cover_uri", None)
        cover = f"https://{cover_uri.replace('%%', '400x400')}" if cover_uri else ""

        results.append(
            {
                "id": full_ym_id,
                "source": "ym",
                "title": getattr(t, "title", None) or "Без названия",
                "artist": artists,
                "album": album_title or "",
                "duration": int((getattr(t, "duration_ms", 0) or 0) // 1000),
                "cover": cover,
                "webpage_url": "",
                "artist_id": first_aid,
                "album_id": f"ym_{album_id}" if album_id else "",
            }
        )
    return results


def _ym_cover_url(uri: str | None, size: str = "400x400") -> str:
    if not uri:
        return ""
    u = str(uri).strip()
    if not u:
        return ""
    u = u.replace("%%", size)
    if u.startswith(("http://", "https://")):
        return u
    return f"https://{u.lstrip('/')}"


def normalize_ym_artist(a) -> dict | None:
    if not a:
        return None
    aid = getattr(a, "id", None)
    name = getattr(a, "name", None)
    if not aid or not name:
        return None
    cov_obj = getattr(a, "cover", None)
    cov_uri = getattr(cov_obj, "uri", None) if cov_obj else None
    if not cov_uri:
        cov_uri = getattr(a, "og_image", None)
    cover = _ym_cover_url(cov_uri, "400x400")
    counts = getattr(a, "counts", None)
    tr_cnt = int(getattr(counts, "tracks", 0) or 0) if counts else 0
    al_cnt = int(getattr(counts, "direct_albums", 0) or 0) if counts else 0
    parts = []
    if tr_cnt:
        parts.append(f"{tr_cnt} треков")
    if al_cnt:
        parts.append(f"{al_cnt} релизов")
    sub = " · ".join(parts) if parts else "Яндекс Музыка"
    return {
        "id": f"ym_{aid}",
        "source": "ym",
        "name": str(name),
        "subscribers": sub,
        "cover": cover,
    }


def normalize_ym_album(al) -> dict | None:
    if not al:
        return None
    alid = getattr(al, "id", None)
    title = getattr(al, "title", None)
    if not alid or not title:
        return None
    artists_list = getattr(al, "artists", None) or []
    artist_name = (
        ", ".join(a.name for a in artists_list if getattr(a, "name", None))
        or "Яндекс Музыка"
    )
    cov_uri = getattr(al, "cover_uri", None) or getattr(al, "og_image", None)
    year = str(getattr(al, "year", "") or "")
    return {
        "id": f"ym_{alid}",
        "source": "ym",
        "title": str(title),
        "artist": artist_name,
        "year": year,
        "cover": _ym_cover_url(cov_uri, "400x400"),
    }


def search_ym_all(
    query: str,
    track_limit: int = 24,
    artist_limit: int = 12,
    album_limit: int = 12,
) -> dict:
    """Единый поиск в Яндекс Музыке: треки, артисты и альбомы (с приоритетом точного артиста из best)."""
    client = get_ym_client()
    empty = {"tracks": [], "artists": [], "albums": []}
    if client is None or not query:
        return empty

    raw_tracks = []
    raw_artists = []
    raw_albums = []
    q_norm = normalize_artist_key(query)

    try:
        s_all = client.search(query, type_="all", page=0, nocorrect=False)
        best = getattr(s_all, "best", None) if s_all else None
        best_type = str(getattr(best, "type", "") or "").lower() if best else ""
        best_res = getattr(best, "result", None) if best else None

        if best_type == "artist" and best_res is not None:
            raw_artists.append(best_res)
        elif best_type == "album" and best_res is not None:
            raw_albums.append(best_res)
        elif best_type == "track" and best_res is not None:
            raw_tracks.append(best_res)

        if s_all and getattr(s_all, "artists", None) and getattr(s_all.artists, "results", None):
            raw_artists.extend(s_all.artists.results)
        if s_all and getattr(s_all, "albums", None) and getattr(s_all.albums, "results", None):
            raw_albums.extend(s_all.albums.results)
        if s_all and getattr(s_all, "tracks", None) and getattr(s_all.tracks, "results", None):
            raw_tracks.extend(s_all.tracks.results)

        # Если запрос совпадает с именем найденного артиста (например, «экзотик») —
        # поднимаем его реальные треки из Яндекс Музыки на самый верх!
        top_artist = raw_artists[0] if raw_artists else None
        top_aid = getattr(top_artist, "id", None) if top_artist else None
        top_aname = normalize_artist_key(getattr(top_artist, "name", "") or "") if top_artist else ""
        artist_is_exact = bool(
            top_aid and (best_type == "artist" or (q_norm and (q_norm == top_aname or q_norm in top_aname)))
        )
        if artist_is_exact:
            try:
                a_tracks = client.artists_tracks(top_aid, page=0, page_size=min(25, track_limit))
                if a_tracks and getattr(a_tracks, "tracks", None):
                    raw_tracks = list(a_tracks.tracks) + raw_tracks
            except Exception:
                pass

        if len(raw_tracks) < track_limit:
            try:
                s_tr = client.search(query, type_="track", page=0, nocorrect=False)
                if s_tr and getattr(s_tr, "tracks", None) and s_tr.tracks.results:
                    raw_tracks.extend(s_tr.tracks.results)
            except Exception:
                pass

        if len(raw_artists) < 3 and artist_limit > 0:
            try:
                s_ar = client.search(query, type_="artist", page=0, nocorrect=False)
                if s_ar and getattr(s_ar, "artists", None) and s_ar.artists.results:
                    raw_artists.extend(s_ar.artists.results)
            except Exception:
                pass
    except Exception:
        return empty

    tracks = normalize_ym_tracks(raw_tracks)[:track_limit]
    save_tracks_bulk(tracks)

    artists = []
    seen_a = set()
    for a in raw_artists:
        na = normalize_ym_artist(a)
        if na and na["id"] not in seen_a:
            seen_a.add(na["id"])
            artists.append(na)
        if len(artists) >= artist_limit:
            break

    albums = []
    seen_al = set()
    for al in raw_albums:
        nal = normalize_ym_album(al)
        if nal and nal["id"] not in seen_al:
            seen_al.add(nal["id"])
            albums.append(nal)
        if len(albums) >= album_limit:
            break

    return {"tracks": tracks, "artists": artists, "albums": albums}


def search_ym_tracks(query: str, limit: int = 24) -> list[dict]:
    return search_ym_all(query, track_limit=limit, artist_limit=3, album_limit=0)["tracks"]


def search_ym_artists(query: str, limit: int = 16) -> list[dict]:
    client = get_ym_client()
    if client is None or not query:
        return []
    raw = []
    try:
        s_all = client.search(query, type_="all", page=0, nocorrect=False)
        best = getattr(s_all, "best", None) if s_all else None
        if best and str(getattr(best, "type", "") or "").lower() == "artist" and getattr(best, "result", None):
            raw.append(best.result)
        s_ar = client.search(query, type_="artist", page=0, nocorrect=False)
        if s_ar and getattr(s_ar, "artists", None) and s_ar.artists.results:
            raw.extend(s_ar.artists.results)
        elif s_all and getattr(s_all, "artists", None) and s_all.artists.results:
            raw.extend(s_all.artists.results)
    except Exception:
        return []
    out = []
    seen = set()
    for a in raw:
        na = normalize_ym_artist(a)
        if na and na["id"] not in seen:
            seen.add(na["id"])
            out.append(na)
        if len(out) >= limit:
            break
    return out


def search_ym_albums(query: str, limit: int = 16) -> list[dict]:
    client = get_ym_client()
    if client is None or not query:
        return []
    raw = []
    try:
        s_al = client.search(query, type_="album", page=0, nocorrect=False)
        if s_al and getattr(s_al, "albums", None) and s_al.albums.results:
            raw.extend(s_al.albums.results)
    except Exception:
        return []
    out = []
    seen = set()
    for al in raw:
        nal = normalize_ym_album(al)
        if nal and nal["id"] not in seen:
            seen.add(nal["id"])
            out.append(nal)
        if len(out) >= limit:
            break
    return out


def fetch_ym_artist_page(raw_id: str) -> dict:
    """Загружает официальную карточку артиста из Яндекс Музыки (320k треки, альбомы, похожие артисты)."""
    client = get_ym_client()
    if client is None:
        raise RuntimeError(_ym_error or "Яндекс Музыка не подключена")

    artist_obj = None
    raw_tracks = []
    raw_albums = []
    raw_similar = []

    if hasattr(client, "artists_brief_info"):
        try:
            brief = client.artists_brief_info(raw_id)
            if brief is not None:
                artist_obj = getattr(brief, "artist", None)
                raw_tracks.extend(getattr(brief, "popular_tracks", None) or [])
                raw_albums.extend(getattr(brief, "albums", None) or [])
                raw_albums.extend(getattr(brief, "also_albums", None) or [])
                raw_similar.extend(getattr(brief, "similar_artists", None) or [])
        except Exception:
            pass

    if artist_obj is None:
        try:
            alist = client.artists([raw_id]) or []
            if alist:
                artist_obj = alist[0]
        except Exception:
            pass

    # Добираем полную дискографию (до 50 треков), чтобы не ограничиваться только топ-10
    if len(raw_tracks) < 25 and hasattr(client, "artists_tracks"):
        try:
            atr = client.artists_tracks(raw_id, page=0, page_size=50)
            if atr and getattr(atr, "tracks", None):
                raw_tracks.extend(atr.tracks)
        except Exception:
            pass

    if not raw_albums and hasattr(client, "artists_direct_albums"):
        try:
            aal = client.artists_direct_albums(raw_id, page=0, page_size=20)
            if aal and getattr(aal, "albums", None):
                raw_albums.extend(aal.albums)
        except Exception:
            pass

    if artist_obj is None and not raw_tracks:
        raise RuntimeError("Артист не найден в Яндекс Музыке")

    na = normalize_ym_artist(artist_obj) if artist_obj else None
    tracks = normalize_ym_tracks(raw_tracks)[:50]
    save_tracks_bulk(tracks)

    albums = []
    seen_al = set()
    for al in raw_albums:
        nal = normalize_ym_album(al)
        if nal and nal["id"] not in seen_al:
            seen_al.add(nal["id"])
            albums.append(nal)
        if len(albums) >= 18:
            break

    similar = []
    seen_sa = set()
    for sa in raw_similar:
        nsa = normalize_ym_artist(sa)
        if nsa and nsa["id"] not in seen_sa:
            seen_sa.add(nsa["id"])
            similar.append(nsa)
        if len(similar) >= 10:
            break

    name = (na["name"] if na else "") or (tracks[0]["artist"].split(",")[0].strip() if tracks else "Артист")
    cover = (na["cover"] if na and na["cover"] else "") or (tracks[0]["cover"] if tracks else "")
    sub = (na["subscribers"] if na else "") or f"{len(tracks)} треков · Яндекс Музыка"
    return {
        "id": f"ym_{raw_id}",
        "source": "ym",
        "name": name,
        "cover": cover,
        "description": "",
        "subscribers": sub,
        "tracks": tracks,
        "albums": albums,
        "similar_artists": similar,
    }


def fetch_ym_album_page(raw_id: str) -> dict:
    """Загружает официальный альбом из Яндекс Музыки со всеми треками (320k)."""
    client = get_ym_client()
    if client is None:
        raise RuntimeError(_ym_error or "Яндекс Музыка не подключена")

    al = client.albums_with_tracks(raw_id)
    if not al:
        raise RuntimeError("Альбом не найден в Яндекс Музыке")

    title = getattr(al, "title", None) or "Альбом"
    year = str(getattr(al, "year", "") or "")
    cover = _ym_cover_url(getattr(al, "cover_uri", None) or getattr(al, "og_image", None), "400x400")
    artists_list = getattr(al, "artists", None) or []
    artist_name = (
        ", ".join(a.name for a in artists_list if getattr(a, "name", None))
        or "Яндекс Музыка"
    )
    first_aid = ""
    for a in artists_list:
        if getattr(a, "id", None):
            first_aid = f"ym_{a.id}"
            break

    flat_tracks = []
    for vol in getattr(al, "volumes", None) or []:
        if vol:
            flat_tracks.extend(vol)
    tracks = normalize_ym_tracks(flat_tracks)
    for t in tracks:
        if not t["cover"] and cover:
            t["cover"] = cover
        if not t["album"]:
            t["album"] = title
        if not t["artist_id"] and first_aid:
            t["artist_id"] = first_aid
    save_tracks_bulk(tracks)
    return {
        "id": f"ym_{raw_id}",
        "source": "ym",
        "title": title,
        "artist": artist_name,
        "artist_id": first_aid,
        "year": year,
        "cover": cover,
        "track_count": len(tracks),
        "tracks": tracks,
    }


def extract_ym_stream_info(track_id: str) -> dict:
    client = get_ym_client()
    if client is None:
        raise RuntimeError(_ym_error or "Яндекс Музыка не подключена")

    raw_id = track_id[3:]
    tracks = client.tracks([raw_id])
    if not tracks:
        clean_id = raw_id.split(":")[0]
        tracks = client.tracks([clean_id])
    if not tracks:
        raise RuntimeError("Трек Яндекс Музыки не найден")

    track_obj = tracks[0]
    dl_info = track_obj.get_download_info(get_direct_links=True)
    if not dl_info:
        raise RuntimeError("Прямая ссылка для трека ЯМ недоступна")

    best = max(dl_info, key=lambda x: getattr(x, "bitrate_in_kbps", 0) or 0)
    direct_url = best.direct_link or best.get_direct_link()
    if not direct_url:
        raise RuntimeError("Пустая ссылка аудиопотока ЯМ")

    codec = str(getattr(best, "codec", "mp3") or "mp3").lower()
    ctype = "audio/mp4" if "aac" in codec or "mp4" in codec else "audio/mpeg"
    return {
        "url": direct_url,
        "headers": {},
        "content_type": ctype,
        "is_hls": False,
        "duration": int((getattr(track_obj, "duration_ms", 0) or 0) // 1000),
        "bitrate": int(getattr(best, "bitrate_in_kbps", 0) or 0),
    }




# ==============================================================================
# SOUNDCLOUD KEYLESS ENGINE (БЕЗ ТОКЕНА: AUTO PUBLIC CLIENT_ID + YT-DLP FALLBACK)
# ==============================================================================

_sc_lock = threading.Lock()
_sc_client_id: str | None = None
_sc_client_id_exp: float = 0.0
SC_CLIENT_ID_TTL = 21600  # 6 часов


def _sc_upgrade_artwork(url: str | None) -> str:
    if not url:
        return ""
    u = str(url).strip()
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    u = re.sub(r"-(?:large|small|tiny|badge|mini|t\d+x\d+)\.", "-t500x500.", u)
    return u


def _validate_sc_client_id(cid: str) -> bool:
    if not cid or len(cid) < 20:
        return False
    try:
        r = HTTP_SESSION.get(
            "https://api-v2.soundcloud.com/search/tracks",
            params={"q": "a", "limit": 1, "client_id": cid},
            timeout=6,
        )
        return r.status_code == 200
    except Exception:
        return False


def _extract_sc_hydration_client_id(html_text: str) -> list[str]:
    found: list[str] = []
    if not html_text:
        return found
    # 1. Ищем apiClient внутри window.__sc_hydration (актуальный способ 2025–2026)
    m_hyd = re.search(
        r'"hydratable"\s*:\s*"apiClient"\s*,\s*"data"\s*:\s*\{[^}]*"id"\s*:\s*"([a-zA-Z0-9]{24,40})"',
        html_text,
        re.DOTALL,
    )
    if m_hyd:
        found.append(m_hyd.group(1))
    # 2. Запасной поиск client_id прямо в HTML
    for cid in re.findall(r'client_id["\']?\s*[:=]\s*["\']([a-zA-Z0-9]{24,40})["\']', html_text):
        if cid not in found:
            found.append(cid)
    return found


def get_sc_client_id(force_refresh: bool = False) -> str | None:
    """Автоматически добывает публичный web client_id SoundCloud без токена:
    1) window.__sc_hydration (apiClient.id) — 1 запрос, <0.3с
    2) JS-бандлы a-v2.sndcdn.com/assets/*.js
    3) Встроенный _CLIENT_ID из yt-dlp (если есть)
    """
    global _sc_client_id, _sc_client_id_exp
    now = time.time()
    with _sc_lock:
        if not force_refresh and _sc_client_id and _sc_client_id_exp > now:
            return _sc_client_id

        seen_cids: set[str] = set()

        def _try_cids(candidates: list[str]) -> str | None:
            global _sc_client_id, _sc_client_id_exp
            for cid in candidates:
                if not cid or cid in seen_cids:
                    continue
                seen_cids.add(cid)
                if _validate_sc_client_id(cid):
                    _sc_client_id = cid
                    _sc_client_id_exp = time.time() + SC_CLIENT_ID_TTL
                    return cid
            return None

        try:
            home = HTTP_SESSION.get("https://soundcloud.com/", timeout=8)
            if home.status_code == 200:
                # Шаг 1: мгновенный парсинг __sc_hydration прямо из HTML
                ok = _try_cids(_extract_sc_hydration_client_id(home.text))
                if ok:
                    return ok

                # Шаг 2: парсинг JS-бандлов a-v2.sndcdn.com
                script_urls = re.findall(
                    r'https://a-v2\.sndcdn\.com/assets/[^"\'\s<>]+\.js', home.text
                )
                candidates_urls = list(dict.fromkeys(reversed(script_urls)))[:10]
                for js_url in candidates_urls:
                    try:
                        jr = HTTP_SESSION.get(js_url, timeout=8)
                        if jr.status_code != 200:
                            continue
                        found = re.findall(
                            r'client_id\s*[:=]\s*["\']([a-zA-Z0-9]{24,40})["\']', jr.text
                        )
                        found += re.findall(r'client_id=([a-zA-Z0-9]{24,40})', jr.text)
                        ok = _try_cids(found)
                        if ok:
                            return ok
                    except Exception:
                        continue
        except Exception:
            pass

        # Шаг 3: запасной client_id из yt-dlp (если установлен свежий yt-dlp)
        try:
            from yt_dlp.extractor.soundcloud import SoundcloudIE
            ytd_cid = getattr(SoundcloudIE, "_CLIENT_ID", None)
            if ytd_cid:
                ok = _try_cids([str(ytd_cid)])
                if ok:
                    return ok
        except Exception:
            pass

        return None


def sc_api_get(path_or_url: str, params: dict | None = None, timeout: int = 8) -> dict | list | None:
    """Запрос к api-v2.soundcloud.com с автообновлением публичного client_id при 401/403."""
    url = (
        path_or_url
        if path_or_url.startswith(("http://", "https://"))
        else f"https://api-v2.soundcloud.com/{path_or_url.lstrip('/')}"
    )
    for attempt in range(2):
        cid = get_sc_client_id(force_refresh=(attempt == 1))
        if not cid:
            return None
        q_params = dict(params or {})
        q_params["client_id"] = cid
        try:
            r = HTTP_SESSION.get(url, params=q_params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403) and attempt == 0:
                continue
            return None
        except Exception:
            if attempt == 1:
                return None
    return None


def _sc_track_is_snipped(item: dict) -> bool:
    policy = str(item.get("policy") or "").upper()
    if policy in ("SNIP", "BLOCK"):
        return True
    monetization = str(item.get("monetization_model") or "").upper()
    if monetization == "SUB_HIGH_TIER":
        trans = (item.get("media") or {}).get("transcodings") or []
        if trans and all(t.get("snipped") for t in trans):
            return True
    return False


def normalize_sc_track(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    tid = item.get("id")
    if not tid:
        return None
    title = str(item.get("title") or "").strip()
    if not title:
        return None
    user = item.get("user") or {}
    artist = str(
        user.get("username")
        or user.get("full_name")
        or item.get("uploader")
        or "SoundCloud"
    ).strip()
    uid = user.get("id")
    cover = _sc_upgrade_artwork(
        item.get("artwork_url")
        or user.get("avatar_url")
        or item.get("thumbnail")
    )
    dur_ms = item.get("duration") or item.get("full_duration") or 0
    # В api-v2 duration в миллисекундах, в yt-dlp — в секундах
    duration = int(dur_ms // 1000) if int(dur_ms or 0) > 10000 else int(dur_ms or 0)
    webpage_url = str(item.get("permalink_url") or item.get("webpage_url") or item.get("url") or "").strip()
    genre = str(item.get("genre") or "").strip()
    return {
        "id": f"sc_{tid}",
        "source": "sc",
        "title": title,
        "artist": artist,
        "album": genre or "SoundCloud",
        "duration": max(0, duration),
        "cover": cover,
        "webpage_url": webpage_url,
        "artist_id": f"sc_{uid}" if uid else "",
        "album_id": "",
    }


def normalize_sc_artist(user: dict) -> dict | None:
    if not isinstance(user, dict):
        return None
    uid = user.get("id")
    name = str(user.get("username") or user.get("full_name") or "").strip()
    if not uid or not name:
        return None
    followers = int(user.get("followers_count") or 0)
    tr_cnt = int(user.get("track_count") or 0)
    parts = []
    if tr_cnt:
        parts.append(f"{tr_cnt} треков")
    if followers >= 1000:
        parts.append(f"{followers / 1000:.1f}K подп.")
    elif followers > 0:
        parts.append(f"{followers} подп.")
    sub = " · ".join(parts) if parts else "SoundCloud"
    return {
        "id": f"sc_{uid}",
        "source": "sc",
        "name": name,
        "subscribers": sub,
        "cover": _sc_upgrade_artwork(user.get("avatar_url")),
    }


def _sc_ytdlp_search_fallback(query: str, limit: int = 16) -> list[dict]:
    """Запасной поиск SoundCloud через yt-dlp scsearch (работает без токена всегда)."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "socket_timeout": 10,
        "nocheckcertificate": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"scsearch{limit}:{query}", download=False) or {}
        out = []
        seen = set()
        for entry in info.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            eid = entry.get("id")
            eurl = entry.get("url") or entry.get("webpage_url") or ""
            if not eid and eurl:
                eid = hashlib.sha1(eurl.encode("utf-8")).hexdigest()[:12]
            if not eid:
                continue
            sid = f"sc_{eid}"
            if sid in seen:
                continue
            seen.add(sid)
            thumbs = entry.get("thumbnails") or []
            cov = best_thumbnail(thumbs) if thumbs else _sc_upgrade_artwork(entry.get("thumbnail"))
            out.append(
                {
                    "id": sid,
                    "source": "sc",
                    "title": str(entry.get("title") or "Без названия"),
                    "artist": str(entry.get("uploader") or entry.get("channel") or "SoundCloud"),
                    "album": "SoundCloud",
                    "duration": parse_duration_seconds(entry.get("duration") or 0),
                    "cover": cov,
                    "webpage_url": str(eurl),
                    "artist_id": f"sc_{entry['uploader_id']}" if str(entry.get("uploader_id") or "").isdigit() else "",
                    "album_id": "",
                }
            )
        save_tracks_bulk(out)
        return out[:limit]
    except Exception:
        return []


def resolve_sc_url(sc_url: str, limit: int = 30) -> dict:
    """Разбирает прямую ссылку soundcloud.com (включая короткие on.soundcloud.com / snd.sc)."""
    empty = {"tracks": [], "artists": []}
    target_url = sc_url.strip()
    if re.match(r"^https?://(?:on\.soundcloud\.com|snd\.sc)/", target_url, re.I):
        try:
            hr = HTTP_SESSION.get(target_url, allow_redirects=True, stream=True, timeout=8)
            if hr.url and "soundcloud.com" in hr.url:
                target_url = hr.url.split("?")[0]
            hr.close()
        except Exception:
            pass
    data = sc_api_get("resolve", {"url": target_url}, timeout=10)
    if isinstance(data, dict):
        kind = str(data.get("kind") or "").lower()
        if kind == "track":
            t = normalize_sc_track(data)
            if t:
                save_tracks_bulk([t])
                return {"tracks": [t], "artists": []}
        elif kind == "playlist":
            raw_tracks = data.get("tracks") or []
            tracks = []
            missing_ids = []
            for it in raw_tracks[:limit]:
                if isinstance(it, dict) and it.get("title"):
                    t = normalize_sc_track(it)
                    if t:
                        tracks.append(t)
                elif isinstance(it, dict) and it.get("id"):
                    missing_ids.append(str(it["id"]))
            if missing_ids:
                fetched = sc_api_get("tracks", {"ids": ",".join(missing_ids[:25])}, timeout=10)
                if isinstance(fetched, list):
                    for it in fetched:
                        t = normalize_sc_track(it)
                        if t:
                            tracks.append(t)
            save_tracks_bulk(tracks)
            return {"tracks": tracks[:limit], "artists": []}
        elif kind == "user" and data.get("id"):
            art = normalize_sc_artist(data)
            page = fetch_sc_artist_page(str(data["id"]))
            return {"tracks": page.get("tracks") or [], "artists": [art] if art else []}

    # Фолбэк через yt-dlp для любой ссылки soundcloud.com
    try:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "skip_download": True,
            "socket_timeout": 12,
            "nocheckcertificate": True,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(sc_url, download=False) or {}
        entries = info.get("entries") if "entries" in info else [info]
        tracks = []
        for entry in (entries or [])[:limit]:
            if not isinstance(entry, dict):
                continue
            eid = entry.get("id") or hashlib.sha1(sc_url.encode("utf-8")).hexdigest()[:12]
            eurl = entry.get("webpage_url") or entry.get("url") or sc_url
            t = {
                "id": f"sc_{eid}",
                "source": "sc",
                "title": str(entry.get("title") or "Трек SoundCloud"),
                "artist": str(entry.get("uploader") or "SoundCloud"),
                "album": "SoundCloud",
                "duration": parse_duration_seconds(entry.get("duration") or 0),
                "cover": _sc_upgrade_artwork(entry.get("thumbnail")),
                "webpage_url": str(eurl),
                "artist_id": "",
                "album_id": "",
            }
            tracks.append(t)
        save_tracks_bulk(tracks)
        return {"tracks": tracks, "artists": []}
    except Exception:
        return empty


def search_sc_tracks(query: str, limit: int = 24) -> list[dict]:
    if not query:
        return []
    if re.match(r"^https?://(?:[\w-]+\.)?(?:soundcloud\.com|snd\.sc)/", query, re.I):
        return resolve_sc_url(query, limit=limit)["tracks"]

    data = sc_api_get("search/tracks", {"q": query, "limit": min(40, limit + 12)}, timeout=8)
    if isinstance(data, dict) and data.get("collection"):
        full_tracks = []
        snipped_tracks = []
        seen = set()
        for item in data["collection"]:
            t = normalize_sc_track(item)
            if not t or t["id"] in seen:
                continue
            seen.add(t["id"])
            if _sc_track_is_snipped(item):
                snipped_tracks.append(t)
            else:
                full_tracks.append(t)
        # Приоритет полным трекам (не 30-секундным Go+ превью)
        tracks = (full_tracks + snipped_tracks)[:limit]
        if tracks:
            save_tracks_bulk(tracks)
            return tracks

    return _sc_ytdlp_search_fallback(query, limit=limit)


def search_sc_artists(query: str, limit: int = 12) -> list[dict]:
    if not query:
        return []
    data = sc_api_get("search/users", {"q": query, "limit": limit}, timeout=8)
    if not isinstance(data, dict) or not data.get("collection"):
        return []
    out = []
    seen = set()
    for u in data["collection"]:
        na = normalize_sc_artist(u)
        if na and na["id"] not in seen:
            seen.add(na["id"])
            out.append(na)
        if len(out) >= limit:
            break
    return out


def fetch_sc_artist_page(raw_id: str) -> dict:
    user = sc_api_get(f"users/{raw_id}", timeout=8)
    tr_data = sc_api_get(f"users/{raw_id}/tracks", {"limit": 45}, timeout=8)
    raw_tracks = (tr_data.get("collection") or []) if isinstance(tr_data, dict) else []
    full_t = []
    snip_t = []
    for it in raw_tracks:
        t = normalize_sc_track(it)
        if not t:
            continue
        if _sc_track_is_snipped(it):
            snip_t.append(t)
        else:
            full_t.append(t)
    tracks = (full_t + snip_t)[:45]
    save_tracks_bulk(tracks)

    na = normalize_sc_artist(user) if isinstance(user, dict) else None
    if not na and not tracks:
        raise RuntimeError("Артист SoundCloud не найден")
    name = (na["name"] if na else "") or (tracks[0]["artist"] if tracks else "SoundCloud")
    cover = (na["cover"] if na and na["cover"] else "") or (tracks[0]["cover"] if tracks else "")
    sub = (na["subscribers"] if na else "") or f"{len(tracks)} треков · SoundCloud"
    return {
        "id": f"sc_{raw_id}",
        "source": "sc",
        "name": name,
        "cover": cover,
        "description": str((user or {}).get("description") or "") if isinstance(user, dict) else "",
        "subscribers": sub,
        "tracks": tracks,
        "albums": [],
        "similar_artists": [],
    }


def fetch_sc_related_tracks(raw_id: str, limit: int = 12, excluded: set[str] | None = None) -> list[dict]:
    if not raw_id.isdigit():
        return []
    data = sc_api_get(f"tracks/{raw_id}/related", {"limit": min(35, limit * 2 + 6)}, timeout=8)
    if not isinstance(data, dict) or not data.get("collection"):
        return []
    seen = set(excluded or set())
    seen.add(f"sc_{raw_id}")
    full_t = []
    snip_t = []
    for it in data["collection"]:
        t = normalize_sc_track(it)
        if not t or t["id"] in seen:
            continue
        seen.add(t["id"])
        if _sc_track_is_snipped(it):
            snip_t.append(t)
        else:
            full_t.append(t)
    tracks = enforce_artist_variety(full_t + snip_t, max_per_artist=2, limit=limit)
    save_tracks_bulk(tracks)
    return tracks


def extract_sc_stream_info(track_id: str, source_url: str = "") -> dict:
    """Извлекает прямой поток SoundCloud без токена:
    1) api-v2 transcodings с обязательным track_authorization (MP3 progressive -> MP3 HLS -> AAC/MP4 -> Opus)
    2) Надёжный фолбэк через yt-dlp (если api-v2 вернул 401/403 или трек без transcodings).
    """
    raw_id = track_id[3:] if track_id.startswith("sc_") else track_id
    webpage_url = source_url.strip()
    if not webpage_url:
        try:
            with get_db() as conn:
                row = conn.execute(
                    "SELECT webpage_url FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                if row and row["webpage_url"]:
                    webpage_url = str(row["webpage_url"]).strip()
        except Exception:
            pass

    # 1. Быстрый путь через публичный api-v2 SoundCloud (с передачей track_authorization!)
    track_obj = None
    if raw_id.isdigit():
        track_obj = sc_api_get(f"tracks/{raw_id}", timeout=8)
    elif webpage_url:
        track_obj = sc_api_get("resolve", {"url": webpage_url}, timeout=8)

    if isinstance(track_obj, dict):
        if not webpage_url and track_obj.get("permalink_url"):
            webpage_url = str(track_obj["permalink_url"])
        track_auth = str(track_obj.get("track_authorization") or "").strip()
        transcodings = (track_obj.get("media") or {}).get("transcodings") or []
        if transcodings:
            def _sc_trans_rank(tr: dict) -> tuple[int, int, int]:
                fmt = tr.get("format") or {}
                proto = str(fmt.get("protocol") or "").lower()
                mime = str(fmt.get("mime_type") or "").lower()
                not_snipped = 0 if tr.get("snipped") else 1
                # Строгий приоритет кодека: MP3 (100% нативно) > AAC/MP4 > Opus/Ogg
                if "mpeg" in mime:
                    codec_rank = 3
                elif "mp4" in mime or "aac" in mime:
                    codec_rank = 2
                else:
                    codec_rank = 1
                proto_rank = 2 if proto == "progressive" else (1 if proto == "hls" else 0)
                return (not_snipped, codec_rank, proto_rank)

            transcodings_sorted = sorted(transcodings, key=_sc_trans_rank, reverse=True)
            for tr in transcodings_sorted:
                t_url = tr.get("url")
                if not t_url:
                    continue
                t_params = {"track_authorization": track_auth} if track_auth else None
                resolved = sc_api_get(t_url, params=t_params, timeout=8)
                media_url = resolved.get("url") if isinstance(resolved, dict) else None
                if not media_url:
                    continue
                fmt = tr.get("format") or {}
                proto = str(fmt.get("protocol") or "").lower()
                mime = str(fmt.get("mime_type") or "").lower()
                is_hls = proto == "hls" or ".m3u8" in media_url.lower()
                ext = "mp3" if "mpeg" in mime else ("m4a" if ("mp4" in mime or "aac" in mime) else "ogg")
                ctype = "audio/mpeg" if ext == "mp3" else ("audio/mp4" if ext == "m4a" else "audio/ogg")
                dur_ms = track_obj.get("duration") or 0
                return {
                    "url": media_url,
                    "headers": {},
                    "ext": ext,
                    "content_type": ctype,
                    "is_hls": is_hls,
                    "duration": int(dur_ms // 1000) if dur_ms else 0,
                }

    # 2. Надёжный запасной путь через yt-dlp
    ytdlp_target = webpage_url or (f"https://api.soundcloud.com/tracks/{raw_id}" if raw_id.isdigit() else "")
    if not ytdlp_target:
        raise RuntimeError("Не удалось получить ссылку SoundCloud для трека")

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "geo_bypass": True,
        "socket_timeout": 12,
        "retries": 1,
        "nocheckcertificate": True,
        "format": (
            "http_mp3_128/http_mp3_1_0/hls_mp3_128/hls_mp3_1_0/"
            "bestaudio[ext=mp3]/bestaudio[ext=m4a]/"
            "bestaudio[protocol^=http][protocol!=m3u8_native][protocol!=m3u8]/bestaudio/best"
        ),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(ytdlp_target, download=False)
    if not info:
        raise RuntimeError("SoundCloud: поток не найден")
    direct_url = info.get("url")
    ext = str(info.get("ext") or "mp3").lower()
    protocol = str(info.get("protocol") or "").lower()
    if not direct_url:
        fmts = [f for f in (info.get("formats") or []) if f.get("url")]
        if not fmts:
            raise RuntimeError("SoundCloud: аудиоформаты недоступны")
        mp3s = [f for f in fmts if str(f.get("ext") or "").lower() == "mp3"]
        prog = [f for f in (mp3s or fmts) if "m3u8" not in str(f.get("protocol") or "").lower()]
        chosen = max(prog or mp3s or fmts, key=lambda f: float(f.get("abr") or f.get("tbr") or 0))
        direct_url = chosen["url"]
        ext = str(chosen.get("ext") or ext).lower()
        protocol = str(chosen.get("protocol") or "").lower()

    is_hls = "m3u8" in protocol or ".m3u8" in direct_url.lower()
    ctype = "audio/ogg" if ext in ("opus", "ogg") else ("audio/mp4" if ext in ("m4a", "mp4") else "audio/mpeg")
    return {
        "url": direct_url,
        "headers": dict(info.get("http_headers") or {}),
        "ext": ext,
        "content_type": ctype,
        "is_hls": is_hls,
        "duration": parse_duration_seconds(info.get("duration") or 0),
    }


def get_hls_track_lock(track_id: str) -> threading.Lock:
    with _cache_lock:
        lock = _hls_track_locks.get(track_id)
        if lock is None:
            if len(_hls_track_locks) > 200:
                _hls_track_locks.clear()
            lock = threading.Lock()
            _hls_track_locks[track_id] = lock
        return lock


def _disk_cache_paths(track_id: str) -> tuple[str, str]:
    safe = hashlib.sha1(track_id.encode("utf-8")).hexdigest()
    return (
        os.path.join(AUDIO_CACHE_DIR, f"{safe}.bin"),
        os.path.join(AUDIO_CACHE_DIR, f"{safe}.meta"),
    )


def _prune_disk_audio_cache() -> None:
    try:
        if not os.path.isdir(AUDIO_CACHE_DIR):
            return
        entries = []
        total = 0
        for name in os.listdir(AUDIO_CACHE_DIR):
            if not name.endswith(".bin"):
                continue
            p = os.path.join(AUDIO_CACHE_DIR, name)
            try:
                st = os.stat(p)
                entries.append((st.st_mtime, st.st_size, p))
                total += st.st_size
            except OSError:
                continue
        if total <= AUDIO_DISK_CACHE_MAX_BYTES:
            return
        entries.sort(key=lambda x: x[0])
        for _, sz, p in entries:
            if total <= int(AUDIO_DISK_CACHE_MAX_BYTES * 0.8):
                break
            try:
                os.remove(p)
                mp = p[:-4] + ".meta"
                if os.path.exists(mp):
                    os.remove(mp)
                total -= sz
            except OSError:
                pass
    except Exception:
        pass


def hls_cache_get(track_id: str) -> tuple[bytes, str] | None:
    now = time.time()
    with _cache_lock:
        entry = _hls_audio_cache.get(track_id)
        if entry:
            data, ctype, expires_at = entry
            if expires_at > now:
                _hls_audio_cache.move_to_end(track_id)
                return data, ctype
            _hls_audio_cache.pop(track_id, None)

    # Проверяем быстрый локальный дисковый кэш (мгновенная загрузка < 5 мс!)
    bin_p, meta_p = _disk_cache_paths(track_id)
    if os.path.exists(bin_p) and os.path.exists(meta_p):
        try:
            with open(meta_p, "r", encoding="utf-8") as mf:
                ctype = mf.read().strip() or "audio/mpeg"
            with open(bin_p, "rb") as bf:
                data = bf.read()
            if data:
                try:
                    os.utime(bin_p, None)
                except OSError:
                    pass
                with _cache_lock:
                    _hls_audio_cache[track_id] = (data, ctype, now + STREAM_CACHE_TTL)
                    _hls_audio_cache.move_to_end(track_id)
                    while len(_hls_audio_cache) > HLS_AUDIO_CACHE_MAX_ITEMS:
                        _hls_audio_cache.popitem(last=False)
                return data, ctype
        except Exception:
            pass
    return None


def hls_cache_set(track_id: str, data: bytes, ctype: str) -> None:
    if not data or len(data) > HLS_AUDIO_MAX_BYTES:
        return
    with _cache_lock:
        _hls_audio_cache[track_id] = (data, ctype, time.time() + STREAM_CACHE_TTL)
        _hls_audio_cache.move_to_end(track_id)
        while len(_hls_audio_cache) > HLS_AUDIO_CACHE_MAX_ITEMS:
            _hls_audio_cache.popitem(last=False)

    # Сохраняем на диск в фоне (для треков <= 16 МБ)
    if len(data) <= AUDIO_PREFETCH_MAX_BYTES:
        def _save_disk():
            with _audio_disk_lock:
                try:
                    os.makedirs(AUDIO_CACHE_DIR, exist_ok=True)
                    bin_p, meta_p = _disk_cache_paths(track_id)
                    tmp_p = bin_p + ".tmp"
                    with open(tmp_p, "wb") as bf:
                        bf.write(data)
                    os.replace(tmp_p, bin_p)
                    with open(meta_p, "w", encoding="utf-8") as mf:
                        mf.write(ctype or "audio/mpeg")
                    _prune_disk_audio_cache()
                except Exception:
                    pass
        _prefetch_pool.submit(_save_disk)


def hls_cache_delete(track_id: str) -> None:
    with _cache_lock:
        _hls_audio_cache.pop(track_id, None)
    bin_p, meta_p = _disk_cache_paths(track_id)
    for p in (bin_p, meta_p):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


def guess_hls_audio_mime(ext: str, sample_url: str = "", header_ctype: str = "") -> str:
    h = (header_ctype or "").split(";")[0].strip().lower()
    if h.startswith("audio/") and "mpegurl" not in h:
        return h
    u = (sample_url or "").split("?")[0].lower()
    if u.endswith(".mp3") or ext == "mp3":
        return "audio/mpeg"
    if u.endswith((".opus", ".ogg")) or ext in ("opus", "ogg"):
        return "audio/ogg"
    if u.endswith((".m4a", ".mp4", ".m4s")) or ext in ("m4a", "mp4"):
        return "audio/mp4"
    if u.endswith(".aac") or ext == "aac":
        return "audio/aac"
    return "audio/mpeg"


def parse_m3u8_segments(
    manifest_text: str, base_url: str, headers: dict, depth: int = 0
) -> tuple[str | None, list[str]]:
    lines = [ln.strip() for ln in manifest_text.splitlines() if ln.strip()]
    if depth < 3 and any(ln.startswith("#EXT-X-STREAM-INF") for ln in lines):
        variant_url = None
        for idx, ln in enumerate(lines):
            if ln.startswith("#EXT-X-STREAM-INF"):
                for nxt in lines[idx + 1 :]:
                    if not nxt.startswith("#"):
                        variant_url = urllib.parse.urljoin(base_url, nxt)
                        break
                if variant_url:
                    break
        if variant_url:
            r = HTTP_SESSION.get(variant_url, headers=headers, timeout=(10, 20))
            if r.status_code < 400:
                return parse_m3u8_segments(r.text, variant_url, headers, depth + 1)

    init_url = None
    segments: list[str] = []
    for ln in lines:
        if ln.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', ln)
            if m:
                init_url = urllib.parse.urljoin(base_url, m.group(1).strip())
        elif not ln.startswith("#"):
            segments.append(urllib.parse.urljoin(base_url, ln))
    return init_url, segments


def serve_bytes_with_range(data: bytes, content_type: str, range_header: str | None) -> Response:
    total = len(data)
    base_headers = {
        "Content-Type": content_type,
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
    }
    if not range_header:
        base_headers["Content-Length"] = str(total)
        return Response(data, status=200, headers=base_headers)

    m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
    if not m:
        base_headers["Content-Length"] = str(total)
        return Response(data, status=200, headers=base_headers)

    start_s, end_s = m.group(1), m.group(2)
    if start_s == "" and end_s != "":
        suffix = int(end_s)
        start = max(0, total - suffix)
        end = total - 1
    else:
        start = int(start_s) if start_s else 0
        end = int(end_s) if end_s else total - 1

    if total == 0 or start >= total or start > end:
        return Response(status=416, headers={"Content-Range": f"bytes */{total}"})

    end = min(end, total - 1)
    chunk = data[start : end + 1]
    base_headers["Content-Length"] = str(len(chunk))
    base_headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    return Response(chunk, status=206, headers=base_headers)


def fetch_hls_manifest_and_segments(
    track_id: str, meta: dict, force_refresh: bool, source_url: str
) -> tuple[dict, str | None, list[str]]:
    req_headers = dict(meta.get("headers") or {})
    if "User-Agent" not in req_headers:
        req_headers["User-Agent"] = HTTP_SESSION.headers["User-Agent"]

    r = HTTP_SESSION.get(meta["url"], headers=req_headers, timeout=(10, 20))
    if r.status_code in (403, 410) and not force_refresh:
        cache_delete(_stream_cache, track_id)
        meta = extract_stream_info(track_id, force_refresh=True, source_url=source_url)
        req_headers = dict(meta.get("headers") or {})
        if "User-Agent" not in req_headers:
            req_headers["User-Agent"] = HTTP_SESSION.headers["User-Agent"]
        r = HTTP_SESSION.get(meta["url"], headers=req_headers, timeout=(10, 20))

    if r.status_code >= 400:
        raise RuntimeError(f"HLS-источник вернул HTTP {r.status_code}")

    init_url, segments = parse_m3u8_segments(r.text, meta["url"], req_headers)
    if not segments:
        raise RuntimeError("HLS-манифест не содержит аудиосегментов")
    return meta, init_url, segments


def assemble_hls_audio(
    track_id: str, meta: dict, init_url: str | None, segments: list[str]
) -> tuple[bytes, str]:
    seg_headers = {"User-Agent": HTTP_SESSION.headers["User-Agent"]}
    urls = ([init_url] if init_url else []) + segments
    results: list[bytes | None] = [None] * len(urls)
    first_ctype = ""

    def _download(idx_url: tuple[int, str]) -> tuple[int, bytes, str]:
        idx, u = idx_url
        last_err = None
        for attempt in range(2):
            try:
                resp = HTTP_SESSION.get(u, headers=seg_headers, timeout=(10, 25))
                if resp.status_code < 400:
                    return idx, resp.content, resp.headers.get("Content-Type", "")
                last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = str(exc)
            if attempt == 0:
                time.sleep(0.25)
        raise RuntimeError(f"Сегмент {idx}: {last_err}")

    with ThreadPoolExecutor(max_workers=12) as pool:
        for idx, content, ct in pool.map(_download, enumerate(urls)):
            results[idx] = content
            if idx == 0 and ct:
                first_ctype = ct

    assembled = b"".join(part for part in results if part)
    if not assembled:
        raise RuntimeError("Пустой аудиопоток после сборки HLS")
    ctype = guess_hls_audio_mime(meta.get("ext", ""), segments[0], first_ctype)
    hls_cache_set(track_id, assembled, ctype)
    return assembled, ctype



# ==============================================================================
# LRCLIB SYNCED LYRICS (KARAOKE LRC PARSER)
# ==============================================================================


LRC_LINE_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?\]")


def parse_lrc_lines(synced_text: str) -> list[dict]:
    if not synced_text:
        return []
    parsed = []
    for raw_line in synced_text.splitlines():
        matches = list(LRC_LINE_RE.finditer(raw_line))
        if not matches:
            continue
        lyric_part = LRC_LINE_RE.sub("", raw_line).strip()
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac = m.group(3) or "0"
            ms = int(frac.ljust(3, "0")[:3])
            t_sec = round(mins * 60 + secs + ms / 1000.0, 3)
            parsed.append({"time": t_sec, "text": lyric_part or "♪"})
    parsed.sort(key=lambda x: x["time"])
    return parsed


def clean_track_title_for_lrc(title: str) -> str:
    t = re.sub(r"\((?:official|lyric|audio|video|mv|prod\.|feat\.|ft\.)[^)]*\)", "", title, flags=re.I)
    t = re.sub(r"\[(?:official|lyric|audio|video|mv|prod\.|feat\.|ft\.)[^\]]*\]", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()



def build_estimated_sync_lines(plain_text: str, duration: int) -> list[dict]:
    """Более точный авто-такт: учитывает реальное музыкальное вступление (11–22с) и паузы между куплетами."""
    if not plain_text or not plain_text.strip():
        return []
    raw_lines = [ln.strip() for ln in plain_text.splitlines()]
    entries: list[tuple[str, float]] = []
    prev_blank = False
    for ln in raw_lines:
        if not ln:
            if entries and not prev_blank:
                # Пауза между куплетом и припевом обычно заметная
                entries[-1] = (entries[-1][0], entries[-1][1] + 28.0)
            prev_blank = True
            continue
        prev_blank = False
        # Базовый вес строки + её длина (чтобы короткие строки не пролетали слишком быстро)
        weight = 16.0 + float(len(ln)) * 0.85
        entries.append((ln, weight))

    if not entries:
        return []

    dur = float(duration if duration and duration >= 25 else max(110, len(entries) * 4.2))
    # Реалистичное вступление (~14% трека, обычно 11–22 секунды) — убирает спешку на старте!
    start_t = min(22.0, max(10.5, dur * 0.145))
    end_t = max(start_t + 16.0, dur * 0.945)
    span = end_t - start_t
    total_w = sum(w for _, w in entries) or 1.0

    result = []
    acc = 0.0
    for text, w in entries:
        t_sec = round(start_t + (acc / total_w) * span, 2)
        result.append({"time": t_sec, "text": text})
        acc += w
    return result


def fetch_ym_synced_lyrics(track_id: str, title: str = "", artist: str = "") -> dict | None:
    """Получает официальные синхронизированные LRC-тексты из Яндекс Музыки (track.get_lyrics('LRC'))."""
    client = get_ym_client()
    if client is None:
        return None

    ym_num_id = ""
    if track_id.startswith("ym_"):
        ym_num_id = track_id[3:].split(":")[0].strip()
    elif title:
        try:
            q = f"{artist} {title}".strip()
            hits = search_ym_tracks(q, limit=2)
            if hits:
                ym_num_id = hits[0]["id"][3:].split(":")[0].strip()
        except Exception:
            return None

    if not ym_num_id:
        return None

    for fmt in ("LRC", "TEXT"):
        try:
            lyr_obj = None
            if hasattr(client, "tracks_lyrics"):
                try:
                    lyr_obj = client.tracks_lyrics(ym_num_id, fmt)
                except TypeError:
                    lyr_obj = client.tracks_lyrics(ym_num_id, format=fmt)
            if lyr_obj is None:
                trks = client.tracks([ym_num_id])
                if trks and hasattr(trks[0], "get_lyrics"):
                    lyr_obj = trks[0].get_lyrics(fmt)
            if lyr_obj is None:
                continue

            raw_text = ""
            if hasattr(lyr_obj, "fetch_lyrics"):
                raw_text = lyr_obj.fetch_lyrics() or ""
            elif getattr(lyr_obj, "download_url", None):
                r = HTTP_SESSION.get(lyr_obj.download_url, timeout=6)
                if r.status_code == 200:
                    r.encoding = "utf-8"
                    raw_text = r.text or ""

            if not raw_text or not raw_text.strip():
                continue

            lines = parse_lrc_lines(raw_text)
            if lines:
                return {
                    "found": True,
                    "synced": True,
                    "estimated": False,
                    "lines": lines,
                    "lyrics": re.sub(LRC_LINE_RE, "", raw_text).strip(),
                    "instrumental": False,
                    "source": "Яндекс Музыка · Sync",
                }
            if fmt == "TEXT":
                return {
                    "found": True,
                    "synced": False,
                    "estimated": False,
                    "lines": [],
                    "lyrics": raw_text.strip(),
                    "instrumental": False,
                    "source": "Яндекс Музыка",
                }
        except Exception:
            continue
    return None


def fetch_lrclib_lyrics(title: str, artist: str, album: str = "", duration: int = 0) -> dict | None:
    clean_title = clean_track_title_for_lrc(title)
    primary_artist = re.split(r",|&|feat\.|ft\.|×| x ", artist, maxsplit=1, flags=re.I)[0].strip()
    headers = {"User-Agent": "RiftMusicPlayer/5.0 (https://github.com/rift-player)"}

    # 1. Точное совпадение /api/get
    if clean_title and primary_artist:
        try:
            params = {"track_name": clean_title, "artist_name": primary_artist}
            if album and album not in ("Bilibili", "Radio Browser"):
                params["album_name"] = album
            if duration and 1 <= duration <= 3600:
                params["duration"] = int(duration)
            r = HTTP_SESSION.get("https://lrclib.net/api/get", params=params, headers=headers, timeout=6)
            if r.status_code == 200:
                rec = r.json() or {}
                synced = rec.get("syncedLyrics") or ""
                plain = rec.get("plainLyrics") or ""
                if synced or plain or rec.get("instrumental"):
                    lines = parse_lrc_lines(synced)
                    return {
                        "found": bool(lines or plain.strip() or rec.get("instrumental")),
                        "synced": bool(lines),
                        "lines": lines,
                        "lyrics": plain or re.sub(LRC_LINE_RE, "", synced).strip(),
                        "instrumental": bool(rec.get("instrumental")),
                        "source": "LRCLIB · Sync" if lines else "LRCLIB",
                    }
        except Exception:
            pass

    # 2. Поиск /api/search с ранжированием (приоритет syncedLyrics и совпадению длительности)
    q = f"{primary_artist} {clean_title}".strip() or f"{artist} {title}".strip()
    if not q:
        return None
    try:
        r = HTTP_SESSION.get("https://lrclib.net/api/search", params={"q": q}, headers=headers, timeout=6)
        if r.status_code != 200:
            return None
        candidates = r.json() or []
        if not isinstance(candidates, list) or not candidates:
            return None

        def _score(cand: dict) -> float:
            sc = 0.0
            if cand.get("syncedLyrics"):
                sc += 50.0
            elif cand.get("plainLyrics"):
                sc += 15.0
            cname = str(cand.get("trackName") or "").lower()
            cart = str(cand.get("artistName") or "").lower()
            if clean_title.lower() in cname or cname in clean_title.lower():
                sc += 25.0
            if primary_artist.lower() and (primary_artist.lower() in cart or cart in primary_artist.lower()):
                sc += 25.0
            cdur = int(cand.get("duration") or 0)
            if duration and cdur:
                diff = abs(cdur - duration)
                if diff <= 3:
                    sc += 20.0
                elif diff <= 10:
                    sc += 10.0
                elif diff > 45:
                    sc -= 20.0
            return sc

        candidates.sort(key=_score, reverse=True)
        best = candidates[0]
        synced = best.get("syncedLyrics") or ""
        plain = best.get("plainLyrics") or ""
        lines = parse_lrc_lines(synced)
        if lines or plain.strip() or best.get("instrumental"):
            return {
                "found": True,
                "synced": bool(lines),
                "lines": lines,
                "lyrics": plain or re.sub(LRC_LINE_RE, "", synced).strip(),
                "instrumental": bool(best.get("instrumental")),
                "source": "LRCLIB · Sync" if lines else "LRCLIB",
            }
    except Exception:
        pass
    return None


# ==============================================================================
# SMART TASTE ENGINE (АНАЛИЗ ПОХОЖИХ ПРОСЛУШИВАНИЙ И ПОДБОР В ВАЙБ)
# ==============================================================================


def normalize_artist_key(artist: str) -> str:
    primary = re.split(r",|&|feat\.|ft\.|×| x |\|", str(artist or ""), maxsplit=1, flags=re.I)[0]
    cleaned = re.sub(r"[^a-zа-яё0-9\s]+", "", primary.lower()).strip()
    return cleaned[:64]


def record_taste_signal(track: dict, event_type: str) -> None:
    tid = str(track.get("id") or "").strip()
    artist_raw = str(track.get("artist") or "").strip()
    if not tid or not artist_raw or track.get("source") == "radio":
        return
    artist_norm = normalize_artist_key(artist_raw)
    if not artist_norm:
        return

    weights = {
        "play": 1.0,
        "engaged": 2.5,
        "complete": 3.0,
        "like": 4.0,
        "skip": -1.8,
        "dislike": -5.0,
    }
    score = weights.get(event_type, 1.0)
    now = time.time()

    with get_db() as conn:
        upsert_track(conn, track)
        # Если положительный сигнал — связываем с предыдущим позитивно прослушанным артистом сессии (co-occurrence)
        if score > 0:
            prev = conn.execute(
                """
                SELECT artist_norm FROM taste_signals
                WHERE score > 0 AND artist_norm != ? AND created_at > ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (artist_norm, now - 1800),
            ).fetchone()
            if prev:
                a, b = sorted((artist_norm, prev["artist_norm"]))
                conn.execute(
                    """
                    INSERT INTO taste_pairs (artist_a, artist_b, weight, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(artist_a, artist_b) DO UPDATE SET
                        weight = taste_pairs.weight + excluded.weight,
                        updated_at = excluded.updated_at
                    """,
                    (a, b, 1.0 if event_type == "play" else 2.0, now),
                )

        conn.execute(
            """
            INSERT INTO taste_signals (track_id, artist_norm, artist_display, title, source, score, event_type, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tid,
                artist_norm,
                artist_raw[:80],
                str(track.get("title") or "")[:120],
                str(track.get("source") or "ytm"),
                score,
                event_type,
                now,
            ),
        )
        # Храним последние 1500 сигналов
        conn.execute(
            """
            DELETE FROM taste_signals WHERE id NOT IN (
                SELECT id FROM taste_signals ORDER BY created_at DESC LIMIT 1500
            )
            """
        )


def compute_taste_profile() -> dict:
    now = time.time()
    recent_cut = now - 86400 * 14
    skip_cut = now - 86400 * 2
    session_cut = now - 3600 * 4

    with get_db() as conn:
        artist_rows = conn.execute(
            """
            SELECT artist_norm,
                   MAX(artist_display) AS display,
                   SUM(score) AS total_score,
                   COUNT(*) AS events
            FROM taste_signals
            WHERE created_at > ?
            GROUP BY artist_norm
            HAVING total_score > 0.5
            ORDER BY total_score DESC
            LIMIT 12
            """,
            (recent_cut,),
        ).fetchall()

        session_rows = conn.execute(
            """
            SELECT track_id, artist_norm, artist_display, title, source, SUM(score) AS s
            FROM taste_signals
            WHERE created_at > ? AND score > 0
            GROUP BY track_id
            ORDER BY MAX(created_at) DESC
            LIMIT 8
            """,
            (session_cut,),
        ).fetchall()

        seed_rows = conn.execute(
            """
            SELECT ts.track_id, ts.artist_norm, ts.artist_display, ts.title, ts.source,
                   SUM(ts.score) AS total_score
            FROM taste_signals ts
            WHERE ts.created_at > ?
            GROUP BY ts.track_id
            HAVING total_score >= 1.0
            ORDER BY total_score DESC, MAX(ts.created_at) DESC
            LIMIT 10
            """,
            (recent_cut,),
        ).fetchall()

        skipped_rows = conn.execute(
            """
            SELECT DISTINCT track_id FROM taste_signals
            WHERE event_type IN ('skip', 'dislike') AND created_at > ?
            UNION
            SELECT track_id FROM dislikes
            """,
            (skip_cut,),
        ).fetchall()

        session_list = [dict(r) for r in session_rows]
        if not session_list and not seed_rows:
            hist_seeds = conn.execute(
                """
                SELECT t.id AS track_id, t.artist AS artist_display, t.title, t.source
                FROM history h JOIN tracks t ON t.id = h.track_id
                WHERE t.source != 'radio'
                ORDER BY h.played_at DESC LIMIT 6
                """
            ).fetchall()
            like_seeds = conn.execute(
                """
                SELECT t.id AS track_id, t.artist AS artist_display, t.title, t.source
                FROM likes l JOIN tracks t ON t.id = l.track_id
                WHERE t.source != 'radio'
                ORDER BY l.added_at DESC LIMIT 6
                """
            ).fetchall()
            for r in list(hist_seeds) + list(like_seeds):
                anorm = normalize_artist_key(r["artist_display"])
                if anorm:
                    session_list.append(
                        {
                            "track_id": r["track_id"],
                            "artist_norm": anorm,
                            "artist_display": r["artist_display"],
                            "title": r["title"],
                            "source": r["source"],
                            "s": 2.0,
                        }
                    )

        top_norms = [r["artist_norm"] for r in artist_rows[:5]]
        related_pairs = []
        if top_norms:
            placeholders = ",".join("?" for _ in top_norms)
            pair_rows = conn.execute(
                f"""
                SELECT artist_a, artist_b, weight FROM taste_pairs
                WHERE artist_a IN ({placeholders}) OR artist_b IN ({placeholders})
                ORDER BY weight DESC LIMIT 12
                """,
                top_norms + top_norms,
            ).fetchall()
            related_pairs = [dict(r) for r in pair_rows]

    return {
        "top_artists": [
            {"norm": r["artist_norm"], "name": r["display"], "score": round(r["total_score"], 1)}
            for r in artist_rows
        ],
        "session_tracks": session_list,
        "seed_tracks": [dict(r) for r in seed_rows],
        "skipped_ids": {r["track_id"] for r in skipped_rows},
        "related_pairs": related_pairs,
    }


def enforce_artist_variety(tracks: list[dict], max_per_artist: int = 2, limit: int = 12) -> list[dict]:
    """Гарантирует разнообразие: не больше max_per_artist треков одного исполнителя подряд/в выдаче."""
    counts: dict[str, int] = {}
    out: list[dict] = []
    overflow: list[dict] = []
    seen_ids: set[str] = set()
    for t in tracks:
        tid = t.get("id")
        if not tid or tid in seen_ids:
            continue
        if t.get("source") not in ("ym", "ytm", "sc"):
            continue
        seen_ids.add(tid)
        akey = normalize_artist_key(t.get("artist", "")) or tid
        if counts.get(akey, 0) < max_per_artist:
            counts[akey] = counts.get(akey, 0) + 1
            out.append(t)
        else:
            overflow.append(t)
        if len(out) >= limit:
            break
    if len(out) < limit:
        for t in overflow:
            out.append(t)
            if len(out) >= limit:
                break
    return out[:limit]


def apply_ym_rotor_settings(
    client,
    station: str = "user:onyourwave",
    mood_energy: str = "all",
    diversity: str = "default",
    language: str = "any",
) -> None:
    """Применяет реальные настройки Моей волны Яндекс Музыки (Незнакомое / Любимое / Популярное, Настроение, Язык)."""
    if client is None or not hasattr(client, "rotor_station_settings2"):
        return
    valid_mood = {"all", "active", "fun", "calm", "sad"}
    valid_div = {"default", "favorite", "discover", "popular"}
    valid_lang = {"any", "russian", "not-russian"}
    m = mood_energy if mood_energy in valid_mood else "all"
    d = diversity if diversity in valid_div else "default"
    lang = language if language in valid_lang else "any"
    try:
        client.rotor_station_settings2(
            station=station,
            mood_energy=m,
            diversity=d,
            language=lang,
            type_="rotor",
        )
    except TypeError:
        try:
            client.rotor_station_settings2(station, m, d, lang)
        except Exception:
            pass
    except Exception:
        pass


def fetch_ym_station_batch(
    client,
    station: str = "user:onyourwave",
    limit: int = 10,
    excluded: set[str] | None = None,
    queue: str | None = None,
    diversity: str = "default",
    mood_energy: str = "all",
    language: str = "any",
    max_per_artist: int = 2,
) -> list[dict]:
    """Забирает свежую партию треков со станции Яндекс Музыки с применением настроек волны."""
    apply_ym_rotor_settings(client, station, mood_energy, diversity, language)
    seen = set(excluded or set())
    try:
        with get_db() as conn:
            for dr in conn.execute("SELECT track_id FROM dislikes").fetchall():
                seen.add(dr["track_id"])
            if diversity == "discover":
                for hr in conn.execute("SELECT DISTINCT track_id FROM history").fetchall():
                    seen.add(hr["track_id"])
                for lr in conn.execute("SELECT track_id FROM likes").fetchall():
                    seen.add(lr["track_id"])
    except Exception:
        pass

    collected: list[dict] = []
    cur_q = queue or None
    for _ in range(3):
        try:
            res = client.rotor_station_tracks(station, settings2=True, queue=cur_q)
        except Exception:
            break
        seq = getattr(res, "sequence", []) or []
        batch = normalize_ym_tracks(seq)
        if not batch:
            break
        for t in batch:
            if t["id"] not in seen:
                seen.add(t["id"])
                collected.append(t)
        last_id = batch[-1]["id"]
        cur_q = last_id[3:] if last_id.startswith("ym_") else None
        if len(collected) >= limit * 2:
            break

    varied = enforce_artist_variety(collected, max_per_artist=max_per_artist, limit=limit)
    save_tracks_bulk(varied)
    return varied


def resolve_ym_track_id_for_wave(client, track_id: str = "", title: str = "", artist: str = "") -> str | None:
    """Находит числовой ID трека в Яндекс Музыке для запуска волны track:<id>."""
    if track_id.startswith("ym_"):
        return track_id[3:].split(":")[0].strip() or None
    q = f"{artist} {title}".strip()
    if not q and track_id:
        with get_db() as conn:
            row = conn.execute("SELECT artist, title FROM tracks WHERE id = ?", (track_id,)).fetchone()
            if row:
                q = f"{row['artist']} {row['title']}".strip()
    if not q:
        return None
    try:
        s = client.search(q, type_="track", page=0)
        res = getattr(getattr(s, "tracks", None), "results", None) or []
        if res and getattr(res[0], "id", None):
            return str(res[0].id)
    except Exception:
        pass
    return None


def resolve_ym_artist_id_for_wave(client, artist_id: str = "", artist_name: str = "") -> tuple[str | None, str]:
    """Находит числовой ID исполнителя в Яндекс Музыке для запуска волны artist:<id>."""
    if artist_id.startswith("ym_"):
        num = artist_id[3:].strip()
        if num.isdigit():
            return num, artist_name
    primary = re.split(r",|&|feat\.|ft\.|×| x ", str(artist_name or ""), maxsplit=1, flags=re.I)[0].strip()
    if not primary:
        return None, ""
    try:
        s = client.search(primary, type_="artist", page=0)
        res = getattr(getattr(s, "artists", None), "results", None) or []
        if res and getattr(res[0], "id", None):
            return str(res[0].id), str(getattr(res[0], "name", None) or primary)
    except Exception:
        pass
    try:
        s2 = client.search(primary, type_="track", page=0)
        tres = getattr(getattr(s2, "tracks", None), "results", None) or []
        for tr in tres:
            arts = getattr(tr, "artists", None) or []
            if arts and getattr(arts[0], "id", None):
                return str(arts[0].id), str(getattr(arts[0], "name", None) or primary)
    except Exception:
        pass
    return None, primary


def build_smart_recommendations(
    limit: int = 12,
    exclude_ids: set[str] | None = None,
    diversity: str = "default",
    mood_energy: str = "all",
    language: str = "any",
) -> dict:
    profile = compute_taste_profile()
    excluded = set(profile["skipped_ids"])
    if exclude_ids:
        excluded |= set(exclude_ids)
    top_artists = profile["top_artists"]
    affinity_map = {a["norm"]: float(a["score"]) for a in top_artists}

    # Дедупликация имён артистов в плашке вайба (без повторов вроде madk1d, madk1d!)
    vibe_seen: set[str] = set()
    vibe_names: list[str] = []
    for a in top_artists:
        nk = normalize_artist_key(a["name"])
        if nk and nk not in vibe_seen:
            vibe_seen.add(nk)
            primary_disp = re.split(r",|&|feat\.|ft\.", a["name"], maxsplit=1, flags=re.I)[0].strip()
            vibe_names.append(primary_disp or a["name"])
        if len(vibe_names) >= 4:
            break

    # 1. Если подключена Яндекс Музыка — главная основа вайба это РЕАЛЬНАЯ Моя волна ЯМ (320k) с разнообразием!
    ym_client = get_ym_client()
    if ym_client is not None:
        ym_tracks = fetch_ym_station_batch(
            ym_client,
            station="user:onyourwave",
            limit=limit,
            excluded=excluded,
            diversity=diversity,
            mood_energy=mood_energy,
            language=language,
            max_per_artist=1 if limit <= 12 else 2,
        )
        if ym_tracks:
            if not vibe_names:
                for t in ym_tracks:
                    nk = normalize_artist_key(t["artist"])
                    if nk and nk not in vibe_seen:
                        vibe_seen.add(nk)
                        vibe_names.append(re.split(r",|&", t["artist"], maxsplit=1)[0].strip())
                    if len(vibe_names) >= 4:
                        break
            div_labels = {
                "discover": "Незнакомое · ЯМ",
                "favorite": "Любимое · ЯМ",
                "popular": "Популярное · ЯМ",
                "default": "Моя волна · ЯМ",
            }
            tag = div_labels.get(diversity, "Моя волна · ЯМ")
            reason = f"{tag}: {', '.join(vibe_names[:4])}" if vibe_names else tag
            return {
                "tracks": ym_tracks,
                "vibe_artists": vibe_names,
                "reason": reason,
            }

    # 2. Фолбэк через YouTube Music (строго без повторов одного артиста)
    seed_candidates = profile["session_tracks"][:4] + profile["seed_tracks"][:6]
    seen_seed_ids = set()
    chosen_seeds = []
    for s in seed_candidates:
        if s.get("source") not in ("ym", "ytm", "sc"):
            continue
        if s["track_id"] not in seen_seed_ids:
            seen_seed_ids.add(s["track_id"])
            chosen_seeds.append(s)
        if len(chosen_seeds) >= 4:
            break

    if not chosen_seeds:
        return {"tracks": [], "vibe_artists": [], "reason": ""}

    ytm = get_ytm()
    known_artists = {a["norm"] for a in top_artists}
    pool_tracks: dict[str, tuple[dict, float]] = {}

    def _fetch_seed(seed_item: dict) -> list[dict]:
        out = []
        vid = resolve_ytm_seed_for_track(
            seed_item["track_id"], f"{seed_item['artist_display']} {seed_item['title']}"
        )
        if vid:
            try:
                wp = ytm.get_watch_playlist(videoId=vid, limit=24, radio=True) or {}
                for it in wp.get("tracks") or []:
                    t = normalize_ytm_track(it)
                    if t:
                        out.append(t)
            except Exception:
                pass
        return out

    futures = [_search_pool.submit(_fetch_seed, sd) for sd in chosen_seeds]
    for fut in futures:
        try:
            for t in fut.result(timeout=12):
                tid = t["id"]
                if tid in excluded:
                    continue
                anorm = normalize_artist_key(t["artist"])
                if diversity == "discover" and anorm in known_artists:
                    rank = 2.0 + random.uniform(0, 2.0)
                else:
                    rank = 10.0 + affinity_map.get(anorm, 0.0) * 0.9 + random.uniform(0, 5.0)
                if tid in pool_tracks:
                    prev_t, prev_r = pool_tracks[tid]
                    pool_tracks[tid] = (prev_t, prev_r + 6.0)
                else:
                    pool_tracks[tid] = (t, rank)
        except Exception:
            pass

    ranked = sorted(pool_tracks.values(), key=lambda kv: kv[1], reverse=True)
    result_tracks = enforce_artist_variety([t for t, _ in ranked], max_per_artist=1, limit=limit)
    save_tracks_bulk(result_tracks)

    if not vibe_names:
        for s in chosen_seeds:
            nk = normalize_artist_key(s["artist_display"])
            if nk and nk not in vibe_seen:
                vibe_seen.add(nk)
                vibe_names.append(re.split(r",|&", s["artist_display"], maxsplit=1)[0].strip())
    reason = f"Подобрано под твой вайб: {', '.join(vibe_names[:4])}" if vibe_names else ""
    return {
        "tracks": result_tracks,
        "vibe_artists": vibe_names,
        "reason": reason,
    }


# ==============================================================================
# YTMUSIC & YT-DLP INTEGRATIONS (NO API KEYS)
# ==============================================================================


def get_ytm() -> YTMusic:
    global _ytm_instance
    with _ytm_lock:
        if _ytm_instance is None:
            _ytm_instance = YTMusic()
        return _ytm_instance


def parse_duration_seconds(val) -> int:
    if isinstance(val, (int, float)):
        return max(0, int(val))
    if isinstance(val, str):
        parts = [p for p in val.strip().split(":") if p.isdigit()]
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    return 0


def best_thumbnail(thumbs) -> str:
    if isinstance(thumbs, str):
        return thumbs
    if not isinstance(thumbs, list) or not thumbs:
        return ""
    valid = [t for t in thumbs if isinstance(t, dict) and t.get("url")]
    if not valid:
        return ""
    valid.sort(key=lambda t: int(t.get("width") or 0))
    url = valid[-1]["url"]
    if "lh3.googleusercontent.com" in url:
        url = re.sub(r"=w\d+-h\d+[^&]*", "=w544-h544-l90-rj", url)
    return url


def normalize_ytm_track(item: dict, fallback_cover: str = "", fallback_album: str = "") -> dict | None:
    if not isinstance(item, dict):
        return None
    vid = item.get("videoId")
    if not vid:
        return None

    artists_raw = item.get("artists") or []
    artist_names = []
    artist_id = ""
    if isinstance(artists_raw, list):
        for a in artists_raw:
            if isinstance(a, dict):
                name = a.get("name")
                if name:
                    artist_names.append(name)
                if not artist_id and a.get("id"):
                    artist_id = str(a["id"])
            elif isinstance(a, str) and a:
                artist_names.append(a)
    elif isinstance(artists_raw, str):
        artist_names.append(artists_raw)

    album_raw = item.get("album")
    album_name = fallback_album
    album_id = ""
    if isinstance(album_raw, dict):
        album_name = album_raw.get("name") or fallback_album
        album_id = str(album_raw.get("id") or "")
    elif isinstance(album_raw, str):
        album_name = album_raw

    duration = parse_duration_seconds(
        item.get("duration_seconds")
        or item.get("duration")
        or item.get("length")
        or 0
    )

    cover = (
        best_thumbnail(item.get("thumbnails") or item.get("thumbnail"))
        or fallback_cover
        or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    )

    return {
        "id": str(vid),
        "source": "ytm",
        "title": item.get("title") or "Без названия",
        "artist": ", ".join(artist_names) or "Неизвестный исполнитель",
        "album": album_name or "",
        "duration": duration,
        "cover": cover,
        "webpage_url": f"https://music.youtube.com/watch?v={vid}",
        "artist_id": artist_id,
        "album_id": album_id,
    }


def normalize_ytm_artist(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    bid = item.get("browseId") or item.get("id")
    name = item.get("artist") or item.get("title") or item.get("name")
    if not bid or not name:
        return None
    return {
        "id": str(bid),
        "name": str(name),
        "subscribers": str(item.get("subscribers") or ""),
        "cover": best_thumbnail(item.get("thumbnails")),
    }


def normalize_ytm_album(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    bid = item.get("browseId") or item.get("id")
    title = item.get("title")
    if not bid or not title:
        return None
    artists_raw = item.get("artists") or []
    artists = ", ".join(
        a.get("name", "") for a in artists_raw if isinstance(a, dict) and a.get("name")
    )
    return {
        "id": str(bid),
        "title": str(title),
        "artist": artists or str(item.get("type") or "Альбом"),
        "year": str(item.get("year") or ""),
        "cover": best_thumbnail(item.get("thumbnails")),
    }


def resolve_track_target_url(track_id: str, fallback_url: str = "") -> str:
    if fallback_url and fallback_url.startswith(("http://", "https://")):
        return fallback_url
    return f"https://music.youtube.com/watch?v={track_id}"


def extract_stream_info(track_id: str, force_refresh: bool = False, source_url: str = "") -> dict:
    if not force_refresh:
        cached = cache_get(_stream_cache, track_id)
        if cached:
            return cached

    if track_id.startswith("ym_"):
        stream_meta = extract_ym_stream_info(track_id)
        cache_set(_stream_cache, track_id, stream_meta, STREAM_CACHE_TTL)
        return stream_meta

    if track_id.startswith("sc_"):
        stream_meta = extract_sc_stream_info(track_id, source_url=source_url)
        cache_set(_stream_cache, track_id, stream_meta, STREAM_CACHE_TTL)
        return stream_meta

    target_url = resolve_track_target_url(track_id, source_url)
    fmt = (
        "bestaudio[ext=m4a][protocol^=http][protocol!=m3u8_native][protocol!=m3u8]/"
        "bestaudio[protocol^=http][protocol!=m3u8_native][protocol!=m3u8]/"
        "bestaudio[ext=m4a]/bestaudio/best"
    )

    def _run_extract(fast_yt_client: bool = True):
        opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "no_check_formats": True,
            "geo_bypass": True,
            "socket_timeout": 10,
            "retries": 1,
            "nocheckcertificate": True,
            "format": fmt,
        }
        if fast_yt_client:
            opts["extractor_args"] = {
                "youtube": {
                    "player_client": ["android_vr", "android", "ios"],
                    "skip": ["hls", "dash", "translated_subs"],
                }
            }
        else:
            opts["extractor_args"] = {"youtube": {"skip": ["translated_subs", "dash"]}}
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(target_url, download=False)

    try:
        info = _run_extract(fast_yt_client=True)
    except Exception:
        info = _run_extract(fast_yt_client=False)

    if not info:
        raise RuntimeError("Не удалось извлечь информацию о потоке")
    if "entries" in info and info["entries"]:
        info = info["entries"][0]

    direct_url = info.get("url")
    http_headers = dict(info.get("http_headers") or {})
    ext = info.get("ext") or "m4a"
    protocol = str(info.get("protocol") or "")

    if not direct_url:
        formats = info.get("formats") or []
        audio_formats = [
            f
            for f in formats
            if f.get("url") and f.get("acodec") not in (None, "none")
        ]
        progressive = [
            f
            for f in audio_formats
            if "m3u8" not in str(f.get("protocol") or "")
        ]
        chosen_pool = progressive or audio_formats or formats
        if not chosen_pool:
            raise RuntimeError("Аудиопоток недоступен")
        chosen = max(chosen_pool, key=lambda f: float(f.get("abr") or f.get("tbr") or 0))
        direct_url = chosen["url"]
        http_headers = dict(chosen.get("http_headers") or http_headers)
        ext = chosen.get("ext") or ext
        protocol = str(chosen.get("protocol") or protocol)

    mime_map = {
        "m4a": "audio/mp4",
        "mp4": "audio/mp4",
        "webm": "audio/webm",
        "opus": "audio/webm",
        "mp3": "audio/mpeg",
        "ogg": "audio/ogg",
        "aac": "audio/aac",
    }

    is_hls = "m3u8" in protocol or ".m3u8" in direct_url.lower()
    stream_meta = {
        "url": direct_url,
        "headers": http_headers,
        "ext": ext,
        "content_type": mime_map.get(ext, "audio/mpeg") if is_hls else mime_map.get(ext, "audio/mp4"),
        "is_hls": is_hls,
        "duration": parse_duration_seconds(info.get("duration") or 0),
    }
    cache_set(_stream_cache, track_id, stream_meta, STREAM_CACHE_TTL)
    return stream_meta


def resolve_ytm_seed_for_track(track_id: str, query_hint: str = "") -> str | None:
    if track_id and not track_id.startswith(("ym_", "sc_")):
        return track_id
    q = query_hint.strip()
    if not q and track_id:
        with get_db() as conn:
            row = conn.execute(
                "SELECT title, artist FROM tracks WHERE id = ?", (track_id,)
            ).fetchone()
            if row:
                q = f"{row['artist']} {row['title']}"
    if not q:
        return None
    try:
        res = get_ytm().search(q, filter="songs", limit=3) or []
        for item in res:
            if item.get("videoId"):
                return str(item["videoId"])
    except Exception:
        pass
    return None


# ==============================================================================
# API ROUTES (YANDEX MUSIC)
# ==============================================================================


@app.route("/api/ym/status")
def api_ym_status():
    client = get_ym_client()
    if client is None:
        return jsonify({"enabled": False, "error": _ym_error or ""})
    login = ""
    try:
        acc = getattr(getattr(client, "me", None), "account", None)
        login = getattr(acc, "login", "") or getattr(acc, "display_name", "") or ""
    except Exception:
        pass
    return jsonify({"enabled": True, "account": login})


@app.route("/api/ym/wave")
def api_ym_wave():
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "error": _ym_error or "Яндекс Музыка не подключена"}), 503
    station = request.args.get("station", "user:onyourwave").strip() or "user:onyourwave"
    diversity = request.args.get("diversity", "default").strip() or "default"
    mood_energy = request.args.get("mood_energy", "all").strip() or "all"
    language = request.args.get("language", "any").strip() or "any"
    queue = request.args.get("queue", "").strip()
    if queue.startswith("ym_"):
        queue = queue[3:]
    limit = min(25, max(5, int(request.args.get("limit", 10))))
    exclude_raw = request.args.get("exclude", "").strip()
    excluded = {x.strip() for x in exclude_raw.split(",") if x.strip()}
    try:
        tracks = fetch_ym_station_batch(
            client,
            station=station,
            limit=limit,
            excluded=excluded,
            queue=queue or None,
            diversity=diversity,
            mood_energy=mood_energy,
            language=language,
            max_per_artist=2,
        )
        return jsonify(
            {
                "tracks": tracks,
                "station": station,
                "diversity": diversity,
                "mood_energy": mood_energy,
                "language": language,
            }
        )
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка Моей волны ЯМ: {e}"}), 502


@app.route("/api/wave/track")
def api_wave_by_track():
    """Запускает Мою волну по конкретной песне (track:<id> в ЯМ или радио по треку в YTM)."""
    track_id = request.args.get("track_id", "").strip()
    title = request.args.get("title", "").strip()
    artist = request.args.get("artist", "").strip()
    diversity = request.args.get("diversity", "default").strip() or "default"
    mood_energy = request.args.get("mood_energy", "all").strip() or "all"
    language = request.args.get("language", "any").strip() or "any"
    queue = request.args.get("queue", "").strip()
    if queue.startswith("ym_"):
        queue = queue[3:]
    limit = min(25, max(5, int(request.args.get("limit", 10))))
    exclude_raw = request.args.get("exclude", "").strip()
    excluded = {x.strip() for x in exclude_raw.split(",") if x.strip()}

    if track_id.startswith("sc_"):
        sc_rel = fetch_sc_related_tracks(track_id[3:], limit=limit, excluded=excluded)
        if sc_rel:
            return jsonify(
                {
                    "tracks": sc_rel,
                    "source": "sc",
                    "station": f"sc_track:{track_id[3:]}",
                    "label": f"SoundCloud волна: {title or track_id}",
                }
            )

    client = get_ym_client()
    if client is not None:
        ym_num = resolve_ym_track_id_for_wave(client, track_id, title, artist)
        if ym_num:
            station_id = f"track:{ym_num}"
            tracks = fetch_ym_station_batch(
                client,
                station=station_id,
                limit=limit,
                excluded=excluded,
                queue=queue or None,
                diversity=diversity,
                mood_energy=mood_energy,
                language=language,
                max_per_artist=2,
            )
            if tracks:
                return jsonify(
                    {
                        "tracks": tracks,
                        "source": "ym",
                        "station": station_id,
                        "label": f"Волна по треку: {title or ym_num}",
                    }
                )

    vid = resolve_ytm_seed_for_track(track_id, f"{artist} {title}")
    if not vid:
        return jsonify({"tracks": [], "error": "Не удалось найти трек для запуска Волны"}), 404
    try:
        wp = get_ytm().get_watch_playlist(videoId=vid, limit=max(limit * 3, 28), radio=True) or {}
        seen = set(excluded)
        if track_id:
            seen.add(track_id)
        raw_t = []
        for it in wp.get("tracks") or []:
            t = normalize_ytm_track(it)
            if t and t["id"] not in seen:
                seen.add(t["id"])
                raw_t.append(t)
        tracks = enforce_artist_variety(raw_t, max_per_artist=2, limit=limit)
        save_tracks_bulk(tracks)
        return jsonify(
            {
                "tracks": tracks,
                "source": "ytm",
                "station": f"ytm_track:{vid}",
                "label": f"Волна по треку: {title or vid}",
            }
        )
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка волны по треку: {e}"}), 502


@app.route("/api/wave/artist")
def api_wave_by_artist():
    """Запускает Мою волну по исполнителю (artist:<id> в ЯМ или микс артиста в YTM)."""
    artist_id = request.args.get("artist_id", "").strip()
    artist_name = request.args.get("artist", "").strip()
    diversity = request.args.get("diversity", "default").strip() or "default"
    mood_energy = request.args.get("mood_energy", "all").strip() or "all"
    language = request.args.get("language", "any").strip() or "any"
    queue = request.args.get("queue", "").strip()
    if queue.startswith("ym_"):
        queue = queue[3:]
    limit = min(25, max(5, int(request.args.get("limit", 10))))
    exclude_raw = request.args.get("exclude", "").strip()
    excluded = {x.strip() for x in exclude_raw.split(",") if x.strip()}

    client = get_ym_client()
    if client is not None:
        ym_aid, disp_name = resolve_ym_artist_id_for_wave(client, artist_id, artist_name)
        if ym_aid:
            station_id = f"artist:{ym_aid}"
            tracks = fetch_ym_station_batch(
                client,
                station=station_id,
                limit=limit,
                excluded=excluded,
                queue=queue or None,
                diversity=diversity,
                mood_energy=mood_energy,
                language=language,
                max_per_artist=3,
            )
            if tracks:
                return jsonify(
                    {
                        "tracks": tracks,
                        "source": "ym",
                        "station": station_id,
                        "artist_id": f"ym_{ym_aid}",
                        "label": f"Волна по артисту: {disp_name or artist_name}",
                    }
                )

    primary = re.split(r",|&|feat\.|ft\.", artist_name, maxsplit=1, flags=re.I)[0].strip()
    if not primary:
        return jsonify({"tracks": [], "error": "Укажите исполнителя для Волны"}), 400
    try:
        ytm = get_ytm()
        seed_hits = ytm.search(primary, filter="songs", limit=5) or []
        vid = next((it.get("videoId") for it in seed_hits if it.get("videoId")), None)
        collected = []
        seen = set(excluded)
        if vid:
            wp = ytm.get_watch_playlist(videoId=str(vid), limit=max(limit * 3, 28), radio=True) or {}
            for it in wp.get("tracks") or []:
                t = normalize_ytm_track(it)
                if t and t["id"] not in seen:
                    seen.add(t["id"])
                    collected.append(t)
        if len(collected) < limit:
            for it in ytm.search(f"{primary} similar artists mix", filter="songs", limit=18) or []:
                t = normalize_ytm_track(it)
                if t and t["id"] not in seen:
                    seen.add(t["id"])
                    collected.append(t)
        tracks = enforce_artist_variety(collected, max_per_artist=3, limit=limit)
        save_tracks_bulk(tracks)
        return jsonify(
            {
                "tracks": tracks,
                "source": "ytm",
                "station": f"ytm_artist:{primary}",
                "label": f"Волна по артисту: {primary}",
            }
        )
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка волны по артисту: {e}"}), 502


@app.route("/api/ym/likes")
def api_ym_likes():
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "has_more": False, "error": _ym_error or "ЯМ не подключена"}), 503
    page = max(0, int(request.args.get("page", 0)))
    chunk = 100
    try:
        likes = client.users_likes_tracks() or []
        all_ids = [
            f"{t.id}:{t.album_id}" if getattr(t, "album_id", None) else str(t.id)
            for t in likes
        ]
        slice_ids = all_ids[page * chunk : (page + 1) * chunk]
        full_tracks = client.tracks(slice_ids) if slice_ids else []
        tracks = normalize_ym_tracks(full_tracks)
        save_tracks_bulk(tracks)
        return jsonify(
            {
                "tracks": tracks,
                "total": len(all_ids),
                "has_more": (page + 1) * chunk < len(all_ids),
            }
        )
    except Exception as e:
        return jsonify({"tracks": [], "has_more": False, "error": f"Ошибка лайков ЯМ: {e}"}), 502


@app.route("/api/ym/playlists")
def api_ym_playlists():
    client = get_ym_client()
    if client is None:
        return jsonify({"playlists": [], "error": _ym_error or "ЯМ не подключена"}), 503
    try:
        pls = client.users_playlists_list() or []
        out = []
        for p in pls:
            cover_uri = None
            cov = getattr(p, "cover", None)
            if cov:
                cover_uri = getattr(cov, "uri", None)
                if not cover_uri:
                    items_uri = getattr(cov, "items_uri", None) or []
                    if items_uri:
                        cover_uri = items_uri[0]
            cover = f"https://{cover_uri.replace('%%', '400x400')}" if cover_uri else ""
            out.append(
                {
                    "kind": p.kind,
                    "title": p.title or "Плейлист ЯМ",
                    "track_count": int(getattr(p, "track_count", 0) or 0),
                    "cover": cover,
                }
            )
        return jsonify({"playlists": out})
    except Exception as e:
        return jsonify({"playlists": [], "error": f"Ошибка плейлистов ЯМ: {e}"}), 502


@app.route("/api/ym/playlist/<kind>")
def api_ym_playlist_tracks(kind: str):
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "has_more": False, "error": _ym_error or "ЯМ не подключена"}), 503
    page = max(0, int(request.args.get("page", 0)))
    chunk = 100
    try:
        pl = client.users_playlists(kind)
        if isinstance(pl, list):
            pl = pl[0]
        short_tracks = getattr(pl, "tracks", None) or []
        all_ids = [
            f"{t.id}:{t.album_id}" if getattr(t, "album_id", None) else str(t.id)
            for t in short_tracks
        ]
        slice_ids = all_ids[page * chunk : (page + 1) * chunk]
        full_tracks = client.tracks(slice_ids) if slice_ids else []
        tracks = normalize_ym_tracks(full_tracks)
        save_tracks_bulk(tracks)
        return jsonify(
            {
                "kind": kind,
                "title": getattr(pl, "title", "Плейлист ЯМ"),
                "total": len(all_ids),
                "tracks": tracks,
                "has_more": (page + 1) * chunk < len(all_ids),
            }
        )
    except Exception as e:
        return jsonify({"tracks": [], "has_more": False, "error": f"Ошибка плейлиста ЯМ: {e}"}), 502

def _ym_playlist_cover_url(pl) -> str:
    try:
        cov = getattr(pl, "cover", None)
        if cov:
            uri = getattr(cov, "uri", None)
            if not uri:
                items_uri = getattr(cov, "items_uri", None) or []
                if items_uri:
                    uri = items_uri[0]
            if uri:
                return f"https://{uri.replace('%%', '400x400')}"
        og = getattr(pl, "og_image", None)
        if og:
            return f"https://{og.replace('%%', '400x400')}"
    except Exception:
        pass
    return ""


@app.route("/api/ym/chart")
def api_ym_chart():
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "error": _ym_error or "Яндекс Музыка не подключена"}), 503
    cached = cache_get(_data_cache, "ym_chart_ru")
    if cached is not None:
        return jsonify(cached)
    try:
        chart_obj = None
        for region in ("russia", "world", ""):
            try:
                chart_obj = client.chart(region) if region else client.chart()
                if chart_obj and getattr(chart_obj, "chart", None):
                    break
            except Exception:
                continue
        raw_tracks = []
        if chart_obj and getattr(chart_obj, "chart", None):
            pl = chart_obj.chart
            raw_tracks = getattr(pl, "tracks", None) or []
        tracks = normalize_ym_tracks(raw_tracks)[:30]
        if not tracks:
            # Фолбэк: популярные русские хиты прямо из ЯМ
            tracks = search_ym_tracks("топ чарт 2026 хиты", limit=24)
        save_tracks_bulk(tracks)
        payload = {"tracks": tracks, "title": "Чарт Яндекс Музыки"}
        cache_set(_data_cache, "ym_chart_ru", payload, DATA_CACHE_TTL)
        return jsonify(payload)
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка чарта ЯМ: {e}"}), 502


@app.route("/api/ym/landing")
def api_ym_landing():
    client = get_ym_client()
    if client is None:
        return jsonify({"playlists": [], "chart": [], "error": _ym_error or "ЯМ не подключена"}), 503
    cached = cache_get(_data_cache, "ym_landing_v68")
    if cached is not None:
        return jsonify(cached)

    personal_pls = []
    seen_pl = set()
    chart_tracks = []
    try:
        landing = client.landing(blocks=["personalplaylists", "chart", "mixes", "new-playlists"])
        blocks = getattr(landing, "blocks", None) or []
        for blk in blocks:
            btype = str(getattr(blk, "type", "") or "").lower()
            entities = getattr(blk, "entities", None) or []
            for ent in entities:
                data = getattr(ent, "data", None)
                if not data:
                    continue
                # Personal / editorial playlists (Плейлист дня, Дежавю, Премьера, Тайник, Подборки)
                pl = getattr(data, "data", data)
                if hasattr(pl, "kind") and hasattr(pl, "title"):
                    owner = getattr(pl, "owner", None)
                    uid = getattr(owner, "uid", None) or getattr(pl, "uid", None)
                    kind = getattr(pl, "kind", None)
                    if uid and kind:
                        key = f"{uid}:{kind}"
                        if key not in seen_pl:
                            seen_pl.add(key)
                            personal_pls.append(
                                {
                                    "uid": str(uid),
                                    "kind": str(kind),
                                    "title": getattr(pl, "title", None) or "Подборка ЯМ",
                                    "description": getattr(pl, "description", None) or "Персональная подборка ЯМ",
                                    "track_count": int(getattr(pl, "track_count", 0) or 0),
                                    "cover": _ym_playlist_cover_url(pl),
                                }
                            )
                # Chart track items inside landing
                if btype == "chart" and hasattr(data, "track"):
                    norm = normalize_ym_tracks([data.track])
                    chart_tracks.extend(norm)
    except Exception:
        pass

    if not chart_tracks:
        try:
            ch = client.chart("russia")
            if ch and getattr(ch, "chart", None):
                chart_tracks = normalize_ym_tracks(getattr(ch.chart, "tracks", None) or [])[:25]
        except Exception:
            pass

    save_tracks_bulk(chart_tracks)
    payload = {
        "playlists": personal_pls[:12],
        "chart": chart_tracks[:25],
    }
    cache_set(_data_cache, "ym_landing_v68", payload, DATA_CACHE_TTL)
    return jsonify(payload)


@app.route("/api/ym/playlist_ext/<uid>/<kind>")
def api_ym_playlist_ext(uid: str, kind: str):
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "error": _ym_error or "ЯМ не подключена"}), 503
    try:
        pl = client.users_playlists(kind, user_id=uid)
        if isinstance(pl, list):
            pl = pl[0]
        short_tracks = getattr(pl, "tracks", None) or []
        all_ids = [
            f"{t.id}:{t.album_id}" if getattr(t, "album_id", None) else str(t.id)
            for t in short_tracks[:100]
        ]
        full_tracks = client.tracks(all_ids) if all_ids else []
        tracks = normalize_ym_tracks(full_tracks)
        save_tracks_bulk(tracks)
        return jsonify(
            {
                "uid": uid,
                "kind": kind,
                "title": getattr(pl, "title", "Подборка ЯМ"),
                "description": getattr(pl, "description", "") or "",
                "cover": _ym_playlist_cover_url(pl),
                "total": len(short_tracks),
                "tracks": tracks,
            }
        )
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка подборки ЯМ: {e}"}), 502


@app.route("/api/ym/station/<path:station_id>")
def api_ym_station(station_id: str):
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "error": _ym_error or "ЯМ не подключена"}), 503
    sid = station_id.strip() or "user:onyourwave"
    diversity = request.args.get("diversity", "default").strip() or "default"
    mood_energy = request.args.get("mood_energy", "all").strip() or "all"
    language = request.args.get("language", "any").strip() or "any"
    queue = request.args.get("queue", "").strip()
    if queue.startswith("ym_"):
        queue = queue[3:]
    limit = min(25, max(5, int(request.args.get("limit", 12))))
    exclude_raw = request.args.get("exclude", "").strip()
    excluded = {x.strip() for x in exclude_raw.split(",") if x.strip()}
    try:
        tracks = fetch_ym_station_batch(
            client,
            station=sid,
            limit=limit,
            excluded=excluded,
            queue=queue or None,
            diversity=diversity,
            mood_energy=mood_energy,
            language=language,
            max_per_artist=2,
        )
        return jsonify({"tracks": tracks, "station": sid})
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка волны ЯМ ({sid}): {e}"}), 502


# ==============================================================================
# API ROUTES (CORE: HOME, SEARCH, ARTIST, ALBUM, WAVE, LYRICS, STREAM)
# ==============================================================================



# ==============================================================================
# API ROUTES (SETTINGS, STATUS, TASTE ENGINE — ONLY YM + YTM)
# ==============================================================================


@app.route("/api/settings/tokens", methods=["GET", "POST"])
def api_settings_tokens():
    global _ym_instance, _ym_error
    if request.method == "GET":
        return jsonify({"ym_set": bool(load_ym_token_raw())})

    data = request.get_json(silent=True) or {}
    if "ym_token" in data and data["ym_token"] is not None:
        val = str(data["ym_token"]).strip()
        with open(YM_TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write("# Yandex Music OAuth token\n" + (val + "\n" if val else ""))

    with _ym_lock:
        _ym_instance = None
        _ym_error = None
    cache_delete(_data_cache, "taste_for_you")
    cache_delete(_data_cache, "ym_landing_v68")
    return jsonify({"ok": True})


@app.route("/api/settings/discord", methods=["GET", "POST"])
def api_settings_discord():
    if request.method == "GET":
        return jsonify(_discord_rpc.get_status())
    data = request.get_json(silent=True) or {}
    st = _discord_rpc.configure(
        enabled=data.get("enabled"),
        client_id=data.get("client_id"),
        display_mode=data.get("display_mode"),
    )
    # Если уже что-то играет — сразу пробуем протолкнуть статус в Discord!
    with _state_cond:
        snap = dict(_player_live_state)
    notify_discord_rpc(snap)
    time.sleep(0.25)
    return jsonify({"ok": True, **_discord_rpc.get_status()})


@app.route("/api/sources/status")
def api_sources_status():
    ym_ok = get_ym_client() is not None
    ym_acc = ""
    if ym_ok:
        try:
            acc = getattr(getattr(get_ym_client(), "me", None), "account", None)
            ym_acc = getattr(acc, "login", "") or getattr(acc, "display_name", "") or ""
        except Exception:
            pass
    return jsonify({"ym": {"enabled": ym_ok, "account": ym_acc}, "sc": {"enabled": True}, "ytm": {"enabled": True}})


@app.route("/api/taste/signal", methods=["POST"])
def api_taste_signal():
    data = request.get_json(silent=True) or {}
    track = data.get("track") or {}
    if track.get("source") not in ("ym", "ytm", "sc"):
        return jsonify({"ok": True})
    event_type = str(data.get("event") or "play").strip().lower()
    if event_type not in ("play", "engaged", "complete", "like", "skip", "dislike"):
        return jsonify({"ok": False}), 400
    try:
        record_taste_signal(track, event_type)
        if event_type in ("engaged", "like", "skip", "dislike"):
            cache_delete(_data_cache, "taste_for_you")
        return jsonify({"ok": True})
    except Exception:
        return jsonify({"ok": False}), 500


@app.route("/api/taste/for_you")
def api_taste_for_you():
    force = request.args.get("refresh") == "1"
    diversity = request.args.get("diversity", "default").strip() or "default"
    mood_energy = request.args.get("mood_energy", "all").strip() or "all"
    language = request.args.get("language", "any").strip() or "any"
    cache_key = f"taste_for_you:{diversity}:{mood_energy}:{language}"
    if not force:
        cached = cache_get(_data_cache, cache_key)
        if cached is not None:
            return jsonify(cached)
    data = build_smart_recommendations(
        limit=12,
        diversity=diversity,
        mood_energy=mood_energy,
        language=language,
    )
    if data.get("tracks"):
        cache_set(_data_cache, cache_key, data, 150)
    return jsonify(data)


@app.route("/api/home")
def api_home():
    cached = cache_get(_data_cache, "home_feed")
    if cached is not None:
        return jsonify(cached)

    ytm = get_ytm()
    trending_tracks = []
    top_artists = []
    picks_albums = []

    try:
        charts = None
        for region in ("ZZ", "US"):
            try:
                charts = ytm.get_charts(country=region)
                if charts:
                    break
            except Exception:
                continue

        if isinstance(charts, dict):
            for key in ("songs", "videos", "trending"):
                section = charts.get(key)
                items = section.get("items", []) if isinstance(section, dict) else []
                for it in items:
                    t = normalize_ytm_track(it)
                    if t:
                        trending_tracks.append(t)
                if len(trending_tracks) >= 18:
                    break

            artists_sec = charts.get("artists")
            if isinstance(artists_sec, dict):
                for it in (artists_sec.get("items") or [])[:10]:
                    a = normalize_ytm_artist(it)
                    if a:
                        top_artists.append(a)
    except Exception:
        pass

    if len(trending_tracks) < 10:
        for fallback_q in ("top global hits", "phonk electronic mix", "new pop hits"):
            try:
                raw = ytm.search(fallback_q, filter="songs", limit=15) or []
                for it in raw:
                    t = normalize_ytm_track(it)
                    if t:
                        trending_tracks.append(t)
                if len(trending_tracks) >= 16:
                    break
            except Exception:
                continue

    try:
        raw_albums = ytm.search("best albums electronic hip hop indie", filter="albums", limit=10) or []
        for it in raw_albums:
            al = normalize_ytm_album(it)
            if al:
                picks_albums.append(al)
    except Exception:
        pass

    dedup = {}
    for t in trending_tracks:
        dedup.setdefault(t["id"], t)
    trending_tracks = list(dedup.values())[:24]

    save_tracks_bulk(trending_tracks)
    payload = {
        "trending": trending_tracks,
        "artists": top_artists[:10],
        "albums": picks_albums[:10],
    }
    cache_set(_data_cache, "home_feed", payload, DATA_CACHE_TTL)
    return jsonify(payload)


@app.route("/api/search")
def api_search():
    q = request.args.get("q", "").strip()
    tab = request.args.get("tab", "all").strip().lower()
    empty_resp = {
        "tracks": [],
        "ym_tracks": [],
        "sc_tracks": [],
        "artists": [],
        "albums": [],
    }
    if not q:
        return jsonify(empty_resp)

    # Прямая ссылка на SoundCloud (трек, плейлист или профиль) — сразу резолвим на любой вкладке!
    if re.match(r"^https?://(?:[\w-]+\.)?(?:soundcloud\.com|snd\.sc)/", q, re.I):
        resolved = resolve_sc_url(q, limit=30)
        res_link = dict(empty_resp)
        res_link["sc_tracks"] = resolved["tracks"]
        res_link["artists"] = resolved["artists"]
        return jsonify(res_link)

    ym_active = get_ym_client() is not None
    cache_key = f"search_v75:{tab}:{int(ym_active)}:{q.lower()}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    ytm = get_ytm()
    res = {k: [] for k in empty_resp}

    def _merge_artists(ym_list: list[dict], ytm_list: list[dict], sc_list: list[dict], limit: int) -> list[dict]:
        merged = []
        seen_ids = set()
        seen_names = set()
        for src_list, default_src in ((ym_list, "ym"), (sc_list, "sc"), (ytm_list, "ytm")):
            for a in src_list:
                if a["id"] in seen_ids:
                    continue
                nk = normalize_artist_key(a["name"])
                # Не дублируем YouTube-профиль, если артист уже найден в ЯМ (а SC-артиста оставляем!)
                if default_src == "ytm" and nk and nk in seen_names:
                    continue
                seen_ids.add(a["id"])
                if nk and default_src == "ym":
                    seen_names.add(nk)
                a.setdefault("source", default_src)
                merged.append(a)
        return merged[:limit]

    def _merge_albums(ym_list: list[dict], ytm_list: list[dict], limit: int) -> list[dict]:
        merged = []
        seen_ids = set()
        seen_keys = set()
        for al in ym_list:
            if al["id"] in seen_ids:
                continue
            seen_ids.add(al["id"])
            seen_keys.add((al["title"].lower().strip(), normalize_artist_key(al["artist"])))
            merged.append(al)
        for al in ytm_list:
            if al["id"] in seen_ids:
                continue
            k = (al["title"].lower().strip(), normalize_artist_key(al["artist"]))
            if k in seen_keys:
                continue
            seen_ids.add(al["id"])
            seen_keys.add(k)
            al.setdefault("source", "ytm")
            merged.append(al)
        return merged[:limit]

    try:
        if tab == "ym":
            if not ym_active:
                res["error"] = _ym_error or "Добавьте токен Яндекс Музыки в настройках (⚙)"
                return jsonify(res)
            ym_data = search_ym_all(q, track_limit=28, artist_limit=10, album_limit=10)
            res["ym_tracks"] = ym_data["tracks"]
            res["artists"] = ym_data["artists"]
            res["albums"] = ym_data["albums"]
        elif tab == "sc":
            f_sc_t = _search_pool.submit(search_sc_tracks, q, 28)
            f_sc_a = _search_pool.submit(search_sc_artists, q, 10)
            try:
                res["sc_tracks"] = f_sc_t.result(timeout=14)
            except Exception:
                res["sc_tracks"] = []
            try:
                res["artists"] = f_sc_a.result(timeout=10)
            except Exception:
                res["artists"] = []
        elif tab == "tracks":
            f_songs = _search_pool.submit(lambda: ytm.search(q, filter="songs", limit=24) or [])
            f_vids = _search_pool.submit(lambda: ytm.search(q, filter="videos", limit=8) or [])
            seen = set()
            for it in f_songs.result(timeout=12) + f_vids.result(timeout=12):
                t = normalize_ytm_track(it)
                if t and t["id"] not in seen:
                    seen.add(t["id"])
                    res["tracks"].append(t)
        elif tab == "artists":
            f_ytm = _search_pool.submit(lambda: ytm.search(q, filter="artists", limit=14) or [])
            f_sc = _search_pool.submit(search_sc_artists, q, 8)
            ym_arts = search_ym_artists(q, limit=12) if ym_active else []
            sc_arts = []
            ytm_arts = []
            try:
                sc_arts = f_sc.result(timeout=10)
            except Exception:
                pass
            try:
                for it in f_ytm.result(timeout=10):
                    a = normalize_ytm_artist(it)
                    if a:
                        a["source"] = "ytm"
                        ytm_arts.append(a)
            except Exception:
                pass
            res["artists"] = _merge_artists(ym_arts, ytm_arts, sc_arts, 22)
        elif tab == "albums":
            f_ytm = _search_pool.submit(lambda: ytm.search(q, filter="albums", limit=16) or [])
            ym_albs = search_ym_albums(q, limit=14) if ym_active else []
            ytm_albs = []
            try:
                for it in f_ytm.result(timeout=10):
                    al = normalize_ytm_album(it)
                    if al:
                        al["source"] = "ytm"
                        ytm_albs.append(al)
            except Exception:
                pass
            res["albums"] = _merge_albums(ym_albs, ytm_albs, 20)
        else:
            futs = {
                "ytm_songs": _search_pool.submit(lambda: ytm.search(q, filter="songs", limit=10) or []),
                "ytm_art": _search_pool.submit(lambda: ytm.search(q, filter="artists", limit=5) or []),
                "ytm_alb": _search_pool.submit(lambda: ytm.search(q, filter="albums", limit=8) or []),
                "sc_tracks": _search_pool.submit(search_sc_tracks, q, 10),
                "sc_art": _search_pool.submit(search_sc_artists, q, 4),
            }
            if ym_active:
                futs["ym_all"] = _search_pool.submit(search_ym_all, q, 16, 6, 8)

            ym_arts = []
            ym_albs = []
            if "ym_all" in futs:
                try:
                    ym_data = futs["ym_all"].result(timeout=10)
                    res["ym_tracks"] = ym_data["tracks"]
                    ym_arts = ym_data["artists"]
                    ym_albs = ym_data["albums"]
                except Exception:
                    pass

            sc_arts = []
            try:
                res["sc_tracks"] = futs["sc_tracks"].result(timeout=10)
            except Exception:
                pass
            try:
                sc_arts = futs["sc_art"].result(timeout=8)
            except Exception:
                pass

            seen = set()
            try:
                for it in futs["ytm_songs"].result(timeout=10):
                    t = normalize_ytm_track(it)
                    if t and t["id"] not in seen:
                        seen.add(t["id"])
                        res["tracks"].append(t)
            except Exception:
                pass

            ytm_arts = []
            try:
                for it in futs["ytm_art"].result(timeout=10):
                    a = normalize_ytm_artist(it)
                    if a:
                        a["source"] = "ytm"
                        ytm_arts.append(a)
            except Exception:
                pass

            ytm_albs = []
            try:
                for it in futs["ytm_alb"].result(timeout=10):
                    al = normalize_ytm_album(it)
                    if al:
                        al["source"] = "ytm"
                        ytm_albs.append(al)
            except Exception:
                pass

            res["artists"] = _merge_artists(ym_arts, ytm_arts, sc_arts, 12)
            res["albums"] = _merge_albums(ym_albs, ytm_albs, 10)
    except Exception as e:
        res["error"] = f"Ошибка поиска: {e}"
        return jsonify(res)

    save_tracks_bulk(res["tracks"])
    cache_set(_data_cache, cache_key, res, DATA_CACHE_TTL)
    return jsonify(res)


@app.route("/api/artist/resolve")
def api_artist_resolve():
    """Находит карточку исполнителя по имени (приоритет ЯМ, либо явно SC / YTM)."""
    name = request.args.get("name", "").strip()
    prefer = request.args.get("prefer", "ym").strip().lower()
    if not name:
        return jsonify({"error": "Не указано имя исполнителя"}), 400
    primary = re.split(r",|&|feat\.|ft\.", name, maxsplit=1, flags=re.I)[0].strip() or name

    if prefer == "sc":
        sc_hits = search_sc_artists(primary, limit=3)
        if sc_hits:
            return api_artist(sc_hits[0]["id"])
        sc_tracks = search_sc_tracks(primary, limit=25)
        if sc_tracks:
            return jsonify(
                {
                    "id": f"sc_q_{hashlib.sha1(primary.encode('utf-8')).hexdigest()[:8]}",
                    "source": "sc",
                    "name": primary,
                    "cover": sc_tracks[0].get("cover") or "",
                    "description": "",
                    "subscribers": f"{len(sc_tracks)} треков · SoundCloud",
                    "tracks": sc_tracks,
                    "albums": [],
                    "similar_artists": [],
                }
            )
        return jsonify({"error": f"Исполнитель «{primary}» не найден в SoundCloud"}), 404

    if prefer != "ytm" and get_ym_client() is not None:
        ym_aid, _ = resolve_ym_artist_id_for_wave(get_ym_client(), "", primary)
        if ym_aid:
            return api_artist(f"ym_{ym_aid}")

    try:
        hits = get_ytm().search(primary, filter="artists", limit=3) or []
        for it in hits:
            bid = it.get("browseId") or it.get("id")
            if bid:
                return api_artist(str(bid))
    except Exception:
        pass
    return jsonify({"error": f"Исполнитель «{primary}» не найден"}), 404


@app.route("/api/artist/<artist_id>")
def api_artist(artist_id: str):
    prefer_ym = request.args.get("prefer_ym") == "1"
    name_hint = request.args.get("name", "").strip()
    cache_key = f"artist_v75:{artist_id}:{int(prefer_ym)}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    # 1. Прямой артист Яндекс Музыки (ym_<id>) -> 100% 320k треки и альбомы из ЯМ!
    if artist_id.startswith("ym_"):
        try:
            payload = fetch_ym_artist_page(artist_id[3:])
            cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
            return jsonify(payload)
        except Exception as e:
            return jsonify({"error": f"Не удалось загрузить артиста ЯМ: {e}"}), 502

    # 2. Прямой артист SoundCloud (sc_<id>) -> треки из SoundCloud без токена!
    if artist_id.startswith("sc_"):
        try:
            payload = fetch_sc_artist_page(artist_id[3:])
            cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
            return jsonify(payload)
        except Exception as e:
            return jsonify({"error": f"Не удалось загрузить артиста SoundCloud: {e}"}), 502

    # 3. Если открыт YTM-артист, но просили приоритет ЯМ и ЯМ подключена — пробуем сразу открыть ЯМ-профиль!
    if prefer_ym and name_hint and get_ym_client() is not None:
        try:
            ym_aid, ym_disp = resolve_ym_artist_id_for_wave(get_ym_client(), "", name_hint)
            if ym_aid and normalize_artist_key(ym_disp) == normalize_artist_key(name_hint):
                payload = fetch_ym_artist_page(ym_aid)
                cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
                return jsonify(payload)
        except Exception:
            pass

    try:
        data = get_ytm().get_artist(artist_id) or {}
        name = data.get("name") or name_hint or "Артист"
        cover = best_thumbnail(data.get("thumbnails"))
        description = data.get("description") or ""
        subscribers = str(data.get("subscribers") or "")

        tracks = []
        songs_block = data.get("songs") or {}
        for it in songs_block.get("results") or []:
            t = normalize_ytm_track(it, fallback_cover=cover)
            if t:
                tracks.append(t)

        albums = []
        for sec_key in ("albums", "singles"):
            sec = data.get(sec_key) or {}
            for it in sec.get("results") or []:
                al = normalize_ytm_album(it)
                if al:
                    al["source"] = "ytm"
                    albums.append(al)

        save_tracks_bulk(tracks)
        payload = {
            "id": artist_id,
            "source": "ytm",
            "name": name,
            "cover": cover,
            "description": description,
            "subscribers": subscribers,
            "tracks": tracks,
            "albums": albums[:14],
            "similar_artists": [],
        }
        cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
        return jsonify(payload)
    except Exception as e:
        return jsonify({"error": f"Не удалось загрузить артиста: {e}"}), 502


@app.route("/api/album/<album_id>")
def api_album(album_id: str):
    cache_key = f"album_v73:{album_id}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    if album_id.startswith("ym_"):
        try:
            payload = fetch_ym_album_page(album_id[3:])
            cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
            return jsonify(payload)
        except Exception as e:
            return jsonify({"error": f"Не удалось загрузить альбом ЯМ: {e}"}), 502

    try:
        data = get_ytm().get_album(album_id) or {}
        title = data.get("title") or "Альбом"
        cover = best_thumbnail(data.get("thumbnails"))
        year = str(data.get("year") or "")
        artists_raw = data.get("artists") or []
        artist_name = ", ".join(
            a.get("name", "") for a in artists_raw if isinstance(a, dict) and a.get("name")
        ) or "Исполнитель"

        tracks = []
        for it in data.get("tracks") or []:
            t = normalize_ytm_track(it, fallback_cover=cover, fallback_album=title)
            if t:
                if not t["artist"] or t["artist"] == "Неизвестный исполнитель":
                    t["artist"] = artist_name
                tracks.append(t)

        save_tracks_bulk(tracks)
        payload = {
            "id": album_id,
            "source": "ytm",
            "title": title,
            "artist": artist_name,
            "year": year,
            "cover": cover,
            "track_count": len(tracks),
            "tracks": tracks,
        }
        cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
        return jsonify(payload)
    except Exception as e:
        return jsonify({"error": f"Не удалось загрузить альбом: {e}"}), 502


@app.route("/api/wave")
def api_wave():
    seed = request.args.get("seed", "").strip()
    q_hint = request.args.get("q", "").strip()
    diversity = request.args.get("diversity", "default").strip() or "default"
    mood_energy = request.args.get("mood_energy", "all").strip() or "all"
    language = request.args.get("language", "any").strip() or "any"
    limit = min(25, max(5, int(request.args.get("limit", 10))))
    exclude_raw = request.args.get("exclude", "").strip()
    exclude_ids = {x.strip() for x in exclude_raw.split(",") if x.strip()}

    profile = compute_taste_profile()
    excluded = set(profile["skipped_ids"]) | exclude_ids
    affinity_map = {a["norm"]: float(a["score"]) for a in profile["top_artists"]}

    if not seed and not q_hint and (profile["session_tracks"] or profile["seed_tracks"] or get_ym_client() is not None):
        smart = build_smart_recommendations(
            limit=limit,
            exclude_ids=exclude_ids,
            diversity=diversity,
            mood_energy=mood_energy,
            language=language,
        )
        if len(smart.get("tracks") or []) >= max(4, limit // 2):
            return jsonify(smart)

    ytm = get_ytm()
    video_id = resolve_ytm_seed_for_track(seed, q_hint) if seed or q_hint else None

    if not video_id:
        with get_db() as conn:
            row = conn.execute(
                """
                SELECT track_id FROM history
                WHERE track_id NOT LIKE 'sc_%' AND track_id NOT LIKE 'ym_%'
                  AND track_id NOT LIKE 'dz_%' AND track_id NOT LIKE 'vk_%'
                  AND track_id NOT LIKE 'bili_%' AND track_id NOT LIKE 'radio_%'
                ORDER BY played_at DESC LIMIT 1
                """
            ).fetchone()
            if row:
                video_id = row["track_id"]

    if not video_id:
        discovery_queries = [
            "electronic phonk synthwave hits",
            "indie pop chill hits 2026",
            "alt hip hop dark trap mix",
            "new global hits music",
        ]
        try:
            res = ytm.search(random.choice(discovery_queries), filter="songs", limit=8) or []
            for it in res:
                vid = it.get("videoId")
                if vid and str(vid) not in excluded:
                    video_id = str(vid)
                    break
        except Exception:
            pass

    if not video_id:
        return jsonify({"tracks": [], "error": "Не удалось подобрать стартовый трек для Волны"})

    try:
        wp = ytm.get_watch_playlist(videoId=video_id, limit=max(limit * 3, 28), radio=True) or {}
        raw_tracks = wp.get("tracks") or []
        scored = []
        seen = set(excluded)
        for idx_r, it in enumerate(raw_tracks):
            t = normalize_ytm_track(it)
            if not t or t["id"] in seen:
                continue
            seen.add(t["id"])
            anorm = normalize_artist_key(t["artist"])
            boost = affinity_map.get(anorm, 0.0) * 1.2 + random.uniform(0, 2.5) - idx_r * 0.15
            scored.append((t, boost))

        # Если после отсева повторов не хватает до limit — добираем дополнительной выборкой
        if len(scored) < limit:
            fallback_q = q_hint or (profile["top_artists"][0]["name"] if profile["top_artists"] else "new hits mix")
            try:
                more = ytm.search(fallback_q, filter="songs", limit=20) or []
                for it in more:
                    t = normalize_ytm_track(it)
                    if t and t["id"] not in seen:
                        seen.add(t["id"])
                        scored.append((t, 5.0 + random.uniform(0, 2.0)))
            except Exception:
                pass

        scored.sort(key=lambda x: x[1], reverse=True)
        tracks = enforce_artist_variety([t for t, _ in scored], max_per_artist=2, limit=limit)

        save_tracks_bulk(tracks)
        vibe = [a["name"] for a in profile["top_artists"][:3]]
        return jsonify({"tracks": tracks, "seed": video_id, "vibe_artists": vibe})
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка Волны: {e}"}), 502


@app.route("/api/lyrics/<track_id>")
def api_lyrics(track_id: str):
    title = request.args.get("title", "").strip()
    artist = request.args.get("artist", "").strip()
    album = request.args.get("album", "").strip()
    duration = int(request.args.get("duration", 0) or 0)
    q_hint = request.args.get("q", "").strip()

    if not title or not artist:
        with get_db() as conn:
            row = conn.execute(
                "SELECT title, artist, album, duration FROM tracks WHERE id = ?", (track_id,)
            ).fetchone()
            if row:
                title = title or row["title"]
                artist = artist or row["artist"]
                album = album or row["album"]
                duration = duration or int(row["duration"] or 0)

    cache_key = f"lyrics_v65:{track_id}:{title.lower()}:{artist.lower()}:{duration // 5}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    plain_fallback = None

    # 1. Если трек из Яндекс Музыки — берём официальный синхронный LRC ЯМ!
    if track_id.startswith("ym_") and get_ym_client() is not None:
        ym_lrc = fetch_ym_synced_lyrics(track_id, title, artist)
        if ym_lrc and ym_lrc.get("synced"):
            cache_set(_data_cache, cache_key, ym_lrc, DATA_CACHE_TTL * 4)
            return jsonify(ym_lrc)
        if ym_lrc and ym_lrc.get("found"):
            plain_fallback = ym_lrc

    # 2. LRCLIB (синхронизированные LRC-тайминги)
    lrc_data = fetch_lrclib_lyrics(title, artist, album, duration)
    if lrc_data and lrc_data.get("synced"):
        lrc_data["estimated"] = False
        cache_set(_data_cache, cache_key, lrc_data, DATA_CACHE_TTL * 4)
        return jsonify(lrc_data)
    if lrc_data and lrc_data.get("found") and plain_fallback is None:
        plain_fallback = lrc_data

    # 3. Если трек не из ЯМ, но ЯМ подключена — попробуем подтянуть синхронный LRC из ЯМ по названию
    if not track_id.startswith("ym_") and get_ym_client() is not None:
        ym_lrc = fetch_ym_synced_lyrics(track_id, title, artist)
        if ym_lrc and ym_lrc.get("synced"):
            cache_set(_data_cache, cache_key, ym_lrc, DATA_CACHE_TTL * 4)
            return jsonify(ym_lrc)
        if ym_lrc and ym_lrc.get("found") and plain_fallback is None:
            plain_fallback = ym_lrc

    # 4. YouTube Music Lyrics (с поддержкой timestamps=True, если есть)
    ytm = get_ytm()
    video_id = resolve_ytm_seed_for_track(track_id, q_hint or f"{artist} {title}")
    if video_id:
        try:
            wp = ytm.get_watch_playlist(videoId=video_id, limit=1) or {}
            lyrics_browse_id = wp.get("lyrics")
            if lyrics_browse_id:
                try:
                    data = ytm.get_lyrics(lyrics_browse_id, timestamps=True) or {}
                except TypeError:
                    data = ytm.get_lyrics(lyrics_browse_id) or {}

                raw_lyr = data.get("lyrics")
                if data.get("hasTimestamps") and isinstance(raw_lyr, list) and raw_lyr:
                    ts_lines = []
                    plain_parts = []
                    for item in raw_lyr:
                        txt = getattr(item, "text", None) or (item.get("text") if isinstance(item, dict) else "")
                        st_ms = getattr(item, "start_time", None)
                        if st_ms is None and isinstance(item, dict):
                            st_ms = item.get("start_time")
                        if txt is not None and st_ms is not None:
                            ts_lines.append({"time": round(float(st_ms) / 1000.0, 3), "text": str(txt).strip() or "♪"})
                            plain_parts.append(str(txt).strip())
                    if ts_lines:
                        payload = {
                            "found": True,
                            "synced": True,
                            "estimated": False,
                            "lines": ts_lines,
                            "lyrics": "\n".join(plain_parts),
                            "source": "YouTube Music · Sync",
                        }
                        cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL * 4)
                        return jsonify(payload)

                if isinstance(raw_lyr, str) and raw_lyr.strip() and plain_fallback is None:
                    plain_fallback = {
                        "found": True,
                        "synced": False,
                        "estimated": False,
                        "lines": [],
                        "lyrics": raw_lyr.strip(),
                        "source": data.get("source") or "YouTube Music",
                    }
        except Exception:
            pass

    # 5. Если есть только обычный текст без таймингов — строим умный авто-тайминг,
    #    чтобы строки плавно появлялись в такт, а не висели статичной стеной!
    if plain_fallback and plain_fallback.get("lyrics"):
        est_lines = build_estimated_sync_lines(plain_fallback["lyrics"], duration)
        if est_lines:
            plain_fallback["synced"] = True
            plain_fallback["estimated"] = True
            plain_fallback["lines"] = est_lines
            plain_fallback["source"] = f"{plain_fallback.get('source') or 'Текст'} · Авто-такт"
        cache_set(_data_cache, cache_key, plain_fallback, DATA_CACHE_TTL * 2)
        return jsonify(plain_fallback)

    empty = {"lyrics": "", "lines": [], "synced": False, "estimated": False, "source": "", "found": False}
    cache_set(_data_cache, cache_key, empty, 90)
    return jsonify(empty)


def _prefetch_audio_bytes_sync(track_id: str, meta: dict, source_url: str = "") -> None:
    if hls_cache_get(track_id) is not None:
        return
    if meta.get("is_cached_bytes"):
        return
    if meta.get("is_hls"):
        lock = get_hls_track_lock(track_id)
        with lock:
            if hls_cache_get(track_id) is not None:
                return
            meta, init_url, segments = fetch_hls_manifest_and_segments(track_id, meta, False, source_url)
            if len(segments) <= 85:
                assemble_hls_audio(track_id, meta, init_url, segments)
        return

    # Предзагрузка обычного аудиопотока (ЯМ, YTM, VK, Bilibili) в быстрый кэш (если <= 16 МБ)
    url = meta.get("url") or ""
    if not url:
        return
    headers = dict(meta.get("headers") or {})
    if "User-Agent" not in headers:
        headers["User-Agent"] = HTTP_SESSION.headers["User-Agent"]
    try:
        with HTTP_SESSION.get(url, headers=headers, stream=True, timeout=(8, 20)) as r:
            if r.status_code >= 400:
                return
            clen = int(r.headers.get("Content-Length") or 0)
            if clen and clen > AUDIO_PREFETCH_MAX_BYTES:
                return
            ctype = r.headers.get("Content-Type") or meta.get("content_type") or "audio/mpeg"
            buf = bytearray()
            for ch in r.iter_content(chunk_size=131072):
                if not ch:
                    continue
                buf.extend(ch)
                if len(buf) > AUDIO_PREFETCH_MAX_BYTES:
                    return
            if buf:
                hls_cache_set(track_id, bytes(buf), ctype)
    except Exception:
        pass


@app.route("/api/prefetch/<track_id>", methods=["POST", "GET"])
def api_prefetch(track_id: str):
    source_url = request.args.get("url", "")
    meta_only = request.args.get("meta_only") == "1"
    if hls_cache_get(track_id) is not None:
        return jsonify({"status": "cached"})
    if meta_only and cache_get(_stream_cache, track_id) is not None:
        return jsonify({"status": "meta_cached"})

    with _cache_lock:
        key = f"{track_id}:{int(meta_only)}"
        if key in _audio_prefetch_inflight:
            return jsonify({"status": "inflight"})
        _audio_prefetch_inflight.add(key)

    def _job():
        try:
            meta = extract_stream_info(track_id, force_refresh=False, source_url=source_url)
            if not meta_only:
                _prefetch_audio_bytes_sync(track_id, meta, source_url)
        except Exception:
            pass
        finally:
            with _cache_lock:
                _audio_prefetch_inflight.discard(key)

    _prefetch_pool.submit(_job)
    return jsonify({"status": "queued"})


@app.route("/api/stream/<track_id>")
def api_stream(track_id: str):
    force_refresh = request.args.get("refresh") == "1"
    source_url = request.args.get("url", "")
    range_header = request.headers.get("Range")

    if force_refresh:
        hls_cache_delete(track_id)
    else:
        cached_hls = hls_cache_get(track_id)
        if cached_hls is not None:
            return serve_bytes_with_range(cached_hls[0], cached_hls[1], range_header)

    try:
        meta = extract_stream_info(track_id, force_refresh=force_refresh, source_url=source_url)
    except Exception as e:
        print(f"[Rift stream 502] extract {track_id}: {e}", flush=True)
        return jsonify({"error": f"Не удалось получить поток: {e}"}), 502

    if meta.get("is_cached_bytes"):
        cached_dz = hls_cache_get(track_id)
        if cached_dz is not None:
            return serve_bytes_with_range(cached_dz[0], cached_dz[1], range_header)

    if meta.get("is_hls"):
        lock = get_hls_track_lock(track_id)
        try:
            with lock:
                if not force_refresh:
                    cached_hls = hls_cache_get(track_id)
                    if cached_hls is not None:
                        return serve_bytes_with_range(cached_hls[0], cached_hls[1], range_header)

                meta, init_url, segments = fetch_hls_manifest_and_segments(
                    track_id, meta, force_refresh, source_url
                )

                # Обычные треки (до ~14 минут) собираем параллельно за 0.5–1.5 сек,
                # чтобы Firefox/Chrome получили нативный audio/mpeg с мгновенной перемоткой (206).
                if len(segments) <= 85:
                    audio_bytes, ctype = assemble_hls_audio(track_id, meta, init_url, segments)
                    return serve_bytes_with_range(audio_bytes, ctype, range_header)

            # Очень длинные миксы/подкасты (> 85 сегментов) отдаём потоково без нагрузки на ОЗУ
            ctype = guess_hls_audio_mime(meta.get("ext", ""), segments[0], "")
            all_urls = ([init_url] if init_url else []) + segments
            seg_headers = {"User-Agent": HTTP_SESSION.headers["User-Agent"]}

            def generate_hls():
                for seg_url in all_urls:
                    try:
                        with HTTP_SESSION.get(
                            seg_url, headers=seg_headers, stream=True, timeout=(10, 25)
                        ) as sr:
                            if sr.status_code >= 400:
                                break
                            for ch in sr.iter_content(chunk_size=131072):
                                if ch:
                                    yield ch
                    except Exception:
                        break

            return Response(
                stream_with_context(generate_hls()),
                status=200,
                headers={"Content-Type": ctype, "Cache-Control": "no-store"},
            )
        except Exception as e:
            print(f"[Rift stream 502] hls {track_id}: {e}", flush=True)
            return jsonify({"error": f"Ошибка сборки HLS-аудио: {e}"}), 502

    range_header = request.headers.get("Range")
    req_headers = dict(meta.get("headers") or {})
    if "User-Agent" not in req_headers:
        req_headers["User-Agent"] = HTTP_SESSION.headers["User-Agent"]
    if range_header:
        req_headers["Range"] = range_header

    def open_upstream(stream_meta: dict, headers: dict):
        return HTTP_SESSION.get(
            stream_meta["url"],
            headers=headers,
            stream=True,
            timeout=(10, 30),
        )

    upstream = None
    try:
        upstream = open_upstream(meta, req_headers)
        if upstream.status_code in (403, 410) and not force_refresh:
            upstream.close()
            cache_delete(_stream_cache, track_id)
            meta = extract_stream_info(track_id, force_refresh=True, source_url=source_url)
            req_headers = dict(meta.get("headers") or {})
            if "User-Agent" not in req_headers:
                req_headers["User-Agent"] = HTTP_SESSION.headers["User-Agent"]
            if range_header:
                req_headers["Range"] = range_header
            upstream = open_upstream(meta, req_headers)

        if upstream.status_code >= 400:
            code = upstream.status_code
            upstream.close()
            print(f"[Rift stream 502] upstream {track_id}: HTTP {code}", flush=True)
            return jsonify({"error": f"Источник вернул HTTP {code}"}), 502
    except Exception as e:
        if upstream is not None:
            upstream.close()
        print(f"[Rift stream 502] network {track_id}: {e}", flush=True)
        return jsonify({"error": f"Ошибка сети при стриминге: {e}"}), 502

    resp_headers = {
        "Content-Type": upstream.headers.get("Content-Type") or meta["content_type"],
        "Accept-Ranges": upstream.headers.get("Accept-Ranges") or "bytes",
        "Cache-Control": "no-store",
    }
    if upstream.headers.get("Content-Length"):
        resp_headers["Content-Length"] = upstream.headers["Content-Length"]
    if upstream.headers.get("Content-Range"):
        resp_headers["Content-Range"] = upstream.headers["Content-Range"]

    status_code = 206 if upstream.status_code == 206 else 200
    ctype_final = resp_headers["Content-Type"]
    can_tee_cache = (
        status_code == 200
        and not range_header
        and int(resp_headers.get("Content-Length") or 0) <= AUDIO_PREFETCH_MAX_BYTES
    )

    def generate():
        tee_buf = bytearray() if can_tee_cache else None
        completed = False
        try:
            # Первый чанк 32 КБ — браузер начинает декодировать и играть максимально быстро!
            it = upstream.iter_content(chunk_size=32768)
            first = next(it, None)
            if first:
                if tee_buf is not None:
                    tee_buf.extend(first)
                yield first
            for chunk in upstream.iter_content(chunk_size=131072):
                if chunk:
                    if tee_buf is not None:
                        if len(tee_buf) + len(chunk) <= AUDIO_PREFETCH_MAX_BYTES:
                            tee_buf.extend(chunk)
                        else:
                            tee_buf = None
                    yield chunk
            completed = True
        finally:
            upstream.close()
            if completed and tee_buf:
                hls_cache_set(track_id, bytes(tee_buf), ctype_final)

    return Response(stream_with_context(generate()), status=status_code, headers=resp_headers)


@app.route("/api/img_proxy")
def api_img_proxy():
    url = request.args.get("url", "").strip()
    if not url:
        return Response(status=400)
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    allowed = any(host == s or host.endswith("." + s) for s in ALLOWED_IMAGE_HOST_SUFFIXES)
    if parsed.scheme not in ("http", "https") or not allowed:
        return Response(status=403)
    try:
        r = HTTP_SESSION.get(url, timeout=8)
        if r.status_code != 200:
            return Response(status=502)
        return Response(
            r.content,
            status=200,
            headers={
                "Content-Type": r.headers.get("Content-Type", "image/jpeg"),
                "Cache-Control": "public, max-age=86400",
                "Access-Control-Allow-Origin": "*",
            },
        )
    except Exception:
        return Response(status=502)


# ==============================================================================
# LIBRARY API (LOCAL LIKES, PLAYLISTS, HISTORY, IMPORT/EXPORT)
# ==============================================================================


@app.route("/api/library")
def api_library():
    with get_db() as conn:
        likes_rows = conn.execute(
            """
            SELECT t.* FROM likes l
            JOIN tracks t ON t.id = l.track_id
            WHERE t.source IN ('ym', 'ytm', 'sc')
            ORDER BY l.added_at DESC
            """
        ).fetchall()

        pl_rows = conn.execute(
            """
            SELECT p.id, p.name, p.description, p.created_at,
                   COUNT(pt.track_id) AS track_count,
                   (
                       SELECT t.cover FROM playlist_tracks pt2
                       JOIN tracks t ON t.id = pt2.track_id
                       WHERE pt2.playlist_id = p.id AND t.cover != ''
                       ORDER BY pt2.position ASC LIMIT 1
                   ) AS cover
            FROM playlists p
            LEFT JOIN playlist_tracks pt ON pt.playlist_id = p.id
            GROUP BY p.id
            ORDER BY p.created_at DESC
            """
        ).fetchall()

        hist_rows = conn.execute(
            """
            SELECT t.*, MAX(h.played_at) AS last_played
            FROM history h
            JOIN tracks t ON t.id = h.track_id
            WHERE t.source IN ('ym', 'ytm', 'sc')
            GROUP BY t.id
            ORDER BY last_played DESC
            LIMIT 24
            """
        ).fetchall()

        dislike_rows = conn.execute("SELECT track_id FROM dislikes ORDER BY added_at DESC").fetchall()

    return jsonify(
        {
            "likes": [row_to_track(r) for r in likes_rows],
            "dislikes": [r["track_id"] for r in dislike_rows],
            "playlists": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "description": r["description"] or "",
                    "track_count": r["track_count"],
                    "cover": r["cover"] or "",
                }
                for r in pl_rows
            ],
            "history": [row_to_track(r) for r in hist_rows],
        }
    )


@app.route("/api/likes/toggle", methods=["POST"])
def api_toggle_like():
    data = request.get_json(silent=True) or {}
    track = data.get("track") or data
    tid = str(track.get("id") or "").strip()
    if not tid:
        return jsonify({"error": "Не указан id трека"}), 400

    with get_db() as conn:
        upsert_track(conn, track)
        existing = conn.execute(
            "SELECT 1 FROM likes WHERE track_id = ?", (tid,)
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM likes WHERE track_id = ?", (tid,))
            liked = False
        else:
            conn.execute(
                "INSERT INTO likes (track_id, added_at) VALUES (?, ?)", (tid, time.time())
            )
            liked = True
    if liked:
        try:
            with get_db() as conn:
                conn.execute("DELETE FROM dislikes WHERE track_id = ?", (tid,))
            record_taste_signal(track, "like")
            cache_delete(_data_cache, "taste_for_you")
        except Exception:
            pass
    return jsonify({"liked": liked, "track_id": tid})


@app.route("/api/dislikes/toggle", methods=["POST"])
def api_toggle_dislike():
    data = request.get_json(silent=True) or {}
    track = data.get("track") or data
    tid = str(track.get("id") or "").strip()
    if not tid:
        return jsonify({"error": "Не указан id трека"}), 400

    with get_db() as conn:
        upsert_track(conn, track)
        existing = conn.execute("SELECT 1 FROM dislikes WHERE track_id = ?", (tid,)).fetchone()
        if existing:
            conn.execute("DELETE FROM dislikes WHERE track_id = ?", (tid,))
            disliked = False
        else:
            conn.execute("DELETE FROM likes WHERE track_id = ?", (tid,))
            conn.execute("INSERT INTO dislikes (track_id, added_at) VALUES (?, ?)", (tid, time.time()))
            disliked = True

    if disliked:
        try:
            record_taste_signal(track, "dislike")
            cache_delete(_data_cache, "taste_for_you")
        except Exception:
            pass
        # Если это трек Яндекс Музыки — передаём дизлайк и в ЯМ в фоне
        if tid.startswith("ym_") and get_ym_client() is not None:
            def _ym_dis():
                try:
                    c = get_ym_client()
                    raw = tid[3:].split(":")[0]
                    if c and hasattr(c, "users_dislikes_tracks_add"):
                        c.users_dislikes_tracks_add([raw])
                except Exception:
                    pass
            _prefetch_pool.submit(_ym_dis)

    return jsonify({"disliked": disliked, "track_id": tid})


@app.route("/api/history", methods=["POST"])
def api_record_history():
    data = request.get_json(silent=True) or {}
    track = data.get("track") or data
    tid = str(track.get("id") or "").strip()
    if not tid:
        return jsonify({"ok": False}), 400
    with get_db() as conn:
        upsert_track(conn, track)
        conn.execute(
            "INSERT INTO history (track_id, played_at) VALUES (?, ?)", (tid, time.time())
        )
        conn.execute(
            """
            DELETE FROM history WHERE id NOT IN (
                SELECT id FROM history ORDER BY played_at DESC LIMIT 200
            )
            """
        )
    return jsonify({"ok": True})


@app.route("/api/playlists", methods=["POST"])
def api_create_playlist():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()
    description = str(data.get("description") or "").strip()
    if not name:
        return jsonify({"error": "Введите название плейлиста"}), 400
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO playlists (name, description, created_at) VALUES (?, ?, ?)",
            (name[:80], description[:240], time.time()),
        )
        pid = cur.lastrowid
    return jsonify({"id": pid, "name": name[:80], "description": description[:240], "track_count": 0, "cover": ""})


@app.route("/api/playlists/<int:playlist_id>", methods=["GET", "DELETE"])
def api_playlist_detail(playlist_id: int):
    with get_db() as conn:
        pl = conn.execute(
            "SELECT id, name, description, created_at FROM playlists WHERE id = ?",
            (playlist_id,),
        ).fetchone()
        if not pl:
            return jsonify({"error": "Плейлист не найден"}), 404

        if request.method == "DELETE":
            conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
            return jsonify({"deleted": True})

        rows = conn.execute(
            """
            SELECT t.* FROM playlist_tracks pt
            JOIN tracks t ON t.id = pt.track_id
            WHERE pt.playlist_id = ? AND t.source IN ('ym', 'ytm', 'sc')
            ORDER BY pt.position ASC, pt.added_at ASC
            """,
            (playlist_id,),
        ).fetchall()

    tracks = [row_to_track(r) for r in rows]
    cover = next((t["cover"] for t in tracks if t["cover"]), "")
    return jsonify(
        {
            "id": pl["id"],
            "name": pl["name"],
            "description": pl["description"] or "",
            "cover": cover,
            "tracks": tracks,
        }
    )


@app.route("/api/playlists/<int:playlist_id>/tracks", methods=["POST", "DELETE"])
def api_playlist_tracks(playlist_id: int):
    data = request.get_json(silent=True) or {}
    with get_db() as conn:
        pl = conn.execute("SELECT id FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
        if not pl:
            return jsonify({"error": "Плейлист не найден"}), 404

        if request.method == "DELETE":
            tid = str(data.get("track_id") or "").strip()
            conn.execute(
                "DELETE FROM playlist_tracks WHERE playlist_id = ? AND track_id = ?",
                (playlist_id, tid),
            )
            return jsonify({"removed": True})

        track = data.get("track") or data
        tid = str(track.get("id") or "").strip()
        if not tid:
            return jsonify({"error": "Не указан трек"}), 400
        upsert_track(conn, track)
        max_pos = conn.execute(
            "SELECT COALESCE(MAX(position), -1) FROM playlist_tracks WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT OR IGNORE INTO playlist_tracks (playlist_id, track_id, position, added_at)
            VALUES (?, ?, ?, ?)
            """,
            (playlist_id, tid, max_pos + 1, time.time()),
        )
    return jsonify({"added": True})


@app.route("/api/library/export")
def api_library_export():
    with get_db() as conn:
        likes = [
            row_to_track(r)
            for r in conn.execute(
                "SELECT t.* FROM likes l JOIN tracks t ON t.id = l.track_id ORDER BY l.added_at DESC"
            ).fetchall()
        ]
        history = [
            row_to_track(r)
            for r in conn.execute(
                """
                SELECT t.*, MAX(h.played_at) AS lp FROM history h
                JOIN tracks t ON t.id = h.track_id
                GROUP BY t.id ORDER BY lp DESC LIMIT 50
                """
            ).fetchall()
        ]
        playlists = []
        for p in conn.execute("SELECT * FROM playlists ORDER BY created_at DESC").fetchall():
            pt = [
                row_to_track(r)
                for r in conn.execute(
                    """
                    SELECT t.* FROM playlist_tracks pt
                    JOIN tracks t ON t.id = pt.track_id
                    WHERE pt.playlist_id = ?
                    ORDER BY pt.position ASC
                    """,
                    (p["id"],),
                ).fetchall()
            ]
            playlists.append(
                {
                    "name": p["name"],
                    "description": p["description"] or "",
                    "tracks": pt,
                }
            )

    export_data = {
        "app": "Rift",
        "version": 1,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "likes": likes,
        "playlists": playlists,
        "history": history,
    }
    return Response(
        json.dumps(export_data, ensure_ascii=False, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=rift-library.json"},
    )


@app.route("/api/library/import", methods=["POST"])
def api_library_import():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Неверный формат JSON"}), 400

    now = time.time()
    imported_likes = 0
    imported_playlists = 0

    with get_db() as conn:
        for idx, t in enumerate(payload.get("likes") or []):
            if isinstance(t, dict) and t.get("id"):
                upsert_track(conn, t)
                conn.execute(
                    "INSERT OR IGNORE INTO likes (track_id, added_at) VALUES (?, ?)",
                    (str(t["id"]), now - idx),
                )
                imported_likes += 1

        for pl in payload.get("playlists") or []:
            if not isinstance(pl, dict) or not pl.get("name"):
                continue
            cur = conn.execute(
                "INSERT INTO playlists (name, description, created_at) VALUES (?, ?, ?)",
                (str(pl["name"])[:80], str(pl.get("description") or "")[:240], now),
            )
            pid = cur.lastrowid
            imported_playlists += 1
            for pos, t in enumerate(pl.get("tracks") or []):
                if isinstance(t, dict) and t.get("id"):
                    upsert_track(conn, t)
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO playlist_tracks (playlist_id, track_id, position, added_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (pid, str(t["id"]), pos, now),
                    )

        for idx, t in enumerate(payload.get("history") or []):
            if isinstance(t, dict) and t.get("id"):
                upsert_track(conn, t)
                conn.execute(
                    "INSERT INTO history (track_id, played_at) VALUES (?, ?)",
                    (str(t["id"]), now - idx),
                )

    return jsonify(
        {
            "ok": True,
            "imported_likes": imported_likes,
            "imported_playlists": imported_playlists,
        }
    )


# ==============================================================================
# FRONTEND (RIFT SPA: YANDEX MUSIC + YTM + DEEZER + VK + BILIBILI + RADIO)
# ==============================================================================


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<meta name="theme-color" content="#0a0a0d">
<title>Rift — Футуристичный музыкальный портал</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop offset='0%25' stop-color='%2300f5d4'/%3E%3Cstop offset='50%25' stop-color='%236366f1'/%3E%3Cstop offset='100%25' stop-color='%23d946ef'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='64' height='64' rx='16' fill='%23080912' stroke='url(%23g)' stroke-width='2.5'/%3E%3Cpolygon points='32,9 51,20 51,44 32,55 13,44 13,20' fill='%230d1020' stroke='%2367e8f9' stroke-width='2'/%3E%3Cpolygon points='20,44 29,18 34,18 26,44' fill='%2300f5d4'/%3E%3Cpolygon points='44,20 35,46 30,46 38,20' fill='%23d946ef'/%3E%3Cpolygon points='28,25 41,32 28,39 31,32' fill='%23ffffff'/%3E%3C/svg%3E">
<style>
:root {
    --bg: #0a0a0d;
    --bg-sidebar: #0d0d12;
    --card: #121216;
    --card-hover: #1e1e26;
    --border: rgba(255, 255, 255, 0.08);
    --border-strong: rgba(255, 255, 255, 0.16);
    --accent: #1ed760;
    --accent-hover: #2ce46e;
    --accent-soft: rgba(30, 215, 96, 0.16);
    --ym-accent: #ffcc00;
    --sc-accent: #ff5500;
    --rift-cyan: #22d3ee;
    --rift-violet: #8b5cf6;
    --dynamic-rgb: 30, 215, 96;
    --text: #f5f7fa;
    --text-sub: #a1a6b8;
    --text-muted: #666b7d;
    --player-h: 86px;
    --sidebar-w: 234px;
    --radius-lg: 16px;
    --radius-md: 12px;
}

* {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
    -webkit-tap-highlight-color: transparent;
}

html, body {
    height: 100%;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "SF Pro Display", "Segoe UI", Roboto, sans-serif;
    overflow: hidden;
    overflow: clip;
    -webkit-font-smoothing: antialiased;
}

button, input { font-family: inherit; color: inherit; }
.tabular { font-variant-numeric: tabular-nums; }

.app-shell {
    display: grid;
    grid-template-columns: var(--sidebar-w) 1fr;
    height: calc(100vh - var(--player-h));
    position: relative;
}

.sidebar {
    background: var(--bg-sidebar);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    padding: 18px 14px 14px;
    gap: 14px;
    overflow: hidden;
    z-index: 10;
}

.brand {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 4px 8px;
    cursor: pointer;
    user-select: none;
}

.rift-logo {
    width: 38px;
    height: 38px;
    border-radius: 12px;
    background: conic-gradient(from 120deg, var(--accent), var(--rift-cyan), var(--rift-violet), var(--ym-accent), var(--sc-accent), var(--accent));
    padding: 2px;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 6px 22px rgba(var(--dynamic-rgb), 0.3);
    transition: box-shadow 0.5s ease;
}

.rift-logo-inner {
    width: 100%;
    height: 100%;
    border-radius: 10px;
    background: #0b0b10;
    display: flex;
    align-items: center;
    justify-content: center;
}

.brand-name { font-size: 20px; font-weight: 900; letter-spacing: -0.6px; line-height: 1; }
.brand-tag { font-size: 10px; color: var(--text-sub); text-transform: uppercase; letter-spacing: 0.9px; margin-top: 3px; }

.nav-group { display: flex; flex-direction: column; gap: 3px; }

.nav-item {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 9px 12px;
    border-radius: var(--radius-md);
    border: none;
    background: transparent;
    color: var(--text-sub);
    font-size: 13.5px;
    font-weight: 650;
    cursor: pointer;
    text-align: left;
    transition: background 0.16s ease, color 0.16s ease;
}
.nav-item:hover { background: var(--card-hover); color: var(--text); }
.nav-item.active { background: rgba(30, 215, 96, 0.13); color: var(--accent); }
.nav-item.ym-item.active { background: rgba(255, 204, 0, 0.14); color: var(--ym-accent); }

.ym-sidebar-section {
    border-top: 1px solid var(--border);
    padding-top: 10px;
    display: none;
    flex-direction: column;
    gap: 3px;
}
.ym-sidebar-section.visible { display: flex; }
.ym-sec-label {
    font-size: 10.5px;
    font-weight: 800;
    color: var(--ym-accent);
    text-transform: uppercase;
    letter-spacing: 0.8px;
    padding: 0 10px 4px;
    display: flex;
    align-items: center;
    justify-content: space-between;
}

.sidebar-lib {
    flex: 1;
    display: flex;
    flex-direction: column;
    min-height: 0;
    border-top: 1px solid var(--border);
    padding-top: 12px;
}

.sidebar-lib-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 8px 8px;
}
.sidebar-lib-title {
    font-size: 11px;
    font-weight: 750;
    color: var(--text-sub);
    text-transform: uppercase;
    letter-spacing: 0.7px;
}
.sidebar-icon-btn {
    width: 26px;
    height: 26px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text-sub);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
}
.sidebar-icon-btn:hover { background: var(--card-hover); color: var(--accent); border-color: rgba(30, 215, 96, 0.4); }

.sidebar-playlists {
    flex: 1;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 3px;
    padding-right: 4px;
}
.sidebar-playlists::-webkit-scrollbar,
.main-scroll::-webkit-scrollbar,
.drawer-body::-webkit-scrollbar { width: 6px; }
.sidebar-playlists::-webkit-scrollbar-thumb,
.main-scroll::-webkit-scrollbar-thumb,
.drawer-body::-webkit-scrollbar-thumb { background: rgba(255, 255, 255, 0.12); border-radius: 99px; }

.pl-nav-item {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 7px 9px;
    border-radius: 10px;
    border: none;
    background: transparent;
    cursor: pointer;
    text-align: left;
    width: 100%;
}
.pl-nav-item:hover { background: var(--card-hover); }
.pl-nav-item.active { background: rgba(255, 255, 255, 0.08); }

.pl-thumb {
    width: 34px;
    height: 34px;
    border-radius: 8px;
    background: var(--card);
    object-fit: cover;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
}
.pl-thumb.likes { background: linear-gradient(135deg, #4f46e5, #1ed760); color: #fff; }
.pl-nav-meta { min-width: 0; flex: 1; }
.pl-nav-name { font-size: 13px; font-weight: 650; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pl-nav-sub { font-size: 11px; color: var(--text-sub); margin-top: 1px; }

.sidebar-footer {
    display: flex;
    gap: 6px;
    padding-top: 10px;
    border-top: 1px solid var(--border);
}
.mini-action-btn {
    flex: 1;
    padding: 7px 8px;
    border-radius: 9px;
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text-sub);
    font-size: 11px;
    font-weight: 650;
    cursor: pointer;
}
.mini-action-btn:hover { background: var(--card-hover); color: var(--text); }

.main-area {
    position: relative;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    background: var(--bg);
}

.dynamic-bg {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 340px;
    background:
        radial-gradient(ellipse 68% 78% at 20% 0%, rgba(var(--dynamic-rgb), 0.24) 0%, transparent 72%),
        radial-gradient(ellipse 52% 62% at 86% 8%, rgba(139, 92, 246, 0.12) 0%, transparent 70%);
    pointer-events: none;
    z-index: 0;
}

.warp-overlay {
    position: fixed;
    inset: 0;
    pointer-events: none;
    z-index: 200;
    background: radial-gradient(circle at 50% 45%, rgba(var(--dynamic-rgb), 0.2), transparent 65%);
    opacity: 0;
    transition: opacity 0.32s ease;
}
.warp-overlay.active { opacity: 1; }

.topbar {
    position: relative;
    z-index: 5;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 18px;
    min-height: 54px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.05);
    background: rgba(6, 7, 11, 0.96);
}

.search-box {
    flex: 1;
    max-width: 520px;
    position: relative;
    display: flex;
    align-items: center;
}
.search-box svg { position: absolute; left: 14px; color: var(--text-sub); pointer-events: none; }
.search-input {
    width: 100%;
    background: rgba(255, 255, 255, 0.07);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 10px 38px 10px 40px;
    font-size: 14px;
    outline: none;
    transition: border-color 0.2s ease, background 0.2s ease, box-shadow 0.2s ease;
}
.search-input:focus {
    background: rgba(255, 255, 255, 0.11);
    border-color: rgba(30, 215, 96, 0.55);
    box-shadow: 0 0 0 3px rgba(30, 215, 96, 0.12);
}
.search-clear {
    position: absolute;
    right: 10px;
    width: 24px;
    height: 24px;
    border-radius: 50%;
    border: none;
    background: rgba(255, 255, 255, 0.1);
    color: var(--text-sub);
    cursor: pointer;
    display: none;
    align-items: center;
    justify-content: center;
    font-size: 12px;
}
.search-clear.show { display: flex; }

.topbar-right { margin-left: auto; display: flex; align-items: center; gap: 8px; }

.wave-pill-btn {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 9px 15px;
    border-radius: 999px;
    border: 1px solid rgba(30, 215, 96, 0.35);
    background: rgba(30, 215, 96, 0.12);
    color: var(--accent);
    font-size: 13px;
    font-weight: 750;
    cursor: pointer;
    transition: all 0.18s ease;
}
.wave-pill-btn:hover { background: var(--accent); color: #051109; }
.wave-pill-btn.ym-ready {
    border-color: rgba(255, 204, 0, 0.45);
    background: rgba(255, 204, 0, 0.14);
    color: var(--ym-accent);
}
.wave-pill-btn.ym-ready:hover { background: var(--ym-accent); color: #0b0b0f; }

.main-scroll {
    position: relative;
    z-index: 2;
    flex: 1;
    overflow-y: auto;
    padding: 22px 26px 40px;
}

.portal-banner {
    position: relative;
    overflow: hidden;
    border-radius: 20px;
    padding: 24px 28px;
    margin-bottom: 24px;
    background: linear-gradient(135deg, rgba(18, 18, 26, 0.92), rgba(14, 18, 22, 0.88));
    border: 1px solid var(--border-strong);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 20px;
    box-shadow: 0 18px 46px rgba(0, 0, 0, 0.42);
}
.portal-banner::before {
    content: "";
    position: absolute;
    inset: 0;
    background:
        radial-gradient(circle at 76% 45%, rgba(255, 196, 70, 0.16) 0%, transparent 56%),
        radial-gradient(circle at 18% 80%, rgba(0, 245, 212, 0.1) 0%, transparent 52%);
    pointer-events: none;
}

.portal-content { position: relative; z-index: 1; max-width: 560px; }
.portal-kicker {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.9px;
    text-transform: uppercase;
    color: var(--rift-cyan);
    margin-bottom: 8px;
}
.portal-title { font-size: 27px; font-weight: 900; letter-spacing: -0.7px; margin-bottom: 8px; }
.portal-desc { font-size: 13.5px; color: var(--text-sub); line-height: 1.45; }

.portal-actions { position: relative; z-index: 1; display: flex; gap: 10px; flex-wrap: wrap; flex-shrink: 0; }

.portal-cta {
    display: inline-flex;
    align-items: center;
    gap: 9px;
    background: var(--accent);
    color: #06120a;
    border: none;
    border-radius: 999px;
    padding: 13px 22px;
    font-size: 14px;
    font-weight: 850;
    cursor: pointer;
    box-shadow: 0 8px 28px rgba(30, 215, 96, 0.34);
    transition: transform 0.15s ease, filter 0.18s ease;
}
.portal-cta.ym-cta {
    background: var(--ym-accent);
    color: #09090d;
    box-shadow: 0 8px 28px rgba(255, 204, 0, 0.32);
}
.portal-cta:hover { filter: brightness(1.06); transform: scale(1.03); }

.section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin: 22px 0 14px;
    gap: 12px;
}
.section-title { font-size: 20px; font-weight: 850; letter-spacing: -0.4px; }
.section-sub { font-size: 12.5px; color: var(--text-sub); }

.cards-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
    gap: 14px;
}

.media-card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius-lg);
    padding: 13px;
    cursor: pointer;
    transition: background 0.18s ease, transform 0.18s ease, border-color 0.18s ease;
    position: relative;
}
.media-card:hover { background: var(--card-hover); border-color: var(--border-strong); transform: translateY(-2px); }

.media-card-img-wrap {
    position: relative;
    width: 100%;
    aspect-ratio: 1 / 1;
    border-radius: 10px;
    overflow: hidden;
    background: #1b1b24;
    margin-bottom: 11px;
}
.media-card-img-wrap.round { border-radius: 50%; }
.media-card-img { width: 100%; height: 100%; object-fit: cover; display: block; }

.card-play-fab {
    position: absolute;
    right: 8px;
    bottom: 8px;
    width: 42px;
    height: 42px;
    border-radius: 50%;
    background: var(--accent);
    color: #051109;
    border: none;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 8px 22px rgba(0, 0, 0, 0.5);
    opacity: 0;
    transform: translateY(6px);
    transition: all 0.2s ease;
}
.media-card:hover .card-play-fab { opacity: 1; transform: translateY(0); }
.media-card-title { font-size: 14px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-bottom: 4px; }
.media-card-sub { font-size: 12px; color: var(--text-sub); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.filter-pills { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 18px; }
.filter-pill {
    padding: 8px 15px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text-sub);
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.15s ease;
}
.filter-pill:hover { background: var(--card-hover); color: var(--text); }
.filter-pill.active { background: var(--text); color: #0a0a0d; border-color: var(--text); }
.filter-pill.ym.active { background: var(--ym-accent); color: #0a0a0d; border-color: var(--ym-accent); }
.filter-pill.sc.active { background: var(--sc-accent); color: #fff; border-color: var(--sc-accent); }

.detail-hero {
    display: flex;
    align-items: flex-end;
    gap: 22px;
    margin-bottom: 24px;
    padding-bottom: 18px;
    border-bottom: 1px solid var(--border);
}
.detail-cover {
    width: 184px;
    height: 184px;
    border-radius: 16px;
    object-fit: cover;
    background: var(--card);
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.55);
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
}
.detail-cover.round { border-radius: 50%; }
.detail-cover.likes-grad { background: linear-gradient(135deg, #4f46e5, #1ed760); }
.detail-cover.ym-grad { background: linear-gradient(135deg, #ffcc00, #ff7b00); color: #0a0a0d; }
.detail-meta { min-width: 0; flex: 1; }
.detail-type { font-size: 11px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.9px; color: var(--accent); margin-bottom: 6px; }
.detail-type.ym { color: var(--ym-accent); }
.detail-title { font-size: 34px; font-weight: 900; letter-spacing: -0.9px; line-height: 1.08; margin-bottom: 10px; }
.detail-sub { font-size: 13.5px; color: var(--text-sub); margin-bottom: 16px; }
.detail-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }

.btn-primary {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    background: var(--accent);
    color: #051109;
    border: none;
    border-radius: 999px;
    padding: 11px 22px;
    font-size: 14px;
    font-weight: 800;
    cursor: pointer;
}
.btn-primary.ym { background: var(--ym-accent); color: #09090d; }
.btn-primary:hover { filter: brightness(1.06); transform: scale(1.02); }

.btn-ghost {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    background: rgba(255, 255, 255, 0.06);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 10px 16px;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
}
.btn-ghost:hover { background: var(--card-hover); }
.btn-ghost.danger:hover { background: rgba(239, 68, 68, 0.16); color: #f87171; border-color: rgba(239, 68, 68, 0.35); }

.load-more-btn {
    width: 100%;
    margin-top: 14px;
    padding: 12px;
    border-radius: var(--radius-md);
    background: var(--card);
    border: 1px solid var(--border-strong);
    color: var(--accent);
    font-weight: 750;
    font-size: 13.5px;
    cursor: pointer;
}
.load-more-btn:hover { background: var(--card-hover); }

.track-list { display: flex; flex-direction: column; gap: 4px; }

.track-row {
    display: grid;
    grid-template-columns: 32px 46px 1fr auto auto auto auto;
    align-items: center;
    gap: 12px;
    padding: 8px 12px;
    border-radius: var(--radius-md);
    border: 1px solid transparent;
    cursor: pointer;
    transition: background 0.14s ease, border-color 0.14s ease;
}
.track-row:hover { background: var(--card-hover); }
.track-row.active { background: rgba(30, 215, 96, 0.11); border-color: rgba(30, 215, 96, 0.32); }
.track-row.active.src-ym { background: rgba(255, 204, 0, 0.11); border-color: rgba(255, 204, 0, 0.36); }
.track-row.active.src-sc { background: rgba(255, 85, 0, 0.11); border-color: rgba(255, 85, 0, 0.34); }

.tr-idx { text-align: center; font-size: 13px; color: var(--text-muted); }
.track-row.active .tr-idx { color: var(--accent); font-weight: 800; }
.track-row.active.src-ym .tr-idx { color: var(--ym-accent); }
.track-row.active.src-sc .tr-idx { color: var(--sc-accent); }

.tr-cover-wrap { position: relative; width: 44px; height: 44px; border-radius: 8px; overflow: hidden; background: #1b1b24; }
.tr-cover { width: 100%; height: 100%; object-fit: cover; display: block; }
.track-row.active .tr-cover { filter: brightness(0.45); }

.eq-mini { position: absolute; inset: 0; display: none; align-items: center; justify-content: center; color: var(--accent); }
.track-row.active .eq-mini { display: flex; }
.track-row.active.src-ym .eq-mini { color: var(--ym-accent); }
.track-row.active.src-sc .eq-mini { color: var(--sc-accent); }
body.theme-dark .track-row.active .eq-mini,
body.theme-dark .track-row.active.src-ym .eq-mini,
body.theme-dark .track-row.active.src-sc .eq-mini { color: #ffffff; }

.tr-info { min-width: 0; }
.tr-title { font-size: 14px; font-weight: 650; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.track-row.active .tr-title { color: var(--accent); }
.track-row.active.src-ym .tr-title { color: var(--ym-accent); }
.track-row.active.src-sc .tr-title { color: #ff7a33; }

.tr-sub {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: 2px;
    font-size: 12px;
    color: var(--text-sub);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.tr-artist-link {
    cursor: pointer;
    transition: color 0.14s ease;
}
.tr-artist-link:hover {
    color: var(--text);
    text-decoration: underline;
    text-underline-offset: 2px;
}
.card-src-pill {
    position: absolute;
    left: 8px;
    top: 8px;
    font-size: 9.5px;
    font-weight: 800;
    padding: 2px 6px;
    border-radius: 6px;
    background: rgba(5, 6, 10, 0.82);
    border: 1px solid rgba(255, 255, 255, 0.12);
    letter-spacing: 0.3px;
    z-index: 2;
}
.card-src-pill.ym { color: var(--ym-accent); border-color: rgba(255, 204, 0, 0.4); }
.card-src-pill.sc { color: #ff7a33; border-color: rgba(255, 85, 0, 0.45); }
.card-src-pill.ytm { color: var(--accent); border-color: rgba(30, 215, 96, 0.35); }
body.theme-dark .card-src-pill.ym,
body.theme-dark .card-src-pill.sc,
body.theme-dark .card-src-pill.ytm { color: #cfd4df; border-color: rgba(255, 255, 255, 0.14); }
.detail-type.sc { color: #ff7a33; }
.btn-primary.sc { background: var(--sc-accent); color: #ffffff; }

.src-badge { font-size: 9.5px; font-weight: 800; padding: 1.5px 5.5px; border-radius: 5px; letter-spacing: 0.3px; flex-shrink: 0; }
.src-badge.ytm { background: rgba(30, 215, 96, 0.14); color: var(--accent); }
.src-badge.ym { background: rgba(255, 204, 0, 0.16); color: #ffd633; }
.src-badge.sc { background: rgba(255, 85, 0, 0.18); color: #ff7a33; }

.tr-act-btn {
    width: 32px;
    height: 32px;
    border-radius: 50%;
    border: none;
    background: transparent;
    color: var(--text-sub);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
}
.tr-act-btn:hover { background: rgba(255, 255, 255, 0.09); color: var(--text); }
.tr-act-btn.liked { color: var(--accent); }
.tr-dur { font-size: 12.5px; color: var(--text-sub); min-width: 38px; text-align: right; }

.skeleton {
    background: linear-gradient(90deg, #16161d 25%, #22222d 50%, #16161d 75%);
    background-size: 200% 100%;
    animation: shimmer 1.3s infinite linear;
    border-radius: 10px;
}
@keyframes shimmer { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }
.skel-row { height: 58px; margin-bottom: 6px; border-radius: 12px; }
.skel-card { height: 224px; border-radius: 16px; }

.empty-box {
    background: var(--card);
    border: 1px dashed var(--border-strong);
    border-radius: 18px;
    padding: 36px 20px;
    text-align: center;
    color: var(--text-sub);
    font-size: 14px;
    line-height: 1.5;
}
.empty-box strong { display: block; color: var(--text); font-size: 16px; margin-bottom: 6px; }

.player-bar {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    height: var(--player-h);
    background: rgba(12, 12, 17, 0.94);
    
    border-top: 1px solid var(--border-strong);
    display: grid;
    grid-template-columns: minmax(250px, 330px) minmax(280px, 1fr) minmax(205px, 245px);
    align-items: center;
    gap: 18px;
    padding: 0 20px;
    z-index: 60;
}

.player-left { display: flex; align-items: center; gap: 12px; min-width: 0; }
.np-cover { width: 54px; height: 54px; border-radius: 10px; object-fit: cover; background: #1b1b24; border: 1px solid var(--border); flex-shrink: 0; cursor: pointer; }
.np-meta { min-width: 0; flex: 1; }
.np-title { font-size: 14px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.np-artist { font-size: 12px; color: var(--text-sub); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
.np-status { font-size: 10.5px; color: var(--accent); margin-top: 2px; min-height: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
body.playing-ym .np-status { color: var(--ym-accent); }
body.playing-sc .np-status { color: #ff7a33; }

.player-center { display: flex; flex-direction: column; align-items: center; gap: 6px; min-width: 0; }
.ctrl-row { display: flex; align-items: center; gap: 10px; }

.ctrl-btn {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    border: none;
    background: transparent;
    color: var(--text-sub);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
}
.ctrl-btn:hover { color: var(--text); background: rgba(255, 255, 255, 0.08); }
.ctrl-btn.active { color: var(--accent); }

.play-btn {
    width: 38px;
    height: 38px;
    border-radius: 50%;
    border: none;
    background: var(--text);
    color: #08080c;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    box-shadow: 0 4px 16px rgba(255, 255, 255, 0.2);
}
.play-btn:hover { transform: scale(1.06); background: var(--accent); }
body.playing-ym .play-btn { background: var(--ym-accent); color: #09090d; }
body.playing-sc .play-btn { background: var(--sc-accent); color: #fff; }

.wave-row { width: 100%; max-width: 640px; display: flex; align-items: center; gap: 10px; }
.time-txt { font-size: 11px; color: var(--text-sub); min-width: 34px; user-select: none; }
.time-txt.right { text-align: right; }

.waveform-scrubber {
    flex: 1;
    height: 22px;
    display: flex;
    align-items: center;
    cursor: pointer;
    touch-action: none;
    position: relative;
}
.prog-track {
    position: relative;
    width: 100%;
    height: 4px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.16);
    transition: height 0.14s ease, background 0.14s ease;
}
.waveform-scrubber:hover .prog-track,
.waveform-scrubber.seeking .prog-track {
    height: 6px;
    background: rgba(255, 255, 255, 0.22);
}
.prog-buf {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    width: 0%;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.22);
    pointer-events: none;
    transition: width 0.25s ease;
}
.prog-fill {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    width: 0%;
    border-radius: 999px;
    background: linear-gradient(90deg, #1ed760 0%, #00f5d4 100%);
    box-shadow: 0 0 10px rgba(30, 215, 96, 0.45);
    pointer-events: none;
}
.prog-thumb {
    position: absolute;
    top: 50%;
    left: 0%;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: #ffffff;
    transform: translate(-50%, -50%) scale(0);
    box-shadow: 0 0 10px rgba(255, 255, 255, 0.85);
    pointer-events: none;
    transition: transform 0.14s ease;
}
.waveform-scrubber:hover .prog-thumb,
.waveform-scrubber.seeking .prog-thumb {
    transform: translate(-50%, -50%) scale(1);
}
body.playing-ym .prog-fill { background: linear-gradient(90deg, #ffcc00 0%, #ff9900 100%); box-shadow: 0 0 10px rgba(255, 204, 0, 0.45); }
body.playing-sc .prog-fill { background: linear-gradient(90deg, #ff7a29 0%, #ff4400 100%); box-shadow: 0 0 10px rgba(255, 85, 0, 0.45); }
body.playing-dz .prog-fill { background: linear-gradient(90deg, #c084fc 0%, #8b5cf6 100%); box-shadow: 0 0 10px rgba(168, 85, 247, 0.45); }
body.playing-vk .prog-fill { background: linear-gradient(90deg, #60a5fa 0%, #0077ff 100%); box-shadow: 0 0 10px rgba(0, 119, 255, 0.45); }
body.playing-bili .prog-fill { background: linear-gradient(90deg, #fb7299 0%, #f43f5e 100%); box-shadow: 0 0 10px rgba(251, 114, 153, 0.45); }
body.playing-radio .prog-fill { background: linear-gradient(90deg, #22d3ee 0%, #1ed760 100%); box-shadow: 0 0 10px rgba(34, 211, 238, 0.45); }
body.theme-light .prog-track { background: rgba(15, 23, 42, 0.14); }
body.theme-light .prog-buf { background: rgba(15, 23, 42, 0.18); }

.tr-act-btn.disliked { color: #fb7185; }
.tr-act-btn.disliked:hover { color: #f43f5e; background: rgba(244, 63, 94, 0.14); }
.btn-ghost.island-on {
    border-color: rgba(0, 245, 212, 0.52);
    color: #00f5d4;
    background: rgba(0, 245, 212, 0.1);
    box-shadow: 0 0 14px rgba(0, 245, 212, 0.14);
}

.player-right { display: flex; align-items: center; justify-content: flex-end; gap: 8px; }
.vol-wrap { display: flex; align-items: center; gap: 6px; }
.vol-slider { width: 88px; accent-color: var(--accent); cursor: pointer; }

.side-drawer {
    position: fixed;
    top: 0;
    right: 0;
    bottom: var(--player-h);
    width: 350px;
    max-width: 100vw;
    background: rgba(14, 14, 20, 0.96);
    
    border-left: 1px solid var(--border-strong);
    z-index: 70;
    display: flex;
    flex-direction: column;
    transform: translateX(100%);
    transition: transform 0.26s cubic-bezier(0.22, 1, 0.36, 1);
}
.side-drawer.open { transform: translateX(0); }
.drawer-head { display: flex; align-items: center; justify-content: space-between; padding: 16px 18px; border-bottom: 1px solid var(--border); }
.drawer-tabs { display: flex; gap: 6px; }
.drawer-tab {
    padding: 6px 12px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--text-sub);
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
}
.drawer-tab.active { background: var(--accent-soft); color: var(--accent); border-color: rgba(30, 215, 96, 0.4); }
.drawer-body { flex: 1; overflow-y: auto; padding: 16px 18px; }
.lyrics-text { white-space: pre-wrap; font-size: 15.5px; line-height: 1.72; color: rgba(245, 247, 250, 0.9); font-weight: 500; }
.lyrics-src { margin-top: 18px; font-size: 11.5px; color: var(--text-muted); }

/* New Source Colors */
.src-badge.dz { background: rgba(162, 56, 255, 0.2); color: #c084fc; }
.src-badge.vk { background: rgba(0, 119, 255, 0.2); color: #60a5fa; }
.src-badge.bili { background: rgba(251, 114, 153, 0.2); color: #fb7299; }
.src-badge.radio { background: rgba(34, 211, 238, 0.18); color: #22d3ee; }

.track-row.active.src-dz { background: rgba(162, 56, 255, 0.13); border-color: rgba(162, 56, 255, 0.4); }
.track-row.active.src-dz .tr-title, .track-row.active.src-dz .tr-idx { color: #c084fc; }
.track-row.active.src-dz .eq-mini span { background: #c084fc; }

.track-row.active.src-vk { background: rgba(0, 119, 255, 0.13); border-color: rgba(0, 119, 255, 0.4); }
.track-row.active.src-vk .tr-title, .track-row.active.src-vk .tr-idx { color: #60a5fa; }
.track-row.active.src-vk .eq-mini span { background: #60a5fa; }

.track-row.active.src-bili { background: rgba(251, 114, 153, 0.13); border-color: rgba(251, 114, 153, 0.4); }
.track-row.active.src-bili .tr-title, .track-row.active.src-bili .tr-idx { color: #fb7299; }
.track-row.active.src-bili .eq-mini span { background: #fb7299; }

.track-row.active.src-radio { background: rgba(34, 211, 238, 0.13); border-color: rgba(34, 211, 238, 0.4); }
.track-row.active.src-radio .tr-title, .track-row.active.src-radio .tr-idx { color: #22d3ee; }
.track-row.active.src-radio .eq-mini span { background: #22d3ee; }

body.playing-dz .wf-bar.played { background: linear-gradient(180deg, #c084fc 0%, #8b5cf6 100%); }
body.playing-vk .wf-bar.played { background: linear-gradient(180deg, #60a5fa 0%, #0077ff 100%); }
body.playing-bili .wf-bar.played { background: linear-gradient(180deg, #fb7299 0%, #f43f5e 100%); }
body.playing-radio .wf-bar.played { background: linear-gradient(180deg, #22d3ee 0%, #1ed760 100%); }

.filter-pill.dz.active { background: #a855f7; color: #fff; border-color: #a855f7; }
.filter-pill.vk.active { background: #0077ff; color: #fff; border-color: #0077ff; }
.filter-pill.bili.active { background: #fb7299; color: #fff; border-color: #fb7299; }
.filter-pill.radio.active { background: #22d3ee; color: #061218; border-color: #22d3ee; }

/* Bouncing Synced Karaoke Lyrics (LRCLIB) */
.lrc-stage {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 8px 0 42px;
}
.lrc-line {
    font-size: 16px;
    line-height: 1.42;
    font-weight: 700;
    color: rgba(245, 247, 250, 0.34);
    padding: 6px 10px;
    border-radius: 10px;
    cursor: pointer;
    transform-origin: left center;
    transition: color 0.22s ease, transform 0.26s cubic-bezier(0.34, 1.56, 0.64, 1), background 0.22s ease, text-shadow 0.22s ease;
    user-select: none;
}
.lrc-line:hover {
    color: rgba(245, 247, 250, 0.78);
    background: rgba(255, 255, 255, 0.05);
}
.lrc-line.past {
    color: rgba(245, 247, 250, 0.48);
}
.lrc-line.active {
    color: #ffffff;
    font-size: 19px;
    transform: translateY(-2px) scale(1.045);
    background: rgba(var(--dynamic-rgb), 0.16);
    text-shadow: 0 0 18px rgba(var(--dynamic-rgb), 0.72);
    animation: lyricJump 0.42s cubic-bezier(0.22, 1.5, 0.36, 1);
}
@keyframes lyricJump {
    0%   { transform: translateY(8px) scale(0.96); opacity: 0.75; }
    50%  { transform: translateY(-5px) scale(1.08); opacity: 1; }
    100% { transform: translateY(-2px) scale(1.045); opacity: 1; }
}
.lrc-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 10.5px;
    font-weight: 800;
    padding: 3px 8px;
    border-radius: 999px;
    background: rgba(30, 215, 96, 0.16);
    color: var(--accent);
    margin-bottom: 12px;
}
.vibe-chip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11.5px;
    font-weight: 700;
    color: var(--rift-cyan);
    background: rgba(34, 211, 238, 0.12);
    border: 1px solid rgba(34, 211, 238, 0.28);
    padding: 4px 10px;
    border-radius: 999px;
}
.live-dot {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #ef4444;
    box-shadow: 0 0 8px #ef4444;
    margin-right: 5px;
    animation: livePulse 1.2s ease-in-out infinite;
}
@keyframes livePulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.35; } }

/* Futuristic Logo Pulse */
.rift-logo.cyber-logo {
    background: none !important;
    padding: 0 !important;
    box-shadow: 0 0 22px rgba(0, 245, 212, 0.28), 0 0 18px rgba(217, 70, 239, 0.22);
    transition: transform 0.25s ease, box-shadow 0.35s ease;
}
.brand:hover .rift-logo.cyber-logo {
    transform: scale(1.06);
    box-shadow: 0 0 28px rgba(0, 245, 212, 0.5), 0 0 24px rgba(217, 70, 239, 0.4);
}

/* EQ Active indicator in player bar */
.ctrl-btn.eq-active {
    color: #00f5d4;
    background: rgba(0, 245, 212, 0.14);
    box-shadow: 0 0 12px rgba(0, 245, 212, 0.25);
}


/* ==================== RIFT v6.3 NEON OLED FRAMELESS DESIGN ==================== */

/* Subtle neon gradient frame around entire window (zero white frame!) */
body.is-desktop::after {
    content: "";
    position: fixed;
    inset: 0;
    pointer-events: none;
    z-index: 999;
    border: 1.5px solid rgba(0, 245, 212, 0.32);
    box-shadow:
        inset 0 0 0 1px rgba(139, 92, 246, 0.16),
        inset 0 0 26px rgba(0, 245, 212, 0.06);
}
body.is-desktop.theme-light::after {
    border-color: rgba(99, 102, 241, 0.25);
    box-shadow: none;
}

/* Integrated dark window controls for frameless mode */
.win-controls {
    display: none;
    align-items: center;
    gap: 4px;
    margin-left: 6px;
    padding-left: 10px;
    border-left: 1px solid rgba(255, 255, 255, 0.08);
    -webkit-app-region: no-drag;
}
body.is-desktop .win-controls { display: flex; }

.win-btn {
    width: 30px;
    height: 28px;
    border-radius: 8px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--text-sub);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}
.win-btn:hover {
    background: rgba(255, 255, 255, 0.09);
    color: var(--text);
    border-color: rgba(255, 255, 255, 0.12);
}
.win-btn.close:hover {
    background: rgba(239, 68, 68, 0.22);
    color: #ff6b6b;
    border-color: rgba(239, 68, 68, 0.45);
}

/* Drag support on topbar without blocking interactive inputs/buttons */
.topbar.pywebview-drag-region { -webkit-app-region: drag; }
.topbar input, .topbar button, .topbar .search-box, .topbar .topbar-right {
    -webkit-app-region: no-drag;
}

/* Active sidebar item — crisp neon emerald outline + soft glow */
.nav-item.active {
    background: linear-gradient(90deg, rgba(30, 215, 96, 0.15), rgba(0, 245, 212, 0.06));
    color: #34f57b;
    border: 1px solid rgba(30, 215, 96, 0.62);
    box-shadow: 0 0 16px rgba(30, 215, 96, 0.16), inset 0 0 12px rgba(30, 215, 96, 0.08);
}
.nav-item.ym-item.active {
    background: linear-gradient(90deg, rgba(255, 204, 0, 0.16), rgba(255, 140, 0, 0.06));
    color: var(--ym-accent);
    border: 1px solid rgba(255, 204, 0, 0.58);
    box-shadow: 0 0 16px rgba(255, 204, 0, 0.16);
}
.nav-item { border: 1px solid transparent; }

/* Search pill — subtle cyan/blue neon rim & halo */
.search-input {
    background: rgba(14, 16, 24, 0.85);
    border: 1px solid rgba(56, 189, 248, 0.36);
    box-shadow: 0 0 16px rgba(56, 189, 248, 0.08), inset 0 0 10px rgba(0, 245, 212, 0.03);
}
.search-input:focus {
    background: rgba(16, 20, 32, 0.96);
    border-color: rgba(0, 245, 212, 0.72);
    box-shadow: 0 0 20px rgba(0, 245, 212, 0.18), 0 0 0 2px rgba(0, 245, 212, 0.12);
}

/* Topbar "Моя волна" warm amber neon rim */
.wave-pill-btn.ym-ready {
    border: 1px solid rgba(255, 204, 0, 0.62);
    background: rgba(255, 204, 0, 0.09);
    box-shadow: 0 0 18px rgba(255, 204, 0, 0.16);
}
.wave-pill-btn:not(.ym-ready) {
    border: 1px solid rgba(30, 215, 96, 0.58);
    box-shadow: 0 0 16px rgba(30, 215, 96, 0.14);
}

/* Portal banner — warm golden/amber glass neon outline */
.portal-banner {
    border: 1px solid rgba(255, 196, 70, 0.38);
    box-shadow:
        0 18px 46px rgba(0, 0, 0, 0.55),
        0 0 26px rgba(255, 180, 50, 0.09),
        inset 0 0 24px rgba(255, 180, 50, 0.04);
}

/* Signature Neon Spectrum Glowing Cards (Emerald -> Cyan -> Blue -> Violet -> Magenta) */
.cards-grid .media-card {
    background: linear-gradient(160deg, rgba(16, 17, 24, 0.92), rgba(9, 10, 15, 0.96));
    border-width: 1px;
    border-style: solid;
    transition: transform 0.2s ease, box-shadow 0.24s ease, border-color 0.24s ease, background 0.2s ease;
}
.cards-grid .media-card:nth-child(5n+1) {
    border-color: rgba(30, 215, 96, 0.52);
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45), 0 0 18px rgba(30, 215, 96, 0.13);
}
.cards-grid .media-card:nth-child(5n+1):hover {
    border-color: rgba(30, 215, 96, 0.9);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55), 0 0 26px rgba(30, 215, 96, 0.28);
}

.cards-grid .media-card:nth-child(5n+2) {
    border-color: rgba(0, 245, 212, 0.52);
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45), 0 0 18px rgba(0, 245, 212, 0.13);
}
.cards-grid .media-card:nth-child(5n+2):hover {
    border-color: rgba(0, 245, 212, 0.92);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55), 0 0 26px rgba(0, 245, 212, 0.28);
}

.cards-grid .media-card:nth-child(5n+3) {
    border-color: rgba(56, 189, 248, 0.52);
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45), 0 0 18px rgba(56, 189, 248, 0.13);
}
.cards-grid .media-card:nth-child(5n+3):hover {
    border-color: rgba(56, 189, 248, 0.92);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55), 0 0 26px rgba(56, 189, 248, 0.28);
}

.cards-grid .media-card:nth-child(5n+4) {
    border-color: rgba(139, 92, 246, 0.55);
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45), 0 0 18px rgba(139, 92, 246, 0.14);
}
.cards-grid .media-card:nth-child(5n+4):hover {
    border-color: rgba(167, 139, 250, 0.94);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55), 0 0 26px rgba(139, 92, 246, 0.3);
}

.cards-grid .media-card:nth-child(5n+5) {
    border-color: rgba(236, 72, 153, 0.55);
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45), 0 0 18px rgba(236, 72, 153, 0.14);
}
.cards-grid .media-card:nth-child(5n+5):hover {
    border-color: rgba(244, 114, 182, 0.94);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55), 0 0 26px rgba(236, 72, 153, 0.3);
}

body.theme-light .cards-grid .media-card {
    background: #ffffff;
    box-shadow: 0 6px 20px rgba(15, 23, 42, 0.06);
}

/* Player dock — subtle neon top seam & glowing cover halo */
.player-bar {
    border-top: 1px solid rgba(0, 245, 212, 0.16);
    box-shadow: 0 -10px 30px rgba(0, 0, 0, 0.55);
}
.np-cover {
    border: 1px solid rgba(var(--dynamic-rgb), 0.45);
    box-shadow: 0 0 14px rgba(var(--dynamic-rgb), 0.2);
}

/* Vibe chip subtle cyan neon halo */
.vibe-chip {
    border-color: rgba(0, 245, 212, 0.36);
    box-shadow: 0 0 14px rgba(0, 245, 212, 0.1);
}

/* Global focus polish — no harsh white rings */
button:focus, input:focus { outline: none; }
button:focus-visible { box-shadow: 0 0 0 2px rgba(0, 245, 212, 0.38); }

/* ================= THEME SYSTEM (OLED — ВСЁ КАК БЫЛО / ТЁМНАЯ — ТЁМНЫЙ МИНИМАЛИЗМ) ================= */
/* Тумблер прямого выбора темы (OLED | Тёмная) */
.theme-switch {
    display: inline-flex;
    align-items: center;
    padding: 3px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid var(--border-strong);
    gap: 2px;
    flex-shrink: 0;
}
.theme-sw-opt {
    border: none;
    background: transparent;
    color: var(--text-sub);
    font-size: 11.5px;
    font-weight: 750;
    padding: 5px 11px;
    border-radius: 999px;
    cursor: pointer;
    line-height: 1;
    transition: background 0.18s ease, color 0.18s ease, box-shadow 0.18s ease;
}
.theme-sw-opt:hover { color: var(--text); }
body.theme-oled .theme-sw-opt.active {
    background: linear-gradient(90deg, rgba(0, 245, 212, 0.22), rgba(99, 102, 241, 0.22));
    color: #00f5d4;
    box-shadow: 0 0 12px rgba(0, 245, 212, 0.18);
}
body.theme-dark .theme-switch {
    background: #0a0a0e;
    border-color: rgba(255, 255, 255, 0.08);
}
body.theme-dark .theme-sw-opt.active {
    background: #202028;
    color: #f3f5f8;
    box-shadow: none;
}

/* OLED — оставляем полностью как было (глубокий чёрный + фирменный неон) */
body.theme-oled {
    --bg: #000000;
    --bg-sidebar: #040406;
    --card: #0b0b0f;
    --card-hover: #14141c;
    --border: rgba(255, 255, 255, 0.06);
    --border-strong: rgba(255, 255, 255, 0.11);
    --text: #f3f5f8;
    --text-sub: #8f95a8;
    --text-muted: #575c6d;
}
body.theme-oled .dynamic-bg { opacity: 0.42; }
body.theme-oled .player-bar { background: rgba(4, 4, 7, 0.96); }
body.theme-oled .ym-stage { background: #000000; }
body.theme-oled .ym-stage-bg { opacity: 0.48; }
body.theme-oled .topbar { background: rgba(0, 0, 0, 0.72); }

/* ТЁМНАЯ — максимально тёмная и чистая минималистичная тема без неоновых рамок и свечений */
body.theme-dark {
    --bg: #050507;
    --bg-sidebar: #030305;
    --card: #09090d;
    --card-hover: #111117;
    --border: rgba(255, 255, 255, 0.048);
    --border-strong: rgba(255, 255, 255, 0.085);
    --accent: #d8dce6;
    --accent-hover: #ffffff;
    --accent-soft: rgba(255, 255, 255, 0.08);
    --ym-accent: #e0b93b;
    --text: #e6e8ee;
    --text-sub: #7e8494;
    --text-muted: #4b505f;
}
body.is-desktop.theme-dark::after {
    border: 1px solid rgba(255, 255, 255, 0.07);
    box-shadow: none;
}
body.theme-dark .dynamic-bg { opacity: 0.07; }
body.theme-dark .warp-overlay { background: radial-gradient(circle at 50% 45%, rgba(255, 255, 255, 0.05), transparent 65%); }
body.theme-dark .topbar {
    background: #040406;
    border-bottom: 1px solid rgba(255, 255, 255, 0.045);
}
body.theme-dark .rift-logo.cyber-logo {
    box-shadow: none;
    filter: saturate(0.55) brightness(0.88);
}
body.theme-dark .brand:hover .rift-logo.cyber-logo {
    box-shadow: none;
    filter: saturate(0.75) brightness(0.96);
}
body.theme-dark .brand-name {
    background: none !important;
    -webkit-background-clip: initial !important;
    -webkit-text-fill-color: #eceef3 !important;
    color: #eceef3;
}
body.theme-dark .nav-item.active,
body.theme-dark .nav-item.ym-item.active {
    background: rgba(255, 255, 255, 0.075);
    color: #f3f5f8;
    border: 1px solid rgba(255, 255, 255, 0.1);
    box-shadow: none;
}
body.theme-dark .ym-sec-label { color: #8a90a2; }
body.theme-dark .pl-thumb.likes { background: #181820; color: #e6e8ee; }
body.theme-dark .search-input {
    background: #0b0b10;
    border: 1px solid rgba(255, 255, 255, 0.075);
    box-shadow: none;
}
body.theme-dark .search-input:focus {
    background: #101016;
    border-color: rgba(255, 255, 255, 0.22);
    box-shadow: none;
}
body.theme-dark .wave-pill-btn,
body.theme-dark .wave-pill-btn.ym-ready,
body.theme-dark .wave-pill-btn:not(.ym-ready) {
    border: 1px solid rgba(255, 255, 255, 0.12);
    background: rgba(255, 255, 255, 0.06);
    color: #eceef3;
    box-shadow: none;
}
body.theme-dark .wave-pill-btn:hover,
body.theme-dark .wave-pill-btn.ym-ready:hover {
    background: #e6e8ee;
    color: #050507;
}
body.theme-dark .btn-ghost {
    background: rgba(255, 255, 255, 0.04);
    border-color: rgba(255, 255, 255, 0.075);
    color: #cfd3de;
}
body.theme-dark .btn-ghost:hover {
    background: rgba(255, 255, 255, 0.09);
    color: #ffffff;
}
body.theme-dark .btn-ghost.island-on {
    border-color: rgba(255, 255, 255, 0.16);
    color: #eceef3;
    background: rgba(255, 255, 255, 0.075);
    box-shadow: none;
}
body.theme-dark .portal-banner {
    background: #08080c;
    border: 1px solid rgba(255, 255, 255, 0.06);
    box-shadow: none;
}
body.theme-dark .portal-banner::before { display: none; }
body.theme-dark .portal-kicker { color: #7e8494; }
body.theme-dark .active-wave-banner,
body.theme-dark .vibe-chip {
    background: rgba(255, 255, 255, 0.045);
    border-color: rgba(255, 255, 255, 0.09);
    color: #b4b9c8;
    box-shadow: none;
}
body.theme-dark .portal-cta,
body.theme-dark .portal-cta.ym-cta,
body.theme-dark .btn-primary,
body.theme-dark .btn-primary.ym,
body.theme-dark .btn-primary.sc {
    background: #e6e8ee;
    color: #050507;
    box-shadow: none;
}
body.theme-dark .portal-cta:hover,
body.theme-dark .btn-primary:hover {
    background: #ffffff;
    filter: none;
}
body.theme-dark .cards-grid .media-card,
body.theme-dark .cards-grid .media-card:nth-child(5n+1),
body.theme-dark .cards-grid .media-card:nth-child(5n+2),
body.theme-dark .cards-grid .media-card:nth-child(5n+3),
body.theme-dark .cards-grid .media-card:nth-child(5n+4),
body.theme-dark .cards-grid .media-card:nth-child(5n+5) {
    background: #09090d;
    border: 1px solid rgba(255, 255, 255, 0.05);
    box-shadow: none;
}
body.theme-dark .cards-grid .media-card:hover,
body.theme-dark .cards-grid .media-card:nth-child(5n+1):hover,
body.theme-dark .cards-grid .media-card:nth-child(5n+2):hover,
body.theme-dark .cards-grid .media-card:nth-child(5n+3):hover,
body.theme-dark .cards-grid .media-card:nth-child(5n+4):hover,
body.theme-dark .cards-grid .media-card:nth-child(5n+5):hover {
    background: #111117;
    border-color: rgba(255, 255, 255, 0.13);
    box-shadow: none;
    transform: translateY(-2px);
}
body.theme-dark .card-play-fab {
    background: #e6e8ee !important;
    color: #050507 !important;
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.6);
}
body.theme-dark .filter-pill {
    background: #09090d;
    border-color: rgba(255, 255, 255, 0.06);
    color: #8a90a2;
}
body.theme-dark .filter-pill:hover {
    background: #121219;
    color: #e6e8ee;
}
body.theme-dark .filter-pill.active,
body.theme-dark .filter-pill.ym.active,
body.theme-dark .filter-pill.sc.active {
    background: #e6e8ee;
    color: #050507;
    border-color: #e6e8ee;
}
body.theme-dark .track-row:hover { background: #101016; }
body.theme-dark .track-row.active,
body.theme-dark .track-row.active.src-ym,
body.theme-dark .track-row.active.src-sc {
    background: rgba(255, 255, 255, 0.065);
    border-color: rgba(255, 255, 255, 0.1);
}
body.theme-dark .track-row.active .tr-title,
body.theme-dark .track-row.active.src-ym .tr-title,
body.theme-dark .track-row.active.src-sc .tr-title,
body.theme-dark .track-row.active .tr-idx,
body.theme-dark .track-row.active.src-ym .tr-idx,
body.theme-dark .track-row.active.src-sc .tr-idx {
    color: #ffffff;
}
body.theme-dark .track-row.active .eq-mini span,
body.theme-dark .track-row.active.src-ym .eq-mini span,
body.theme-dark .track-row.active.src-sc .eq-mini span {
    background: #d8dce6;
}
body.theme-dark .src-badge.ytm,
body.theme-dark .src-badge.ym,
body.theme-dark .src-badge.sc {
    background: rgba(255, 255, 255, 0.065);
    color: #9ca2b3;
}
body.theme-dark .player-bar {
    background: #040406;
    border-top: 1px solid rgba(255, 255, 255, 0.055);
    box-shadow: none;
}
body.theme-dark .np-cover {
    border: 1px solid rgba(255, 255, 255, 0.08);
    box-shadow: none;
}
body.theme-dark .np-status,
body.theme-dark.playing-ym .np-status,
body.theme-dark.playing-sc .np-status { color: #7e8494; }
body.theme-dark .play-btn,
body.theme-dark.playing-ym .play-btn,
body.theme-dark.playing-sc .play-btn {
    background: #e6e8ee;
    color: #050507;
    box-shadow: none;
}
body.theme-dark .play-btn:hover { background: #ffffff; }
body.theme-dark .prog-fill,
body.theme-dark.playing-ym .prog-fill,
body.theme-dark.playing-sc .prog-fill {
    background: #d4d8e2;
    box-shadow: none;
}
body.theme-dark .prog-thumb { box-shadow: none; }
body.theme-dark .vol-slider { accent-color: #d4d8e2; }
body.theme-dark .ctrl-btn.eq-active {
    color: #ffffff;
    background: rgba(255, 255, 255, 0.1);
    box-shadow: none;
}
body.theme-dark .side-drawer,
body.theme-dark .modal-box,
body.theme-dark .eq-modal-box,
body.theme-dark .wave-tuner-box {
    background: #08080c;
    border-color: rgba(255, 255, 255, 0.08);
    box-shadow: 0 22px 60px rgba(0, 0, 0, 0.85);
}
body.theme-dark .wt-pill.active,
body.theme-dark .eq-preset-btn.active {
    background: #e6e8ee;
    color: #050507;
    border-color: #e6e8ee;
    box-shadow: none;
}
body.theme-dark .eq-db { color: #d8dce6; }
body.theme-dark .eq-slider { accent-color: #d8dce6; }
body.theme-dark .eq-slider::-webkit-slider-thumb { background: #e6e8ee; box-shadow: none; }
body.theme-dark .eq-slider::-moz-range-thumb { background: #e6e8ee; box-shadow: none; }
body.theme-dark .ym-stage { background: #040406; }
body.theme-dark .ym-stage-bg { opacity: 0.12; }
body.theme-dark .ym-stage-head { background: #040406; border-bottom-color: rgba(255, 255, 255, 0.05); }
body.theme-dark .ym-avatar-wrap {
    border-color: rgba(255, 255, 255, 0.07);
    box-shadow: 0 18px 46px rgba(0, 0, 0, 0.72);
}
body.theme-dark .ym-lrc-line.active {
    background: rgba(255, 255, 255, 0.05);
    text-shadow: none;
}
body.theme-dark .lrc-line.active {
    background: rgba(255, 255, 255, 0.07);
    text-shadow: none;
}
body.theme-dark .detail-cover.likes-grad,
body.theme-dark .detail-cover.ym-grad {
    background: #14141c;
    color: #e6e8ee;
}
body.theme-dark .detail-type,
body.theme-dark .detail-type.ym,
body.theme-dark .detail-type.sc { color: #8a90a2; }

/* Yandex Music Style Immersive Live Stage (Avatar + Cue-Revealing Lyrics) */
.ym-stage {
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    width: 100vw;
    height: 100vh;
    z-index: 135;
    background: #050508;
    display: flex;
    flex-direction: column;
    opacity: 0;
    pointer-events: none;
    transform: translateY(24px) scale(0.99);
    transition: opacity 0.3s ease, transform 0.34s cubic-bezier(0.22, 1, 0.36, 1);
    overflow: hidden;
    overflow: clip;
}
.ym-stage.open {
    opacity: 1;
    pointer-events: auto;
    transform: translateY(0) scale(1);
}
.ym-stage-bg {
    position: absolute;
    inset: -80px;
    background:
        radial-gradient(circle at 24% 40%, rgba(var(--dynamic-rgb), 0.42) 0%, transparent 56%),
        radial-gradient(circle at 78% 66%, rgba(99, 102, 241, 0.22) 0%, transparent 58%);
    
    transition: background 0.9s ease;
    pointer-events: none;
}
.ym-stage-head {
    position: relative;
    z-index: 3;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 12px 20px;
    min-height: 54px;
    flex-shrink: 0;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    background: rgba(5, 6, 10, 0.94);
}
.ym-stage-head-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
.ym-stage-head-right { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.lrc-offset-grp {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 3px 6px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid var(--border);
    font-size: 11.5px;
    color: var(--text-sub);
}
.lrc-off-btn {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    border: none;
    background: transparent;
    color: var(--text);
    font-weight: 800;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
}
.lrc-off-btn:hover { background: rgba(255, 255, 255, 0.12); color: #00f5d4; }
.ym-stage-body {
    position: relative;
    z-index: 2;
    flex: 1 1 0;
    min-height: 0;
    max-height: 100%;
    overflow: hidden;
    overflow: clip;
    display: grid;
    grid-template-columns: minmax(250px, 340px) minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr);
    gap: 36px;
    padding: 18px 34px 24px;
    align-items: center;
}
.ym-stage-left {
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 16px;
    min-width: 0;
}
.ym-avatar-wrap {
    position: relative;
    width: min(276px, 34vh);
    height: min(276px, 34vh);
    border-radius: 22px;
    padding: 0;
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 0.08);
    box-shadow: 0 28px 72px rgba(0, 0, 0, 0.78), 0 0 42px rgba(var(--dynamic-rgb), 0.24);
    overflow: hidden;
    transition: transform 0.14s ease-out, box-shadow 0.4s ease;
}
.ym-avatar-img {
    width: 100%;
    height: 100%;
    border-radius: 22px;
    object-fit: cover;
    display: block;
    background: #10111a;
}
.ym-stage-track-meta { width: 100%; max-width: 380px; }
.ym-stage-title {
    font-size: 23px;
    font-weight: 900;
    letter-spacing: -0.4px;
    color: #f8fafc;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.ym-stage-artist {
    font-size: 14.5px;
    color: rgba(245, 247, 250, 0.68);
    margin-top: 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.stage-viz-canvas {
    width: 100%;
    max-width: 360px;
    height: 40px;
    border-radius: 10px;
    display: block;
}
.ym-stage-controls {
    width: 100%;
    max-width: 390px;
    display: flex;
    flex-direction: column;
    gap: 10px;
}
.ym-stage-btns {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 16px;
}
.ym-stage-play {
    width: 52px;
    height: 52px;
    border-radius: 50%;
    border: none;
    background: #f8fafc;
    color: #07080f;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45);
    transition: transform 0.15s ease;
}
.ym-stage-play:hover { transform: scale(1.07); }

/* Right side: Yandex Music Cue-Revealing Lyrics Viewport (zero right clipping!) */
.ym-stage-lyrics-col {
    position: relative;
    height: 100%;
    max-height: 100%;
    min-height: 0;
    min-width: 0;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    overflow-x: hidden;
    overscroll-behavior: contain;
    padding: 12vh 24px 24vh 8px;
    mask-image: linear-gradient(180deg, transparent 0%, #000 13%, #000 84%, transparent 100%);
    -webkit-mask-image: linear-gradient(180deg, transparent 0%, #000 13%, #000 84%, transparent 100%);
    scroll-behavior: smooth;
}
.ym-stage-lyrics-col::-webkit-scrollbar { width: 5px; }
.ym-stage-lyrics-col::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.12); border-radius: 99px; }

.ym-lrc-line {
    font-size: 25px;
    line-height: 1.38;
    font-weight: 800;
    letter-spacing: -0.35px;
    padding: 9px 14px;
    margin: 3px 0;
    border-radius: 12px;
    max-width: 100%;
    white-space: normal;
    overflow-wrap: break-word;
    word-break: break-word;
    cursor: pointer;
    transform-origin: left center;
    color: rgba(245, 247, 250, 0.34);
    transition:
        opacity 0.34s ease,
        filter 0.34s ease,
        color 0.24s ease,
        transform 0.34s cubic-bezier(0.22, 1.35, 0.36, 1),
        background 0.24s ease,
        text-shadow 0.24s ease;
    user-select: none;
}
.ym-lrc-line:hover { color: rgba(255, 255, 255, 0.9); opacity: 1 !important; filter: none !important; }
.ym-lrc-line.past {
    color: rgba(245, 247, 250, 0.46);
    transform: translateY(0) scale(0.985);
    opacity: 0.5;
}
/* Yandex cue-reveal mode: будущие строчки скрыты, пока их не начнут петь! */
.ym-stage-lyrics-col.reveal-cue .ym-lrc-line.future {
    opacity: 0;
    filter: none;
    transform: translateY(20px) scale(0.95);
    pointer-events: none;
}
.ym-stage-lyrics-col.reveal-cue .ym-lrc-line.next-up {
    opacity: 0.14;
    filter: none;
    transform: translateY(10px) scale(0.97);
}
.ym-lrc-line.active {
    color: #ffffff;
    opacity: 1 !important;
    filter: none !important;
    font-size: 29px;
    transform: translateY(0) scale(1.015);
    background: rgba(255, 255, 255, 0.06);
    text-shadow: 0 0 24px rgba(var(--dynamic-rgb), 0.72);
    animation: ymWordPop 0.38s cubic-bezier(0.22, 1.4, 0.36, 1);
}
@keyframes ymWordPop {
    0%   { opacity: 0.15; transform: translateY(18px) scale(0.94); filter: none; }
    55%  { opacity: 1; transform: translateY(-3px) scale(1.03); filter: blur(0); }
    100% { opacity: 1; transform: translateY(0) scale(1.015); filter: blur(0); }
}

/* 10-Band Real-Time Equalizer Modal (FIXED: strictly contained sliders, zero overflow!) */
.eq-modal-box {
    width: min(94vw, 720px);
    max-width: 720px;
    background: linear-gradient(160deg, #0d0e16, #07080d);
    border: 1px solid rgba(0, 245, 212, 0.22);
    border-radius: 20px;
    padding: 20px 22px;
    box-shadow: 0 28px 70px rgba(0, 0, 0, 0.8);
    overflow: hidden;
}
.eq-top-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 12px;
    flex-wrap: wrap;
}
.eq-viz-canvas {
    width: 100%;
    height: 68px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid var(--border);
    margin-bottom: 12px;
    display: block;
}
.eq-presets {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    margin-bottom: 14px;
}
.eq-preset-btn {
    padding: 6px 12px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: rgba(255, 255, 255, 0.04);
    color: var(--text-sub);
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
}
.eq-preset-btn:hover { background: var(--card-hover); color: var(--text); }
.eq-preset-btn.active {
    background: linear-gradient(90deg, #00f5d4, #6366f1);
    color: #060912;
    border-color: transparent;
}
.eq-bands-grid {
    display: grid;
    grid-template-columns: repeat(10, minmax(0, 1fr));
    gap: 4px;
    width: 100%;
    padding: 12px 8px 10px;
    background: rgba(255, 255, 255, 0.025);
    border: 1px solid var(--border);
    border-radius: 14px;
    overflow: hidden;
}
.eq-band {
    min-width: 0;
    width: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
}
.eq-db {
    font-size: 10.5px;
    font-weight: 700;
    color: #00f5d4;
    min-height: 14px;
    text-align: center;
}
.eq-slider-wrap {
    position: relative;
    width: 100%;
    height: 140px;
    display: flex;
    align-items: center;
    justify-content: center;
}
.eq-slider {
    position: absolute;
    left: 50%;
    top: 50%;
    width: 132px;
    height: 6px;
    margin: 0;
    -webkit-appearance: none;
    appearance: none;
    border-radius: 99px;
    background: rgba(255, 255, 255, 0.16);
    transform: translate(-50%, -50%) rotate(-90deg);
    cursor: pointer;
    accent-color: #00f5d4;
}
.eq-slider::-webkit-slider-thumb {
    -webkit-appearance: none;
    appearance: none;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: #00f5d4;
    box-shadow: 0 0 10px rgba(0, 245, 212, 0.65);
    cursor: pointer;
}
.eq-slider::-moz-range-thumb {
    width: 14px;
    height: 14px;
    border: none;
    border-radius: 50%;
    background: #00f5d4;
    box-shadow: 0 0 10px rgba(0, 245, 212, 0.65);
    cursor: pointer;
}
.eq-freq { font-size: 10.5px; font-weight: 700; color: var(--text-sub); }
.eq-preamp-row {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-top: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
    font-size: 12.5px;
    color: var(--text-sub);
}
.eq-preamp-row input { flex: 1; accent-color: #d946ef; cursor: pointer; }

@media (max-width: 900px) {
    .ym-stage-body {
        grid-template-columns: 1fr;
        gap: 18px;
        padding: 14px 18px 22px;
        overflow-y: auto;
    }
    .ym-avatar-wrap { width: 170px; height: 170px; }
    .ym-stage-lyrics-col { padding: 20px 10px 80px; max-height: 46vh; }
    .ym-lrc-line { font-size: 19px; }
    .ym-lrc-line.active { font-size: 22px; }
    .eq-bands-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); row-gap: 16px; }
}


.queue-item { display: flex; align-items: center; gap: 10px; padding: 7px 8px; border-radius: 10px; cursor: pointer; }
.queue-item:hover { background: var(--card-hover); }
.queue-item.current { background: var(--accent-soft); }
.queue-item img { width: 38px; height: 38px; border-radius: 7px; object-fit: cover; flex-shrink: 0; }
.queue-meta { min-width: 0; flex: 1; }
.queue-title { font-size: 13px; font-weight: 650; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.queue-item.current .queue-title { color: var(--accent); }
.queue-artist { font-size: 11.5px; color: var(--text-sub); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.modal-bg {
    position: fixed;
    inset: 0;
    background: rgba(4, 4, 8, 0.74);
    
    z-index: 150;
    display: none;
    align-items: center;
    justify-content: center;
    padding: 16px;
}
.modal-bg.open { display: flex; }
.modal-box { width: 100%; max-width: 400px; background: #14141c; border: 1px solid var(--border-strong); border-radius: 18px; padding: 20px; }
.modal-title { font-size: 17px; font-weight: 800; margin-bottom: 14px; }
.modal-input { width: 100%; background: rgba(255, 255, 255, 0.06); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; font-size: 14px; outline: none; margin-bottom: 12px; }
.modal-input:focus { border-color: var(--accent); }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
.pl-pick-list { display: flex; flex-direction: column; gap: 6px; max-height: 260px; overflow-y: auto; margin-bottom: 12px; }
.pl-pick-btn { padding: 10px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--card); text-align: left; font-size: 13.5px; font-weight: 650; cursor: pointer; display: flex; justify-content: space-between; }
.pl-pick-btn:hover { background: var(--card-hover); border-color: var(--accent); }

.toast-stack { position: fixed; top: 18px; right: 18px; z-index: 250; display: flex; flex-direction: column; gap: 8px; pointer-events: none; }
.toast {
    background: rgba(22, 22, 30, 0.96);
    border: 1px solid var(--border-strong);
    border-left: 3px solid var(--accent);
    padding: 10px 14px;
    border-radius: 12px;
    font-size: 13px;
    font-weight: 600;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
}
.toast.warn { border-left-color: var(--sc-accent); }

.mobile-nav, .mobile-mini-ctrls { display: none; }

.fs-player {
    position: fixed;
    inset: 0;
    z-index: 120;
    background: #0a0a0d;
    display: flex;
    flex-direction: column;
    padding: 18px 22px 28px;
    transform: translateY(100%);
    transition: transform 0.3s cubic-bezier(0.22, 1, 0.36, 1);
    overflow: hidden;
}
.fs-player.open { transform: translateY(0); }
.fs-glow { position: absolute; inset: -30px; background: radial-gradient(circle at 50% 24%, rgba(var(--dynamic-rgb), 0.45) 0%, transparent 68%);  pointer-events: none; }
.fs-head { position: relative; z-index: 2; display: flex; align-items: center; justify-content: space-between; margin-bottom: 18px; }
.fs-pill { font-size: 11px; font-weight: 800; letter-spacing: 0.9px; text-transform: uppercase; color: var(--text-sub); }
.fs-cover-stage { position: relative; z-index: 2; flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px; min-height: 0; }
.fs-cover { width: min(78vw, 320px); height: min(78vw, 320px); border-radius: 22px; object-fit: cover; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.65); border: 1px solid var(--border-strong); }
.fs-eq { display: flex; align-items: flex-end; gap: 5px; height: 22px; }
.fs-eq span { width: 4px; height: 18px; border-radius: 3px; background: var(--accent); animation: eqBounce 0.65s ease-in-out infinite alternate; animation-play-state: paused; }
body.is-playing:not(.tab-hidden) .fs-eq span { animation-play-state: running; }
body.playing-ym .fs-eq span { background: var(--ym-accent); }
body.playing-sc .fs-eq span { background: var(--sc-accent); }
.fs-eq span:nth-child(2) { height: 22px; animation-delay: 0.14s; }
.fs-eq span:nth-child(3) { height: 14px; animation-delay: 0.28s; }
.fs-eq span:nth-child(4) { height: 20px; animation-delay: 0.42s; }
.fs-eq span:nth-child(5) { height: 12px; animation-delay: 0.56s; }
.fs-info { position: relative; z-index: 2; display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 14px 0 16px; }
.fs-title { font-size: 21px; font-weight: 850; line-height: 1.2; }
.fs-artist { font-size: 14px; color: var(--text-sub); margin-top: 3px; }
.fs-wave-wrap { position: relative; z-index: 2; margin-bottom: 18px; }
.fs-wave-wrap .waveform-scrubber { height: 24px; }
.fs-times { display: flex; justify-content: space-between; font-size: 11.5px; color: var(--text-sub); margin-top: 6px; }
.fs-controls { position: relative; z-index: 2; display: flex; align-items: center; justify-content: space-between; margin-bottom: 16px; }
.fs-play-big { width: 62px; height: 62px; border-radius: 50%; border: none; background: var(--text); color: #08080c; display: flex; align-items: center; justify-content: center; cursor: pointer; }
body.playing-ym .fs-play-big { background: var(--ym-accent); color: #09090d; }
body.playing-sc .fs-play-big { background: var(--sc-accent); color: #fff; }
.fs-bottom-actions { position: relative; z-index: 2; display: flex; justify-content: space-around; }

@media (max-width: 840px) {
    :root { --player-h: 122px; }
    .app-shell { grid-template-columns: 1fr; height: calc(100vh - 122px); }
    .sidebar { display: none; }
    .topbar { padding: 11px 14px; }
    .topbar-right .wave-pill-btn span { display: none; }
    .main-scroll { padding: 14px 14px 28px; }
    .portal-banner { flex-direction: column; align-items: flex-start; padding: 18px; }
    .portal-title { font-size: 22px; }
    .detail-hero { flex-direction: column; align-items: flex-start; gap: 14px; }
    .detail-cover { width: 132px; height: 132px; }
    .detail-title { font-size: 24px; }
    .cards-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
    .track-row { grid-template-columns: 22px 42px 1fr auto auto; gap: 8px; padding: 7px 8px; }
    .tr-dur { display: none; }
    .player-bar {
        bottom: 58px;
        height: 64px;
        left: 8px;
        right: 8px;
        border-radius: 14px;
        border: 1px solid var(--border-strong);
        grid-template-columns: 1fr auto;
        padding: 0 12px;
        gap: 10px;
    }
    .player-center, .player-right { display: none; }
    .np-cover { width: 44px; height: 44px; }
    .mobile-mini-ctrls { display: flex !important; align-items: center; gap: 6px; }
    .mobile-nav {
        position: fixed;
        left: 0;
        right: 0;
        bottom: 0;
        height: 56px;
        background: rgba(11, 11, 15, 0.96);
        border-top: 1px solid var(--border);
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        z-index: 65;
    }
    .m-nav-btn {
        border: none;
        background: transparent;
        color: var(--text-sub);
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 3px;
        font-size: 10.5px;
        font-weight: 650;
        cursor: pointer;
    }
    .m-nav-btn.active { color: var(--accent); }
    .side-drawer { bottom: 0; width: 100vw; z-index: 140; }
}

/* Track row with Wave-by-Track & Wave-by-Artist buttons */
.track-row {
    grid-template-columns: 30px 44px 1fr auto auto auto auto auto auto;
    gap: 8px;
}
.tr-act-btn.wave-btn:hover {
    color: var(--ym-accent);
    background: rgba(255, 204, 0, 0.14);
}
.wave-tuner-box {
    width: min(94vw, 600px);
    max-width: 600px;
    max-height: 88vh;
    overflow-y: auto;
    background: linear-gradient(160deg, #10111a, #08090f);
    border: 1px solid rgba(255, 204, 0, 0.34);
    border-radius: 22px;
    padding: 22px 24px;
    box-shadow: 0 28px 72px rgba(0, 0, 0, 0.85), 0 0 36px rgba(255, 204, 0, 0.08);
}
body.theme-light .wave-tuner-box { background: #ffffff; color: #0f172a; }
.wt-sec { margin-bottom: 16px; }
.wt-label {
    font-size: 11px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.8px;
    color: var(--text-sub);
    margin-bottom: 8px;
}
.wt-pills { display: flex; flex-wrap: wrap; gap: 7px; }
.wt-pill {
    padding: 7px 13px;
    border-radius: 999px;
    border: 1px solid var(--border-strong);
    background: rgba(255, 255, 255, 0.04);
    color: var(--text-sub);
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.15s ease;
}
.wt-pill:hover { background: var(--card-hover); color: var(--text); border-color: rgba(255, 204, 0, 0.45); }
.wt-pill.active {
    background: var(--ym-accent);
    color: #09090d;
    border-color: var(--ym-accent);
    box-shadow: 0 0 16px rgba(255, 204, 0, 0.28);
}
.wt-seed-row {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
}
.wt-seed-row .modal-input { flex: 1; min-width: 180px; margin-bottom: 0; }
.active-wave-banner {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(255, 204, 0, 0.12);
    border: 1px solid rgba(255, 204, 0, 0.35);
    color: var(--ym-accent);
    font-size: 11.5px;
    font-weight: 750;
}
@media (max-width: 840px) {
    .track-row { grid-template-columns: 22px 42px 1fr auto auto; }
    .tr-act-btn.wave-btn { display: none; }
}

</style>
</head>
<body>
<div id="warp-overlay" class="warp-overlay"></div>
<div id="toast-stack" class="toast-stack"></div>

<div class="app-shell">
    <aside class="sidebar">
        <div class="brand" onclick="navigate('home')">
            <div class="rift-logo cyber-logo">
                <svg width="38" height="38" viewBox="0 0 64 64" fill="none">
                    <defs>
                        <linearGradient id="riftCyberGrad" x1="0" y1="0" x2="64" y2="64" gradientUnits="userSpaceOnUse">
                            <stop offset="0%" stop-color="#00f5d4"/>
                            <stop offset="50%" stop-color="#6366f1"/>
                            <stop offset="100%" stop-color="#d946ef"/>
                        </linearGradient>
                    </defs>
                    <rect x="2" y="2" width="60" height="60" rx="16" fill="#080912" stroke="url(#riftCyberGrad)" stroke-width="2.5"/>
                    <path d="M14 23 A20 20 0 0 1 50 23" stroke="#00f5d4" stroke-width="2" stroke-linecap="round" opacity="0.85"/>
                    <path d="M50 41 A20 20 0 0 1 14 41" stroke="#d946ef" stroke-width="2" stroke-linecap="round" opacity="0.85"/>
                    <polygon points="32,11 49,21 49,43 32,53 15,43 15,21" fill="#0d1124" stroke="#67e8f9" stroke-width="1.8"/>
                    <polygon points="21,44 29,19 34,19 26,44" fill="#00f5d4"/>
                    <polygon points="43,20 35,45 30,45 38,20" fill="#d946ef"/>
                    <polygon points="28,25 41,32 28,39 31,32" fill="#ffffff"/>
                </svg>
            </div>
            <div>
                <div class="brand-name" style="background:linear-gradient(90deg,#f8fafc,#00f5d4,#d946ef);-webkit-background-clip:text;-webkit-text-fill-color:transparent;">RIFT</div>
                <div class="brand-tag">v7.7 · CLEAN APP</div>
            </div>
        </div>

        <nav class="nav-group">
            <button class="nav-item active" id="nav-home" onclick="navigate('home')">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5.5v-6.5h-5V21H4a1 1 0 0 1-1-1v-9.5z"/></svg>
                Главная
            </button>
            <button class="nav-item" id="nav-search" onclick="navigate('search')">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16.65" y2="16.65"/></svg>
                Поиск
            </button>
            <button class="nav-item" id="nav-library" onclick="navigate('library')">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
                Медиатека
            </button>
            <button class="nav-item ym-item" onclick="openWaveTunerModal()">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.93 4.93l2.12 2.12M16.95 16.95l2.12 2.12M2 12h3M19 12h3M4.93 19.07l2.12-2.12M16.95 7.05l2.12-2.12"/></svg>
                Настроить волну
            </button>
        </nav>

        <div class="ym-sidebar-section" id="ym-sidebar-section">
            <div class="ym-sec-label">
                <span>Яндекс Музыка</span>
                <span id="ym-account-tag" style="color:var(--text-muted);font-weight:600;">320k</span>
            </div>
            <button class="nav-item ym-item" onclick="launchYmWave()">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
                Моя волна
            </button>
            <button class="nav-item ym-item" id="nav-ym-likes" onclick="openYmLikesView(true)">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                Любимые ЯМ
            </button>
            <button class="nav-item ym-item" id="nav-ym-chart" onclick="openYmChartView()">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M18 20V10M12 20V4M6 20v-6"/></svg>
                Чарт ЯМ
            </button>
            <button class="nav-item ym-item" id="nav-ym-playlists" onclick="openYmPlaylistsView()">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M3 7h18M3 12h14M3 17h10"/></svg>
                Плейлисты ЯМ
            </button>
        </div>

        <div class="sidebar-lib">
            <div class="sidebar-lib-head">
                <span class="sidebar-lib-title">Локальная база</span>
                <button class="sidebar-icon-btn" title="Создать плейлист" onclick="openCreatePlaylistModal()">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                </button>
            </div>
            <div class="sidebar-playlists" id="sidebar-playlists"></div>
            <div class="sidebar-footer">
                <button class="mini-action-btn" onclick="exportLibrary()">Экспорт JSON</button>
                <button class="mini-action-btn" onclick="document.getElementById('import-file').click()">Импорт JSON</button>
                <input type="file" id="import-file" accept=".json,application/json" style="display:none" onchange="importLibraryFile(event)">
            </div>
        </div>
    </aside>

    <main class="main-area">
        <div class="dynamic-bg" id="dynamic-bg"></div>
        <header class="topbar pywebview-drag-region" ondblclick="if(event.target===this) desktopWinAction('maximize')">
            <div class="search-box">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16.65" y2="16.65"/></svg>
                <input id="search-input" class="search-input" type="text" placeholder="Поиск: ЯМ, SoundCloud, YTM или ссылка soundcloud.com..." autocomplete="off">
                <button id="search-clear" class="search-clear" onclick="clearSearch()">✕</button>
            </div>
            <div class="topbar-right">
                <button class="btn-ghost island-on" id="btn-island-toggle" style="padding:7px 10px;font-size:12px;" onclick="toggleDesktopIsland()" title="Включить / скрыть Островок наверху экрана">
                    <span>🏝 Островок</span>
                </button>
                <div class="theme-switch" id="theme-switch" role="radiogroup" aria-label="Выбор темы">
                    <button type="button" class="theme-sw-opt active" id="theme-opt-oled" onclick="applyTheme('oled', true)" title="OLED — глубокий чёрный с неоновыми акцентами">OLED</button>
                    <button type="button" class="theme-sw-opt" id="theme-opt-dark" onclick="applyTheme('dark', true)" title="Тёмная — очень тёмный минимализм">Тёмная</button>
                </div>
                <button class="btn-ghost" style="padding:7px 10px;font-size:12px;" onclick="openEqModal()" title="10-полосный эквалайзер (E)">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>
                    <span>EQ</span>
                </button>
                <button class="btn-ghost" style="padding:8px 12px;" onclick="openSettingsModal()" title="Токены и настройки источников">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
                </button>
                <button class="btn-ghost" style="padding:7px 11px;font-size:12px;" onclick="openWaveTunerModal()" title="Настроить Мою волну (Незнакомое, Любимое, Бодрое, по песне/артисту)">
                    <span>🎛 Настроить</span>
                </button>
                <button class="wave-pill-btn" id="topbar-wave-btn" onclick="launchSmartWave()" title="Запустить Мою волну с выбранными настройками">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
                    <span id="topbar-wave-label">Моя волна</span>
                </button>
                <div class="win-controls" id="win-controls">
                    <button class="win-btn" onclick="desktopWinAction('minimize')" title="Свернуть">
                        <svg width="12" height="12" viewBox="0 0 12 12"><line x1="2" y1="6" x2="10" y2="6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>
                    </button>
                    <button class="win-btn" onclick="desktopWinAction('maximize')" title="Развернуть / Восстановить">
                        <svg width="11" height="11" viewBox="0 0 12 12" fill="none"><rect x="2" y="2" width="8" height="8" rx="1.5" stroke="currentColor" stroke-width="1.4"/></svg>
                    </button>
                    <button class="win-btn close" onclick="desktopWinAction('close')" title="Закрыть Rift">
                        <svg width="12" height="12" viewBox="0 0 12 12"><line x1="2.5" y1="2.5" x2="9.5" y2="9.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><line x1="9.5" y1="2.5" x2="2.5" y2="9.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>
                    </button>
                </div>
            </div>
        </header>
        <div class="main-scroll" id="main-content"></div>
    </main>
</div>

<aside class="side-drawer" id="side-drawer">
    <div class="drawer-head">
        <div class="drawer-tabs">
            <button class="drawer-tab active" id="dtab-lyrics" onclick="openDrawer('lyrics')">Текст песни</button>
            <button class="drawer-tab" id="dtab-queue" onclick="openDrawer('queue')">Очередь</button>
        </div>
        <button class="ctrl-btn" onclick="closeDrawer()" aria-label="Закрыть">✕</button>
    </div>
    <div class="drawer-body" id="drawer-body"></div>
</aside>

<footer class="player-bar">
    <div class="player-left" onclick="openYmStage()" style="cursor:pointer;" title="Открыть экран прослушивания с текстом и обложкой (L)">
        <img id="np-cover" class="np-cover" src="" alt="">
        <div class="np-meta">
            <div id="np-title" class="np-title">Портал Rift готов</div>
            <div id="np-artist" class="np-artist">Выберите трек или включите Волну</div>
            <div id="np-status" class="np-status"></div>
        </div>
        <button class="tr-act-btn wave-btn" title="Моя волна по этой песне" onclick="event.stopPropagation(); launchWaveByCurrentTrack()">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
        </button>
        <button class="tr-act-btn" id="btn-np-dislike" title="Дизлайк — пропустить и больше не предлагать (D)" onclick="event.stopPropagation(); toggleCurrentDislike()">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>
        </button>
        <button class="tr-act-btn" id="btn-np-like" title="Лайк" onclick="event.stopPropagation(); toggleCurrentLike()">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
        </button>
    </div>

    <div class="mobile-mini-ctrls">
        <button class="ctrl-btn" onclick="event.stopPropagation(); togglePlay()">
            <svg id="m-icon-play" width="22" height="22" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
            <svg id="m-icon-pause" width="22" height="22" viewBox="0 0 24 24" fill="currentColor" style="display:none"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>
        </button>
        <button class="ctrl-btn" onclick="event.stopPropagation(); nextTrack()">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
        </button>
    </div>

    <div class="player-center">
        <div class="ctrl-row">
            <button class="ctrl-btn" id="btn-shuffle" title="Перемешать" onclick="toggleShuffle()">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/><polyline points="21 16 21 21 16 21"/><line x1="15" y1="15" x2="21" y2="21"/><line x1="4" y1="4" x2="9" y2="9"/></svg>
            </button>
            <button class="ctrl-btn" title="Предыдущий (Shift+←)" onclick="prevTrack()">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>
            </button>
            <button class="play-btn" title="Старт / Пауза (Space)" onclick="togglePlay()">
                <svg id="d-icon-play" width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
                <svg id="d-icon-pause" width="18" height="18" viewBox="0 0 24 24" fill="currentColor" style="display:none"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>
            </button>
            <button class="ctrl-btn" title="Следующий (Shift+→)" onclick="nextTrack()">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
            </button>
            <button class="ctrl-btn" id="btn-repeat" title="Повтор" onclick="toggleRepeat()">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>
            </button>
        </div>
        <div class="wave-row">
            <span id="time-cur" class="time-txt tabular">0:00</span>
            <div id="waveform-desktop" class="waveform-scrubber" role="slider" aria-label="Волновой прогресс-бар"></div>
            <span id="time-tot" class="time-txt right tabular">0:00</span>
        </div>
    </div>

    <div class="player-right">
        <button class="ctrl-btn" id="btn-eq" title="Эквалайзер (E)" onclick="openEqModal()">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>
        </button>
        <button class="ctrl-btn" id="btn-stage" title="Экран прослушивания + текст как в ЯМ (L)" onclick="toggleYmStage()">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/></svg>
        </button>
        <button class="ctrl-btn" id="btn-lyrics" title="Боковая шторка текста" onclick="toggleDrawer('lyrics')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h10M4 18h14"/></svg>
        </button>
        <button class="ctrl-btn" id="btn-queue" title="Очередь" onclick="toggleDrawer('queue')">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
        </button>
        <div class="vol-wrap">
            <button class="ctrl-btn" id="btn-mute" title="Звук (M)" onclick="toggleMute()">
                <svg id="vol-icon-on" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
                <svg id="vol-icon-off" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="display:none"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>
            </button>
            <input id="vol-slider" class="vol-slider" type="range" min="0" max="1" step="0.01" value="0.9">
        </div>
    </div>
</footer>

<nav class="mobile-nav">
    <button class="m-nav-btn active" id="mnav-home" onclick="navigate('home')">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5.5v-6.5h-5V21H4a1 1 0 0 1-1-1v-9.5z"/></svg>
        Главная
    </button>
    <button class="m-nav-btn" id="mnav-search" onclick="navigate('search')">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16.65" y2="16.65"/></svg>
        Поиск
    </button>
    <button class="m-nav-btn" id="mnav-library" onclick="navigate('library')">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
        Медиатека
    </button>
</nav>

<div class="fs-player" id="fs-player">
    <div class="fs-glow"></div>
    <div class="fs-head">
        <button class="ctrl-btn" onclick="closeFullscreenPlayer()">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="6 9 12 15 18 9"/></svg>
        </button>
        <span class="fs-pill">RIFT · NOW PLAYING</span>
        <button class="ctrl-btn" onclick="openAddToPlaylistModal(getCurrentTrack())">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
        </button>
    </div>
    <div class="fs-cover-stage" id="fs-swipe-zone">
        <img id="fs-cover" class="fs-cover" src="" alt="">
    </div>
    <div class="fs-info">
        <div style="min-width:0;flex:1;">
            <div id="fs-title" class="fs-title">Портал Rift</div>
            <div id="fs-artist" class="fs-artist">Выберите трек</div>
        </div>
        <div style="display:flex;align-items:center;gap:4px;">
            <button class="tr-act-btn" id="btn-fs-dislike" onclick="toggleCurrentDislike()" title="Дизлайк">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>
            </button>
            <button class="tr-act-btn" id="btn-fs-like" onclick="toggleCurrentLike()" title="Лайк">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
            </button>
        </div>
    </div>
    <div class="fs-wave-wrap">
        <div id="waveform-mobile" class="waveform-scrubber"></div>
        <div class="fs-times tabular">
            <span id="fs-time-cur">0:00</span>
            <span id="fs-time-tot">0:00</span>
        </div>
    </div>
    <div class="fs-controls">
        <button class="ctrl-btn" id="fs-shuffle" onclick="toggleShuffle()">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/><polyline points="21 16 21 21 16 21"/><line x1="15" y1="15" x2="21" y2="21"/><line x1="4" y1="4" x2="9" y2="9"/></svg>
        </button>
        <button class="ctrl-btn" onclick="prevTrack()">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="currentColor"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>
        </button>
        <button class="fs-play-big" onclick="togglePlay()">
            <svg id="fs-icon-play" width="28" height="28" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
            <svg id="fs-icon-pause" width="28" height="28" viewBox="0 0 24 24" fill="currentColor" style="display:none"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>
        </button>
        <button class="ctrl-btn" onclick="nextTrack()">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="currentColor"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
        </button>
        <button class="ctrl-btn" id="fs-repeat" onclick="toggleRepeat()">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>
        </button>
    </div>
    <div class="fs-bottom-actions">
        <button class="btn-ghost" onclick="openDrawer('lyrics')">Текст песни</button>
        <button class="btn-ghost" onclick="openDrawer('queue')">Очередь</button>
    </div>
</div>

<div class="modal-bg" id="modal-create-pl" onclick="if(event.target===this) closeModal('modal-create-pl')">
    <div class="modal-box">
        <div class="modal-title">Новый плейлист</div>
        <input id="pl-name-input" class="modal-input" type="text" placeholder="Название плейлиста" maxlength="80">
        <input id="pl-desc-input" class="modal-input" type="text" placeholder="Описание (необязательно)" maxlength="200">
        <div class="modal-actions">
            <button class="btn-ghost" onclick="closeModal('modal-create-pl')">Отмена</button>
            <button class="btn-primary" onclick="submitCreatePlaylist()">Создать</button>
        </div>
    </div>
</div>

<div class="modal-bg" id="modal-add-pl" onclick="if(event.target===this) closeModal('modal-add-pl')">
    <div class="modal-box">
        <div class="modal-title">Добавить в плейлист</div>
        <div class="pl-pick-list" id="pl-pick-list"></div>
        <div class="modal-actions">
            <button class="btn-ghost" onclick="closeModal('modal-add-pl')">Закрыть</button>
            <button class="btn-primary" onclick="closeModal('modal-add-pl'); openCreatePlaylistModal()">+ Новый</button>
        </div>
    </div>
</div>


<!-- YANDEX MUSIC STYLE IMMERSIVE STAGE (AVATAR + LIVE CUE-APPEARING LYRICS) -->
<div class="ym-stage" id="ym-stage">
    <div class="ym-stage-bg"></div>
    <div class="ym-stage-head pywebview-drag-region">
        <div class="ym-stage-head-left">
            <button class="ctrl-btn" onclick="closeYmStage()" title="Свернуть (Esc)">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="6 9 12 15 18 9"/></svg>
            </button>
            <span class="vibe-chip" id="stage-source-pill">RIFT · LIVE LYRICS</span>
        </div>
        <div class="ym-stage-head-right">
            <div class="lrc-offset-grp" title="Сдвиг текста: если спешит жми −, если отстаёт жми +">
                <button class="lrc-off-btn" onclick="nudgeLyricOffset(-0.5)" title="Медленнее (−0.5 сек)">−</button>
                <span id="lrc-offset-val" class="tabular" style="min-width:40px;text-align:center;cursor:pointer;" onclick="resetLyricOffset()" title="Сбросить сдвиг">0.0с</span>
                <button class="lrc-off-btn" onclick="nudgeLyricOffset(0.5)" title="Быстрее (+0.5 сек)">+</button>
            </div>
            <button class="btn-ghost" style="padding:7px 11px;font-size:12px;color:var(--ym-accent);border-color:rgba(255,204,0,0.35);" onclick="launchWaveByCurrentTrack()" title="Запустить Мою волну по этому треку">
                🌊 По треку
            </button>
            <button class="btn-ghost" style="padding:7px 11px;font-size:12px;color:var(--ym-accent);border-color:rgba(255,204,0,0.35);" onclick="launchWaveByCurrentArtist()" title="Запустить Мою волну по этому исполнителю">
                🎤 По артисту
            </button>
            <button class="btn-ghost" id="btn-reveal-mode" style="padding:7px 11px;font-size:12px;" onclick="toggleLyricRevealMode()" title="Строки появляются точно в момент произнесения">
                В такт: ВКЛ
            </button>
            <button class="btn-ghost" style="padding:7px 11px;font-size:12px;" onclick="openEqModal()">EQ</button>
            <button class="btn-ghost" style="padding:7px 11px;font-size:12px;" onclick="closeYmStage()">Свернуть</button>
            <div class="win-controls">
                <button class="win-btn" onclick="desktopWinAction('minimize')" title="Свернуть">
                    <svg width="12" height="12" viewBox="0 0 12 12"><line x1="2" y1="6" x2="10" y2="6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>
                </button>
                <button class="win-btn" onclick="desktopWinAction('maximize')" title="Развернуть">
                    <svg width="11" height="11" viewBox="0 0 12 12" fill="none"><rect x="2" y="2" width="8" height="8" rx="1.5" stroke="currentColor" stroke-width="1.4"/></svg>
                </button>
                <button class="win-btn close" onclick="desktopWinAction('close')" title="Закрыть Rift">
                    <svg width="12" height="12" viewBox="0 0 12 12"><line x1="2.5" y1="2.5" x2="9.5" y2="9.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><line x1="9.5" y1="2.5" x2="2.5" y2="9.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>
                </button>
            </div>
        </div>
    </div>
    <div class="ym-stage-body">
        <div class="ym-stage-left">
            <div class="ym-avatar-wrap" id="ym-avatar-wrap">
                <img id="stage-cover" class="ym-avatar-img" src="" alt="">
            </div>
            <div class="ym-stage-track-meta">
                <div id="stage-title" class="ym-stage-title">Портал Rift</div>
                <div id="stage-artist" class="ym-stage-artist">Выберите трек</div>
            </div>
            <div class="ym-stage-controls">
                <div class="wave-row" style="max-width:100%;">
                    <span id="stage-time-cur" class="time-txt tabular">0:00</span>
                    <div id="waveform-stage" class="waveform-scrubber"></div>
                    <span id="stage-time-tot" class="time-txt right tabular">0:00</span>
                </div>
                <div class="ym-stage-btns">
                    <button class="ctrl-btn" id="stage-shuffle" onclick="toggleShuffle()" title="Перемешать без повторов">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/><polyline points="21 16 21 21 16 21"/><line x1="15" y1="15" x2="21" y2="21"/><line x1="4" y1="4" x2="9" y2="9"/></svg>
                    </button>
                    <button class="ctrl-btn" onclick="prevTrack()">
                        <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>
                    </button>
                    <button class="ym-stage-play" onclick="togglePlay()">
                        <svg id="st-icon-play" width="24" height="24" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
                        <svg id="st-icon-pause" width="24" height="24" viewBox="0 0 24 24" fill="currentColor" style="display:none"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>
                    </button>
                    <button class="ctrl-btn" onclick="nextTrack()">
                        <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
                    </button>
                    <button class="tr-act-btn" id="btn-stage-dislike" onclick="toggleCurrentDislike()" title="Дизлайк и пропустить (D)">
                        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>
                    </button>
                    <button class="tr-act-btn" id="btn-stage-like" onclick="toggleCurrentLike()" title="Лайк">
                        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                    </button>
                </div>
            </div>
        </div>
        <div class="ym-stage-lyrics-col reveal-cue" id="stage-lyrics-col">
            <div class="empty-box" style="margin:auto;"><strong>Текст песни появится здесь</strong>Включите любой трек — строки будут проявляться точно в момент вокала.</div>
        </div>
    </div>
</div>

<!-- 10-BAND REAL-TIME WEB AUDIO EQUALIZER MODAL -->
<div class="modal-bg" id="modal-eq" onclick="if(event.target===this) closeModal('modal-eq')">
    <div class="eq-modal-box">
        <div class="eq-top-row">
            <div>
                <div class="modal-title" style="margin-bottom:2px;">Эквалайзер Rift · 10 полос</div>
                <div style="font-size:12px;color:var(--text-sub);">Реальный Web Audio DSP в реальном времени</div>
            </div>
            <div style="display:flex;gap:8px;align-items:center;">
                <button class="btn-primary" id="btn-eq-toggle" onclick="toggleEqEnabled()" style="padding:8px 16px;font-size:12.5px;">EQ: ВКЛ</button>
                <button class="btn-ghost" onclick="applyEqPreset('flat')" style="padding:8px 14px;font-size:12.5px;">Сброс</button>
                <button class="ctrl-btn" onclick="closeModal('modal-eq')">✕</button>
            </div>
        </div>
        <canvas id="eq-viz" class="eq-viz-canvas" width="640" height="72"></canvas>
        <div class="eq-presets" id="eq-presets"></div>
        <div class="eq-bands-grid" id="eq-bands-grid"></div>
        <div class="eq-preamp-row">
            <span style="min-width:92px;font-weight:700;">Усиление: <b id="eq-preamp-val" style="color:#d946ef;">0 dB</b></span>
            <input id="eq-preamp-slider" type="range" min="-6" max="6" step="0.5" value="0" oninput="setEqPreamp(this.value)">
        </div>
    </div>
</div>

<!-- IN-APP SETTINGS MODAL (YM + SOUNDCLOUD + YTM + DISCORD RPC) -->
<div class="modal-bg" id="modal-settings" onclick="if(event.target===this) closeModal('modal-settings')">
    <div class="modal-box" style="max-width:480px;">
        <div class="modal-title">Настройки Rift</div>
        <div style="font-size:12.5px;color:var(--text-sub);margin-bottom:12px;line-height:1.48;">
            <b>SoundCloud</b> и <b>YouTube Music</b> работают сразу без токенов.<br>
            Токен <b>Яндекс Музыки</b> открывает 320 кбит/с, Мою волну, чарт и любимые:
        </div>
        <label style="font-size:12px;font-weight:700;color:var(--ym-accent);display:block;margin-bottom:5px;">Яндекс Музыка Token <span id="set-ym-st" style="color:var(--text-muted);"></span></label>
        <input id="set-ym-input" class="modal-input" type="password" placeholder="Вставьте токен ЯМ (или полную ссылку с access_token=...)">

        <div style="border-top:1px solid var(--border);margin:14px 0 12px;padding-top:14px;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:8px;">
                <div>
                    <div style="font-size:13.5px;font-weight:800;color:var(--text);">Discord Rich Presence (Live)</div>
                    <div id="set-rpc-st" style="font-size:11.5px;color:var(--text-sub);margin-top:2px;">Выключено</div>
                </div>
                <label style="display:inline-flex;align-items:center;gap:7px;font-size:12.5px;font-weight:700;cursor:pointer;">
                    <input id="set-rpc-enabled" type="checkbox" style="width:16px;height:16px;accent-color:var(--accent);cursor:pointer;">
                    <span>Вкл</span>
                </label>
            </div>
            <div style="font-size:11.5px;color:var(--text-sub);margin-bottom:8px;line-height:1.45;">
                Показывает в реальном времени трек, артиста, обложку и полоску времени (как Spotify).<br>
                Создай приложение <b>Rift</b> на <code>discord.com/developers/applications</code> и скопируй <b>Application ID</b>:
            </div>
            <input id="set-rpc-cid" class="modal-input" type="text" placeholder="Discord Application ID (например: 1312345678901234567)" style="margin-bottom:8px;">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">
                <span style="font-size:11.5px;color:var(--text-sub);white-space:nowrap;">Заголовок статуса:</span>
                <select id="set-rpc-mode" class="modal-input" style="margin-bottom:0;padding:7px 10px;font-size:12.5px;background:#101018;color:var(--text);cursor:pointer;">
                    <option value="app">Слушает Rift</option>
                    <option value="artist">Слушает &lt;Исполнитель&gt;</option>
                    <option value="track">Слушает &lt;Название трека&gt;</option>
                </select>
            </div>
        </div>

        <div class="modal-actions">
            <button class="btn-ghost" onclick="closeModal('modal-settings')">Закрыть</button>
            <button class="btn-primary ym" onclick="saveSettingsTokens()">Сохранить и применить</button>
        </div>
    </div>
</div>

<!-- YANDEX MUSIC STYLE "НАСТРОИТЬ МОЮ ВОЛНУ" MODAL -->
<div class="modal-bg" id="modal-wave-tuner" onclick="if(event.target===this) closeModal('modal-wave-tuner')">
    <div class="wave-tuner-box">
        <div class="eq-top-row" style="margin-bottom:14px;">
            <div>
                <div class="modal-title" style="margin-bottom:3px;color:var(--ym-accent);">Настроить Мою волну</div>
                <div style="font-size:12px;color:var(--text-sub);" id="wt-active-desc">Точно как в Яндекс Музыке · 320 кбит/с</div>
            </div>
            <button class="ctrl-btn" onclick="closeModal('modal-wave-tuner')">✕</button>
        </div>

        <div class="wt-sec">
            <div class="wt-label">По характеру</div>
            <div class="wt-pills" id="wt-diversity-pills"></div>
        </div>

        <div class="wt-sec">
            <div class="wt-label">Под настроение</div>
            <div class="wt-pills" id="wt-mood-pills"></div>
        </div>

        <div class="wt-sec">
            <div class="wt-label">По языку</div>
            <div class="wt-pills" id="wt-lang-pills"></div>
        </div>

        <div class="wt-sec">
            <div class="wt-label">По занятию, жанру и эпохе</div>
            <div class="wt-pills" id="wt-station-pills"></div>
        </div>

        <div class="wt-sec" style="padding-top:12px;border-top:1px solid var(--border);">
            <div class="wt-label">Волна по конкретной песне или исполнителю</div>
            <div id="wt-current-seed-btns" style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;"></div>
            <div class="wt-seed-row">
                <input id="wt-seed-input" class="modal-input" type="text" placeholder="Например: madk1d, ДИНАСТИЯ, тёмный принц...">
                <button class="btn-ghost" onclick="launchWaveByInput('artist')">🎤 По артисту</button>
                <button class="btn-ghost" onclick="launchWaveByInput('track')">🌊 По песне</button>
            </div>
        </div>

        <div class="modal-actions" style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);">
            <button class="btn-ghost" onclick="resetWaveSettings()">Сбросить</button>
            <button class="btn-primary ym" onclick="applyAndLaunchTunedWave()">▶ Запустить Мою волну</button>
        </div>
    </div>
</div>

<audio id="audio" preload="auto" playsinline></audio>
<audio id="preload-audio" preload="auto" muted style="display:none"></audio>

<script>
const DEFAULT_COVER = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='120'%3E%3Crect width='120' height='120' fill='%23181822'/%3E%3Ccircle cx='60' cy='60' r='34' fill='none' stroke='%231ed760' stroke-width='3' opacity='0.5'/%3E%3Ctext x='50%25' y='54%25' dominant-baseline='middle' text-anchor='middle' fill='%239498ad' font-size='34'%3E%E2%99%AB%3C/text%3E%3C/svg%3E";
const WAVE_BARS = 64;

const state = {
    view: 'home',
    ymEnabled: false,
    ymAccount: '',
    dzEnabled: false,
    dzFlac: false,
    vkEnabled: false,
    ymLikesTracks: [],
    ymLikesPage: 0,
    ymLikesHasMore: false,
    ymPlTracks: [],
    ymPlPage: 0,
    ymPlHasMore: false,
    ymPlKind: null,
    ymPlTitle: '',
    searchQuery: '',
    searchTab: 'all',
    searchData: { tracks: [], ym_tracks: [], sc_tracks: [], artists: [], albums: [] },
    radioTag: 'top',
    radioStations: [],
    tasteMix: null,
    tasteMixTracks: [],
    tasteMixDirty: false,
    lrcLines: [],
    lrcActiveIdx: -1,
    lrcTrackId: null,
    lrcOffset: 0,
    lrcIsEstimated: false,
    lrcLoadedDuration: 0,
    engagedSentForIndex: -1,
    completeSentForIndex: -1,
    trackStartTime: 0,
    homeData: null,
    ymLanding: null,
    ymStationId: 'user:onyourwave',
    waveSettings: {
        station: 'user:onyourwave',
        stationLabel: 'Моя волна',
        diversity: 'default',
        mood_energy: 'all',
        language: 'any',
    },
    activeWave: {
        mode: 'station',
        station: 'user:onyourwave',
        label: 'Моя волна',
        seedTrack: null,
        artistName: '',
        artistId: '',
    },
    library: { likes: [], playlists: [], history: [] },
    likedSet: new Set(),
    dislikedSet: new Set(),
    dynamicRgb: '0, 245, 212',
    queue: [],
    currentIndex: -1,
    shuffle: false,
    repeatMode: 'off',
    autoplayWave: true,
    waveSource: 'ytm',
    isLoadingWave: false,
    drawerMode: null,
    activePlaylistId: null,
    pendingTrackForPlaylist: null,
    retryCountForCurrent: 0,
    viewTrackList: [],
    trackLists: {},
    trackListSeq: 0,
    isSeeking: false,
    wfDesktopBars: [],
    wfMobileBars: [],
    wfStageBars: [],
    stageOpen: false,
    lyricRevealMode: true,
    playedIds: new Set(),
    shuffleBag: [],
    playedSinceBatch: 0,
    batchSize: 10,
    batchTriggerAfter: 5,
    lastVolume: 0.9,
};

const audio = document.getElementById('audio');
const preloadAudio = document.getElementById('preload-audio');

const volSlider = document.getElementById('vol-slider');
audio.volume = 0.9;

document.getElementById('np-cover').src = DEFAULT_COVER;
document.getElementById('fs-cover').src = DEFAULT_COVER;
document.getElementById('stage-cover').src = DEFAULT_COVER;

try {
    const savedPlayed = JSON.parse(localStorage.getItem('rift_played_ids') || '[]');
    if (Array.isArray(savedPlayed)) savedPlayed.slice(-250).forEach(id => state.playedIds.add(id));
} catch (e) {}

function markTrackPlayed(trackId) {
    if (!trackId) return;
    state.playedIds.add(trackId);
    if (state.playedIds.size > 260) {
        const arr = Array.from(state.playedIds).slice(-220);
        state.playedIds = new Set(arr);
    }
    try {
        localStorage.setItem('rift_played_ids', JSON.stringify(Array.from(state.playedIds)));
    } catch (e) {}
}

function getExcludeCsv() {
    const combined = new Set([...state.playedIds, ...state.dislikedSet]);
    state.queue.forEach(t => { if (t?.id) combined.add(t.id); });
    return Array.from(combined).slice(-140).join(',');
}

function rebuildShuffleBag() {
    const indices = [];
    for (let i = 0; i < state.queue.length; i++) {
        if (i === state.currentIndex) continue;
        const t = state.queue[i];
        if (t && !state.playedIds.has(t.id) && !state.dislikedSet.has(t.id)) indices.push(i);
    }
    // Fisher-Yates shuffle
    for (let i = indices.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [indices[i], indices[j]] = [indices[j], indices[i]];
    }
    state.shuffleBag = indices;
}

function esc(s) {
    return String(s ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function fmtTime(sec) {
    if (!sec || isNaN(sec) || !isFinite(sec)) return '0:00';
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60).toString().padStart(2, '0');
    return `${m}:${s}`;
}

function toast(msg, warn = false) {
    const stack = document.getElementById('toast-stack');
    const el = document.createElement('div');
    el.className = 'toast' + (warn ? ' warn' : '');
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
        el.style.opacity = '0';
        el.style.transform = 'translateY(-6px)';
        el.style.transition = 'all 0.25s ease';
        setTimeout(() => el.remove(), 260);
    }, 3200);
}

function getCurrentTrack() {
    return state.currentIndex >= 0 && state.currentIndex < state.queue.length
        ? state.queue[state.currentIndex]
        : null;
}

function triggerWarp() {
    const el = document.getElementById('warp-overlay');
    el.classList.add('active');
    setTimeout(() => el.classList.remove('active'), 320);
}

function extractDominantColor(coverUrl) {
    if (!coverUrl || coverUrl.startsWith('data:')) {
        document.documentElement.style.setProperty('--dynamic-rgb', '30, 215, 96');
        return;
    }
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
        try {
            const canvas = document.createElement('canvas');
            canvas.width = 24;
            canvas.height = 24;
            const ctx = canvas.getContext('2d');
            ctx.drawImage(img, 0, 0, 24, 24);
            const data = ctx.getImageData(0, 0, 24, 24).data;
            let r = 0, g = 0, b = 0, weightSum = 0;
            for (let i = 0; i < data.length; i += 4) {
                const pr = data[i], pg = data[i + 1], pb = data[i + 2];
                const max = Math.max(pr, pg, pb);
                const min = Math.min(pr, pg, pb);
                const sat = max === 0 ? 0 : (max - min) / max;
                const bright = max / 255;
                if (bright < 0.14 || bright > 0.94) continue;
                const w = 0.25 + sat * 2.2;
                r += pr * w; g += pg * w; b += pb * w;
                weightSum += w;
            }
            if (weightSum > 0) {
                const fr = Math.min(240, Math.max(35, Math.round(r / weightSum)));
                const fg = Math.min(240, Math.max(35, Math.round(g / weightSum)));
                const fb = Math.min(240, Math.max(35, Math.round(b / weightSum)));
                state.dynamicRgb = `${fr}, ${fg}, ${fb}`;
                document.documentElement.style.setProperty('--dynamic-rgb', state.dynamicRgb);
                pushPlayerStateToIsland();
            }
        } catch (e) {}
    };
    img.src = `/api/img_proxy?url=${encodeURIComponent(coverUrl)}`;
}

function hashSeed(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
        h ^= str.charCodeAt(i);
        h = Math.imul(h, 16777619);
    }
    return h >>> 0;
}

function buildWaveformPair(_seedStr) {
    ['waveform-desktop', 'waveform-mobile', 'waveform-stage'].forEach(id => {
        const el = document.getElementById(id);
        if (!el || el.querySelector('.prog-track')) return;
        el.innerHTML = '<div class="prog-track"><div class="prog-buf"></div><div class="prog-fill"></div><div class="prog-thumb"></div></div>';
    });
    paintBuffered(0);
}

function paintWaveform(ratio) {
    const pct = (Math.max(0, Math.min(1, ratio || 0)) * 100).toFixed(2) + '%';
    ['waveform-desktop', 'waveform-mobile', 'waveform-stage'].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        const fill = el.querySelector('.prog-fill');
        const thumb = el.querySelector('.prog-thumb');
        if (fill) fill.style.width = pct;
        if (thumb) thumb.style.left = pct;
    });
}

function paintBuffered(ratio) {
    const pct = (Math.max(0, Math.min(1, ratio || 0)) * 100).toFixed(2) + '%';
    ['waveform-desktop', 'waveform-mobile', 'waveform-stage'].forEach(id => {
        const el = document.getElementById(id);
        const buf = el?.querySelector('.prog-buf');
        if (buf) buf.style.width = pct;
    });
}

function bindWaveformInteractions(container) {
    if (!container) return;
    const getRatio = (e) => {
        const rect = container.getBoundingClientRect();
        const x = e.touches ? e.touches[0].clientX : e.clientX;
        return Math.max(0, Math.min(1, (x - rect.left) / rect.width));
    };
    container.addEventListener('pointerdown', (e) => {
        if (!audio.duration || isNaN(audio.duration)) return;
        state.isSeeking = true;
        container.classList.add('seeking');
        container.setPointerCapture?.(e.pointerId);
        const r = getRatio(e);
        audio.currentTime = r * audio.duration;
        paintWaveform(r);
        updateTimeLabels(audio.currentTime, audio.duration);
        pushPlayerStateToIsland();
    });
    container.addEventListener('pointermove', (e) => {
        if (state.isSeeking && audio.duration && !isNaN(audio.duration)) {
            const r = getRatio(e);
            audio.currentTime = r * audio.duration;
            paintWaveform(r);
            updateTimeLabels(audio.currentTime, audio.duration);
        }
    });
    const endSeek = () => {
        state.isSeeking = false;
        container.classList.remove('seeking');
    };
    container.addEventListener('pointerup', endSeek);
    container.addEventListener('pointercancel', endSeek);
}

window.addEventListener('pointerup', () => { state.isSeeking = false; });
buildWaveformPair('rift-boot');
bindWaveformInteractions(document.getElementById('waveform-desktop'));
bindWaveformInteractions(document.getElementById('waveform-mobile'));
bindWaveformInteractions(document.getElementById('waveform-stage'));

function updateTimeLabels(cur, dur) {
    document.getElementById('time-cur').textContent = fmtTime(cur);
    document.getElementById('fs-time-cur').textContent = fmtTime(cur);
    const stc = document.getElementById('stage-time-cur');
    if (stc) stc.textContent = fmtTime(cur);
    if (dur && !isNaN(dur) && isFinite(dur)) {
        document.getElementById('time-tot').textContent = fmtTime(dur);
        document.getElementById('fs-time-tot').textContent = fmtTime(dur);
        const stt = document.getElementById('stage-time-tot');
        if (stt) stt.textContent = fmtTime(dur);
    }
}

function buildStreamUrl(track, refresh = false) {
    const params = new URLSearchParams();
    if (refresh) params.set('refresh', '1');
    if (track.source === 'sc' && track.webpage_url) params.set('url', track.webpage_url);
    const qs = params.toString() ? `?${params.toString()}` : '';
    return `/api/stream/${encodeURIComponent(track.id)}${qs}`;
}

function sendTasteSignal(track, eventType) {
    if (!track || !track.id || track.source === 'radio') return;
    fetch('/api/taste/signal', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ track, event: eventType }),
    }).catch(() => {});
}

function setPlayingState(isPlaying) {
    document.body.classList.toggle('is-playing', isPlaying);
    ['d', 'm', 'fs', 'st'].forEach(p => {
        const pl = document.getElementById(`${p}-icon-play`);
        const ps = document.getElementById(`${p}-icon-pause`);
        if (pl) pl.style.display = isPlaying ? 'none' : 'block';
        if (ps) ps.style.display = isPlaying ? 'block' : 'none';
    });
}

function updateLikeIcons() {
    const t = getCurrentTrack();
    const isLiked = t && state.likedSet.has(t.id);
    const isDisliked = t && state.dislikedSet.has(t.id);
    ['btn-np-like', 'btn-fs-like', 'btn-stage-like'].forEach(id => {
        const btn = document.getElementById(id);
        if (!btn) return;
        btn.classList.toggle('liked', Boolean(isLiked));
        const svg = btn.querySelector('svg');
        if (svg) svg.setAttribute('fill', isLiked ? 'currentColor' : 'none');
    });
    ['btn-np-dislike', 'btn-fs-dislike', 'btn-stage-dislike'].forEach(id => {
        const btn = document.getElementById(id);
        if (!btn) return;
        btn.classList.toggle('disliked', Boolean(isDisliked));
        const svg = btn.querySelector('svg');
        if (svg) svg.setAttribute('fill', isDisliked ? 'currentColor' : 'none');
    });
}

function playQueue(tracks, startIndex = 0, waveSrc = null) {
    if (!tracks || !tracks.length) return;
    if (waveSrc) state.waveSource = waveSrc;
    else { const s = tracks[startIndex]?.source; state.waveSource = s === 'sc' ? 'sc' : (s === 'ym' && state.ymEnabled ? 'ym' : 'ytm'); }
    state.queue = tracks.map(t => ({ ...t }));
    state.playedSinceBatch = 0;
    state.currentIndex = -1;
    playIndex(startIndex);
    rebuildShuffleBag();
}

function registerTrackList(tracks, key = null) {
    const listKey = key || `tl_${++state.trackListSeq}`;
    state.trackLists[listKey] = Array.isArray(tracks) ? tracks.map(t => ({ ...t })) : [];
    // Ограничиваем словарь чтобы не росла память при долгой работе
    const keys = Object.keys(state.trackLists);
    if (keys.length > 40) {
        for (const k of keys) {
            if (k.startsWith('tl_') && k !== listKey) {
                delete state.trackLists[k];
                if (Object.keys(state.trackLists).length <= 28) break;
            }
        }
    }
    return listKey;
}

function getTrackFromList(key, idx) {
    const list = state.trackLists[key];
    if (!list || idx < 0 || idx >= list.length) return null;
    return list[idx];
}

function playFromList(key, idx = 0, waveSrc = null) {
    const list = state.trackLists[key];
    if (!list || !list.length) return;
    const safeIdx = Math.max(0, Math.min(list.length - 1, idx));
    const _s = list[safeIdx]?.source; const autoSrc = waveSrc || (_s === 'sc' ? 'sc' : (_s === 'ym' && state.ymEnabled ? 'ym' : 'ytm'));
    playQueue(list, safeIdx, autoSrc);
}

function playFromCurrentView(idx) {
    if (!state.viewTrackList.length) return;
    playQueue(state.viewTrackList, idx);
}

function playTasteMixTrack(idx = 0) {
    const list = (state.trackLists.taste_home && state.trackLists.taste_home.length)
        ? state.trackLists.taste_home
        : ((state.tasteMixTracks && state.tasteMixTracks.length)
            ? state.tasteMixTracks
            : (state.tasteMix?.tracks || []));
    if (!list.length) {
        launchSmartWave();
        return;
    }
    const safeIdx = Math.max(0, Math.min(list.length - 1, idx));
    const waveSrc = list[safeIdx]?.source === 'ym' && state.ymEnabled ? 'ym' : 'ytm';
    playQueue(list, safeIdx, waveSrc);
}

function openArtistFromTrack(artistId, artistName) {
    const cleanName = String(artistName || '').split(/,|&|feat\.|ft\./i)[0].trim();
    if (artistId && (String(artistId).startsWith('ym_') || String(artistId).startsWith('sc_'))) {
        openArtistView(artistId, cleanName);
        return;
    }
    if (cleanName) {
        openArtistByName(cleanName, state.ymEnabled ? 'ym' : 'ytm');
        return;
    }
    if (artistId) openArtistView(artistId, cleanName);
}

async function playIndex(idx, isRetry = false) {
    if (idx < 0 || idx >= state.queue.length) return;

    // Если пользователь переключил предыдущий трек раньше 10 секунд — фиксируем skip для Taste Engine
    if (!isRetry && state.currentIndex >= 0 && state.currentIndex !== idx) {
        const prevT = getCurrentTrack();
        if (prevT && prevT.source !== 'radio' && audio.currentTime > 0.5 && audio.currentTime < 10 && state.engagedSentForIndex !== state.currentIndex) {
            sendTasteSignal(prevT, 'skip');
        }
    }

    state.currentIndex = idx;
    if (!isRetry) {
        state.retryCountForCurrent = 0;
        state.engagedSentForIndex = -1;
        state.completeSentForIndex = -1;
        state.trackStartTime = Date.now();
    }

    const track = state.queue[idx];
    document.body.classList.toggle('playing-ym', track.source === 'ym');
    document.body.classList.toggle('playing-sc', track.source === 'sc');

    if (!isRetry) {
        triggerWarp();
        buildWaveformPair(`${track.id}-${track.title}`);
        paintWaveform(0);
        sendTasteSignal(track, 'play');
        state.tasteMixDirty = true;
    }

    if (!isRetry && track.source !== 'radio') {
        markTrackPlayed(track.id);
        state.playedSinceBatch++;
        state.shuffleBag = state.shuffleBag.filter(i => i !== idx && !state.playedIds.has(state.queue[i]?.id));
    }

    const cover = track.cover || DEFAULT_COVER;
    document.getElementById('np-cover').src = cover;
    document.getElementById('fs-cover').src = cover;
    document.getElementById('stage-cover').src = cover;
    document.getElementById('np-title').textContent = track.title;
    document.getElementById('np-artist').textContent = track.artist;
    document.getElementById('fs-title').textContent = track.title;
    document.getElementById('fs-artist').textContent = track.artist;
    document.getElementById('stage-title').textContent = track.title;
    document.getElementById('stage-artist').textContent = track.artist;
    const sp = document.getElementById('stage-source-pill');
    if (sp) {
        const bm = badgeMeta(track.source);
        sp.textContent = `RIFT · ${bm.text} · LIVE LYRICS`;
    }
    document.getElementById('np-status').textContent = isRetry
        ? 'Повторное подключение...'
        : (track.source === 'ym' ? 'Яндекс Музыка · Загрузка 320 кбит/с...' : (track.source === 'sc' ? 'SoundCloud · Загрузка потока...' : 'Подключаем поток...'));

    updateTimeLabels(0, track.duration || 0);
    updateLikeIcons();
    extractDominantColor(track.cover);
    highlightActiveTrackRows();

    ensureEqAudioGraph();
    audio.src = buildStreamUrl(track, isRetry);
    audio.load();
    audio.play().catch(() => {});

    updateMediaSession(track);
    recordHistory(track);
    prefetchNextTrack();

    if (state.drawerMode === 'queue') renderQueueDrawer();
    if (state.drawerMode === 'lyrics' || state.stageOpen) loadLyricsDrawer(track);

    // Партия по 10 треков: после 5 прослушанных автоматически подгружаем ещё 10 уникальных треков!
    if (state.autoplayWave && track.source !== 'radio') {
        const remainingUnplayed = state.queue.filter((t, i) => i > state.currentIndex && !state.playedIds.has(t.id)).length;
        if (state.playedSinceBatch >= state.batchTriggerAfter || remainingUnplayed <= 4) {
            state.playedSinceBatch = 0;
            appendWaveTracks(track, false, state.batchSize);
        }
    }
}

let _prefetchTimer = null;

function hoverPrefetchTrack(_track) {
    // Отключено для экономии ЦП (не гоняем yt-dlp при случайном движении мышки)
}

async function prefetchNextTrack() {
    clearTimeout(_prefetchTimer);
    const curIdx = state.currentIndex;
    _prefetchTimer = setTimeout(() => {
        if (state.currentIndex !== curIdx) return;
        const next = state.queue[curIdx + 1];
        if (!next || next.source === 'radio') return;
        const params = new URLSearchParams();
        if (next.source === 'sc' && next.webpage_url) {
            params.set('url', next.webpage_url);
        }
        const qs = params.toString() ? `?${params.toString()}` : '';
        fetch(`/api/prefetch/${encodeURIComponent(next.id)}${qs}`, { method: 'POST' }).catch(() => {});
    }, 4000);
}

audio.addEventListener('playing', () => {
    setPlayingState(true);
    const t = getCurrentTrack();
    if (!t) return;
    const st = document.getElementById('np-status');
    const waveSuffix = state.activeWave?.label ? ` · ${state.activeWave.label}` : '';
    if (t.source === 'ym') st.textContent = `Яндекс Музыка · 320k${waveSuffix}`;
    else if (t.source === 'sc') st.textContent = `SoundCloud${waveSuffix}`;
    else st.textContent = `YouTube Music${waveSuffix}`;
});
audio.addEventListener('progress', () => {
    try {
        if (audio.duration && audio.buffered && audio.buffered.length) {
            const end = audio.buffered.end(audio.buffered.length - 1);
            paintBuffered(end / audio.duration);
        }
    } catch (e) {}
});
audio.addEventListener('waiting', () => { document.getElementById('np-status').textContent = 'Буферизация...'; });
audio.addEventListener('pause', () => setPlayingState(false));
audio.addEventListener('timeupdate', () => {
    const cur = audio.currentTime || 0;
    const dur = audio.duration || 0;
    const t = getCurrentTrack();

    // Сигналы Taste Engine: engaged (>= 28с или 40%) и complete (>= 80%)
    if (t && t.source !== 'radio') {
        if (state.engagedSentForIndex !== state.currentIndex && (cur >= 28 || (dur > 20 && cur / dur >= 0.4))) {
            state.engagedSentForIndex = state.currentIndex;
            sendTasteSignal(t, 'engaged');
        }
        if (state.completeSentForIndex !== state.currentIndex && dur > 20 && cur / dur >= 0.8) {
            state.completeSentForIndex = state.currentIndex;
            sendTasteSignal(t, 'complete');
        }
    }

    // Синхронизация прыгающего караоке-текста LRCLIB
    syncKaraokeLyrics(cur);

    if (state.isSeeking) return;
    if (t && t.source === 'radio') {
        document.getElementById('time-cur').textContent = 'LIVE';
        document.getElementById('time-tot').textContent = '∞';
        document.getElementById('fs-time-cur').textContent = 'LIVE';
        document.getElementById('fs-time-tot').textContent = '∞';
        paintWaveform(((cur % 8) / 8));
        return;
    }
    updateTimeLabels(cur, dur);
    if (dur && !isNaN(dur) && isFinite(dur)) paintWaveform(cur / dur);
});
audio.addEventListener('ended', () => {
    if (state.repeatMode === 'one') {
        audio.currentTime = 0;
        audio.play().catch(() => {});
        return;
    }
    nextTrack();
});
audio.addEventListener('error', () => {
    const track = getCurrentTrack();
    if (!track) return;
    if (state.retryCountForCurrent < 1) {
        state.retryCountForCurrent++;
        toast(`Переподключаю «${track.title}»...`, true);
        setTimeout(() => playIndex(state.currentIndex, true), 500);
        return;
    }
    toast(`Трек «${track.title}» недоступен — пропускаю`, true);
    setTimeout(() => nextTrack(), 900);
});

function togglePlay() {
    if (!audio.src) {
        if (state.queue.length) playIndex(0);
        else launchSmartWave();
        return;
    }
    if (audio.paused) audio.play().catch(() => {});
    else audio.pause();
}

function nextTrack() {
    if (!state.queue.length) return;
    if (state.shuffle) {
        // Вытаскиваем случайный НЕПРОСЛУШАННЫЙ трек из колоды shuffleBag — никогда не повторяется!
        let nextIdx = -1;
        while (state.shuffleBag.length) {
            const cand = state.shuffleBag.pop();
            const ct = state.queue[cand];
            if (ct && cand !== state.currentIndex && !state.playedIds.has(ct.id)) {
                nextIdx = cand;
                break;
            }
        }
        if (nextIdx === -1) {
            rebuildShuffleBag();
            if (state.shuffleBag.length) nextIdx = state.shuffleBag.pop();
        }
        if (nextIdx !== -1) {
            playIndex(nextIdx);
            return;
        }
        if (state.autoplayWave) {
            appendWaveTracks(getCurrentTrack(), true, state.batchSize);
            return;
        }
        if (state.repeatMode === 'all') {
            state.queue.forEach(t => state.playedIds.delete(t.id));
            rebuildShuffleBag();
            if (state.shuffleBag.length) playIndex(state.shuffleBag.pop());
            return;
        }
        return;
    }
    if (state.currentIndex + 1 < state.queue.length) {
        playIndex(state.currentIndex + 1);
    } else if (state.autoplayWave) {
        appendWaveTracks(getCurrentTrack(), true, state.batchSize);
    } else if (state.repeatMode === 'all') {
        playIndex(0);
    }
}

function prevTrack() {
    if (audio.currentTime > 4) { audio.currentTime = 0; return; }
    if (state.currentIndex > 0) playIndex(state.currentIndex - 1);
}

function toggleShuffle() {
    state.shuffle = !state.shuffle;
    document.getElementById('btn-shuffle').classList.toggle('active', state.shuffle);
    document.getElementById('fs-shuffle').classList.toggle('active', state.shuffle);
    document.getElementById('stage-shuffle')?.classList.toggle('active', state.shuffle);
    if (state.shuffle) rebuildShuffleBag();
    toast(state.shuffle ? 'Рандом без повторов включён' : 'Перемешивание выключено');
}

function toggleRepeat() {
    const order = ['off', 'all', 'one'];
    state.repeatMode = order[(order.indexOf(state.repeatMode) + 1) % order.length];
    const on = state.repeatMode !== 'off';
    document.getElementById('btn-repeat').classList.toggle('active', on);
    document.getElementById('fs-repeat').classList.toggle('active', on);
    toast({ off: 'Повтор выключен', all: 'Повтор очереди', one: 'Повтор трека' }[state.repeatMode]);
}

function toggleMute() {
    if (audio.muted || audio.volume === 0) {
        audio.muted = false;
        audio.volume = state.lastVolume || 0.9;
        volSlider.value = audio.volume;
    } else {
        state.lastVolume = audio.volume;
        audio.muted = true;
    }
    syncVolumeIcon();
    pushPlayerStateToIsland(true);
}

function syncVolumeIcon() {
    const muted = audio.muted || audio.volume === 0;
    document.getElementById('vol-icon-on').style.display = muted ? 'none' : 'block';
    document.getElementById('vol-icon-off').style.display = muted ? 'block' : 'none';
}

volSlider.addEventListener('input', () => {
    audio.muted = false;
    audio.volume = parseFloat(volSlider.value);
    state.lastVolume = audio.volume;
    syncVolumeIcon();
    pushPlayerStateToIsland(true);
});

function updateMediaSession(track) {
    if (!('mediaSession' in navigator)) return;
    navigator.mediaSession.metadata = new MediaMetadata({
        title: track.title,
        artist: track.artist,
        album: track.album || 'Rift',
        artwork: track.cover ? [{ src: track.cover, sizes: '512x512', type: 'image/jpeg' }] : [],
    });
    navigator.mediaSession.setActionHandler('play', () => audio.play().catch(() => {}));
    navigator.mediaSession.setActionHandler('pause', () => audio.pause());
    navigator.mediaSession.setActionHandler('previoustrack', () => prevTrack());
    navigator.mediaSession.setActionHandler('nexttrack', () => nextTrack());
    try {
        navigator.mediaSession.setActionHandler('seekto', (d) => {
            if (d.seekTime != null && audio.duration) audio.currentTime = d.seekTime;
        });
    } catch (e) {}
}

window.addEventListener('keydown', (e) => {
    const tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || e.target.isContentEditable) return;
    if (e.code === 'Space') { e.preventDefault(); togglePlay(); }
    else if (e.code === 'ArrowRight') {
        e.preventDefault();
        if (e.shiftKey) nextTrack();
        else if (audio.duration) audio.currentTime = Math.min(audio.duration, audio.currentTime + 5);
    } else if (e.code === 'ArrowLeft') {
        e.preventDefault();
        if (e.shiftKey) prevTrack();
        else audio.currentTime = Math.max(0, audio.currentTime - 5);
    } else if (e.key.toLowerCase() === 'm') toggleMute();
    else if (e.key.toLowerCase() === 'l') toggleYmStage();
    else if (e.key.toLowerCase() === 'e') openEqModal();
    else if (e.key.toLowerCase() === 'd') toggleCurrentDislike();
    else if (e.key === 'Escape') {
        closeYmStage();
        closeModal('modal-eq');
        closeModal('modal-settings');
        closeModal('modal-wave-tuner');
        closeModal('modal-create-pl');
        closeModal('modal-add-pl');
    }
});

const WAVE_DIVERSITY_OPTS = [
    ['default',  '⚖️ Любимое + новое'],
    ['discover', '✨ Незнакомое'],
    ['favorite', '❤️ Любимое'],
    ['popular',  '🔥 Популярное'],
];
const WAVE_MOOD_OPTS = [
    ['all',    'Любое'],
    ['active', '⚡ Бодрое'],
    ['fun',    '🎉 Весёлое'],
    ['calm',   '🌙 Спокойное'],
    ['sad',    '🌧 Грустное'],
];
const WAVE_LANG_OPTS = [
    ['any',         'Любой'],
    ['russian',     '🇷🇺 Русский'],
    ['not-russian', '🌍 Иностранный'],
];
const WAVE_STATION_OPTS = [
    ['user:onyourwave',     '🌊 Моя волна'],
    ['activity:workout',    '🏋️ Тренировка'],
    ['activity:work',       '💻 Работа / Учёба'],
    ['activity:driving',    '🚗 В дороге'],
    ['activity:party',      '🪩 Вечеринка'],
    ['activity:wake-up',    '☀️ Проснуться'],
    ['activity:fall-asleep','💤 Заснуть'],
    ['genre:rusrap',        '🎤 Русский рэп'],
    ['genre:rap',           '🎧 Хип-хоп / Рэп'],
    ['genre:rock',          '🎸 Рок'],
    ['genre:alternative',   '⚡ Альтернатива'],
    ['genre:electronics',   '🎛 Электроника'],
    ['genre:pop',           '✨ Поп'],
    ['genre:indie',         '🌿 Инди'],
    ['genre:metal',         '🤘 Метал'],
    ['epoch:nineties',      '📼 90-е'],
    ['epoch:twothousands',  '💿 2000-е'],
    ['epoch:twothousandtens','📱 2010-е'],
];

try {
    const savedWs = JSON.parse(localStorage.getItem('rift_wave_settings_v7') || 'null');
    if (savedWs && typeof savedWs === 'object') {
        Object.assign(state.waveSettings, savedWs);
    }
} catch (e) {}

function saveWaveSettings() {
    try { localStorage.setItem('rift_wave_settings_v7', JSON.stringify(state.waveSettings)); } catch (e) {}
}

function describeWaveSettings() {
    const ws = state.waveSettings;
    const parts = [ws.stationLabel || 'Моя волна'];
    const divMap = { discover: 'Незнакомое', favorite: 'Любимое', popular: 'Популярное' };
    const moodMap = { active: 'Бодрое', fun: 'Весёлое', calm: 'Спокойное', sad: 'Грустное' };
    const langMap = { russian: 'Русский', 'not-russian': 'Иностранный' };
    if (divMap[ws.diversity]) parts.push(divMap[ws.diversity]);
    if (moodMap[ws.mood_energy]) parts.push(moodMap[ws.mood_energy]);
    if (langMap[ws.language]) parts.push(langMap[ws.language]);
    return parts.join(' · ');
}

function renderWaveTunerUi() {
    const ws = state.waveSettings;
    const dBox = document.getElementById('wt-diversity-pills');
    const mBox = document.getElementById('wt-mood-pills');
    const lBox = document.getElementById('wt-lang-pills');
    const sBox = document.getElementById('wt-station-pills');
    const desc = document.getElementById('wt-active-desc');
    if (desc) desc.textContent = describeWaveSettings();

    if (dBox) dBox.innerHTML = WAVE_DIVERSITY_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.diversity === id ? 'active' : ''}" onclick="setWaveOpt('diversity','${id}')">${lbl}</button>`
    ).join('');
    if (mBox) mBox.innerHTML = WAVE_MOOD_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.mood_energy === id ? 'active' : ''}" onclick="setWaveOpt('mood_energy','${id}')">${lbl}</button>`
    ).join('');
    if (lBox) lBox.innerHTML = WAVE_LANG_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.language === id ? 'active' : ''}" onclick="setWaveOpt('language','${id}')">${lbl}</button>`
    ).join('');
    if (sBox) sBox.innerHTML = WAVE_STATION_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.station === id ? 'active' : ''}" onclick="setWaveStationOpt('${id}','${esc(lbl.replace(/^\S+\s+/, ''))}')">${lbl}</button>`
    ).join('');

    const cur = getCurrentTrack();
    const curBox = document.getElementById('wt-current-seed-btns');
    if (curBox) {
        if (cur) {
            curBox.innerHTML = `
                <button class="btn-primary ym" style="padding:8px 14px;font-size:12.5px;" onclick="closeModal('modal-wave-tuner'); launchWaveByCurrentTrack()">🌊 По треку: ${esc(cur.title.slice(0, 26))}</button>
                <button class="btn-ghost" style="padding:8px 14px;font-size:12.5px;border-color:rgba(255,204,0,0.45);color:var(--ym-accent);" onclick="closeModal('modal-wave-tuner'); launchWaveByCurrentArtist()">🎤 По артисту: ${esc(cur.artist.slice(0, 26))}</button>
            `;
        } else {
            curBox.innerHTML = '';
        }
    }
}

function openWaveTunerModal() {
    renderWaveTunerUi();
    document.getElementById('modal-wave-tuner').classList.add('open');
}

function setWaveOpt(key, val) {
    state.waveSettings[key] = val;
    saveWaveSettings();
    renderWaveTunerUi();
}

function setWaveStationOpt(stationId, label) {
    state.waveSettings.station = stationId;
    state.waveSettings.stationLabel = label;
    saveWaveSettings();
    renderWaveTunerUi();
}

function resetWaveSettings() {
    state.waveSettings = {
        station: 'user:onyourwave',
        stationLabel: 'Моя волна',
        diversity: 'default',
        mood_energy: 'all',
        language: 'any',
    };
    saveWaveSettings();
    renderWaveTunerUi();
}

function applyAndLaunchTunedWave() {
    closeModal('modal-wave-tuner');
    state.tasteMixDirty = true;
    launchSmartWave();
    if (state.view === 'home') loadTasteMixSection(true);
}

function quickLaunchWavePreset(patch) {
    Object.assign(state.waveSettings, patch);
    saveWaveSettings();
    state.tasteMixDirty = true;
    launchSmartWave();
    if (state.view === 'home') renderHomeView();
}

function launchSmartWave() {
    if (state.ymEnabled) launchYmWave();
    else launchWave();
}

async function launchYmWave() {
    const ws = state.waveSettings;
    const label = describeWaveSettings();
    toast(`Запускаю «${label}»...`);
    try {
        const params = new URLSearchParams({
            station: ws.station || 'user:onyourwave',
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        const res = await fetch(`/api/ym/wave?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: 'station',
                station: ws.station || 'user:onyourwave',
                label,
                seedTrack: null,
                artistName: '',
                artistId: '',
            };
            playQueue(data.tracks, 0, 'ym');
            toast(`${label} · ${data.tracks.length} свежих треков`);
        } else {
            toast(data.error || 'Не удалось запустить Мою волну ЯМ', true);
        }
    } catch (e) {
        toast('Ошибка сети при запуске Моей волны', true);
    }
}

async function launchWave(seedTrack = null) {
    const ws = state.waveSettings;
    const label = seedTrack ? `Волна по треку: ${seedTrack.title}` : describeWaveSettings();
    toast(`Подбираю 10 треков (${label})...`);
    try {
        const params = new URLSearchParams({
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        if (seedTrack) {
            params.set('seed', seedTrack.id);
            params.set('q', `${seedTrack.artist} ${seedTrack.title}`);
        }
        const res = await fetch(`/api/wave?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: seedTrack ? 'track' : 'station',
                station: ws.station || 'user:onyourwave',
                label,
                seedTrack,
                artistName: '',
                artistId: '',
            };
            playQueue(data.tracks, 0, 'ytm');
            toast(`${label} · ${data.tracks.length} треков`);
        } else {
            toast(data.error || 'Не удалось запустить Волну', true);
        }
    } catch (e) {
        toast('Ошибка сети при запуске Волны', true);
    }
}

async function launchWaveByTrack(track) {
    if (!track) return;
    const ws = state.waveSettings;
    toast(`Моя волна по песне «${track.title}»...`);
    try {
        const params = new URLSearchParams({
            track_id: track.id || '',
            title: track.title || '',
            artist: track.artist || '',
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        const res = await fetch(`/api/wave/track?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: 'track',
                station: data.station || '',
                label: data.label || `Волна по треку: ${track.title}`,
                seedTrack: track,
                artistName: '',
                artistId: '',
            };
            playQueue(data.tracks, 0, data.source === 'sc' ? 'sc' : (data.source === 'ym' ? 'ym' : 'ytm'));
            toast(`${state.activeWave.label} · ${data.tracks.length} треков`);
        } else {
            toast(data.error || 'Не удалось запустить волну по треку', true);
        }
    } catch (e) {
        toast('Ошибка запуска волны по треку', true);
    }
}

async function launchWaveByArtist(artistName, artistId = '') {
    const cleanName = String(artistName || '').trim();
    if (!cleanName && !artistId) return;
    const ws = state.waveSettings;
    const primary = cleanName.split(/,|&|feat\.|ft\./i)[0].trim() || cleanName;
    toast(`Моя волна по исполнителю «${primary}»...`);
    try {
        const params = new URLSearchParams({
            artist: primary,
            artist_id: artistId || '',
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        const res = await fetch(`/api/wave/artist?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: 'artist',
                station: data.station || '',
                label: data.label || `Волна по артисту: ${primary}`,
                seedTrack: null,
                artistName: primary,
                artistId: data.artist_id || artistId || '',
            };
            playQueue(data.tracks, 0, data.source === 'ym' ? 'ym' : 'ytm');
            toast(`${state.activeWave.label} · ${data.tracks.length} треков`);
        } else {
            toast(data.error || 'Не удалось запустить волну по артисту', true);
        }
    } catch (e) {
        toast('Ошибка запуска волны по исполнителю', true);
    }
}

function launchWaveByCurrentTrack() {
    const t = getCurrentTrack();
    if (!t) return toast('Сначала включите любой трек', true);
    launchWaveByTrack(t);
}

function launchWaveByCurrentArtist() {
    const t = getCurrentTrack();
    if (!t) return toast('Сначала включите любой трек', true);
    launchWaveByArtist(t.artist, t.artist_id || '');
}

function launchWaveByInput(kind) {
    const inp = document.getElementById('wt-seed-input');
    const val = (inp?.value || '').trim();
    if (!val) return toast('Введите название песни или имя артиста', true);
    closeModal('modal-wave-tuner');
    if (kind === 'artist') {
        launchWaveByArtist(val, '');
    } else {
        launchWaveByTrack({ id: '', title: val, artist: '' });
    }
}

async function appendWaveTracks(seedTrack, autoPlayNext = false, batchLimit = 10) {
    if (state.isLoadingWave) return;
    state.isLoadingWave = true;
    try {
        let data;
        const excludeCsv = getExcludeCsv();
        const ws = state.waveSettings;
        const aw = state.activeWave || { mode: 'station', station: ws.station || 'user:onyourwave' };
        const lastId = seedTrack?.id || state.queue[state.queue.length - 1]?.id || '';

        if (aw.mode === 'track' && aw.seedTrack) {
            const params = new URLSearchParams({
                track_id: aw.seedTrack.id || '',
                title: aw.seedTrack.title || '',
                artist: aw.seedTrack.artist || '',
                diversity: ws.diversity || 'default',
                mood_energy: ws.mood_energy || 'all',
                language: ws.language || 'any',
                queue: lastId,
                limit: String(batchLimit),
                exclude: excludeCsv,
            });
            const res = await fetch(`/api/wave/track?${params.toString()}`);
            data = await res.json();
        } else if (aw.mode === 'artist' && (aw.artistName || aw.artistId)) {
            const params = new URLSearchParams({
                artist: aw.artistName || '',
                artist_id: aw.artistId || '',
                diversity: ws.diversity || 'default',
                mood_energy: ws.mood_energy || 'all',
                language: ws.language || 'any',
                queue: lastId,
                limit: String(batchLimit),
                exclude: excludeCsv,
            });
            const res = await fetch(`/api/wave/artist?${params.toString()}`);
            data = await res.json();
        } else if (state.waveSource === 'sc' && seedTrack && String(seedTrack.id || '').startsWith('sc_')) {
            const params = new URLSearchParams({
                track_id: seedTrack.id,
                title: seedTrack.title || '',
                artist: seedTrack.artist || '',
                limit: String(batchLimit),
                exclude: excludeCsv,
            });
            const res = await fetch(`/api/wave/track?${params.toString()}`);
            data = await res.json();
        } else if (state.waveSource === 'ym' && state.ymEnabled) {
            const params = new URLSearchParams({
                station: aw.station || ws.station || 'user:onyourwave',
                diversity: ws.diversity || 'default',
                mood_energy: ws.mood_energy || 'all',
                language: ws.language || 'any',
                queue: lastId,
                limit: String(batchLimit),
                exclude: excludeCsv,
            });
            const res = await fetch(`/api/ym/wave?${params.toString()}`);
            data = await res.json();
        } else {
            const params = new URLSearchParams({
                diversity: ws.diversity || 'default',
                mood_energy: ws.mood_energy || 'all',
                language: ws.language || 'any',
                limit: String(batchLimit),
                exclude: excludeCsv,
            });
            if (seedTrack) {
                params.set('seed', seedTrack.id);
                params.set('q', `${seedTrack.artist} ${seedTrack.title}`);
            }
            const res = await fetch(`/api/wave?${params.toString()}`);
            data = await res.json();
        }

        const existing = new Set(state.queue.map(t => t.id));
        const newIndices = [];
        for (const t of data.tracks || []) {
            if (!existing.has(t.id) && !state.playedIds.has(t.id)) {
                const newIdx = state.queue.length;
                state.queue.push(t);
                existing.add(t.id);
                newIndices.push(newIdx);
            }
        }
        if (newIndices.length > 0) {
            for (let i = newIndices.length - 1; i > 0; i--) {
                const j = Math.floor(Math.random() * (i + 1));
                [newIndices[i], newIndices[j]] = [newIndices[j], newIndices[i]];
            }
            state.shuffleBag.unshift(...newIndices);
            if (state.drawerMode === 'queue') renderQueueDrawer();
            prefetchNextTrack();
            if (autoPlayNext) {
                playIndex(state.shuffle ? newIndices[0] : (state.currentIndex + 1));
            }
        }
    } catch (e) {}
    finally { state.isLoadingWave = false; }
}

async function checkYmStatus() {
    try {
        const res = await fetch('/api/sources/status');
        const data = await res.json();
        state.ymEnabled = Boolean(data.ym?.enabled);
        state.ymAccount = data.ym?.account || '';

        const sec = document.getElementById('ym-sidebar-section');
        sec.classList.toggle('visible', state.ymEnabled);
        if (state.ymAccount) document.getElementById('ym-account-tag').textContent = state.ymAccount;

        const waveBtn = document.getElementById('topbar-wave-btn');
        waveBtn.classList.toggle('ym-ready', state.ymEnabled);
        document.getElementById('topbar-wave-label').textContent = state.ymEnabled ? 'Моя волна' : 'Умная волна';
    } catch (e) {}
}

async function openYmLikesView(reset = true) {
    state.view = 'ym_likes';
    setActiveNav('ym-likes');
    const main = document.getElementById('main-content');
    if (reset) {
        state.ymLikesPage = 0;
        state.ymLikesTracks = [];
        main.innerHTML = renderSkeletons('tracks');
    }
    try {
        const res = await fetch(`/api/ym/likes?page=${state.ymLikesPage}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        state.ymLikesTracks = reset ? (data.tracks || []) : state.ymLikesTracks.concat(data.tracks || []);
        state.ymLikesHasMore = Boolean(data.has_more);
        main.innerHTML = `
            <div class="detail-hero">
                <div class="detail-cover ym-grad">
                    <svg width="68" height="68" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </div>
                <div class="detail-meta">
                    <div class="detail-type ym">Яндекс Музыка · 320 кбит/с</div>
                    <h1 class="detail-title">Любимые ЯМ</h1>
                    <div class="detail-sub">Загружено ${state.ymLikesTracks.length}${data.total ? ' из ' + data.total : ''} треков</div>
                    <div class="detail-actions">
                        ${state.ymLikesTracks.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}
                        <button class="btn-ghost" onclick="launchYmWave()">Моя волна</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(state.ymLikesTracks)}
            ${state.ymLikesHasMore ? `<button class="load-more-btn" onclick="state.ymLikesPage++; openYmLikesView(false)">Загрузить ещё треки ЯМ</button>` : ''}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Не удалось загрузить Любимые ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function openYmPlaylistsView() {
    state.view = 'ym_playlists';
    setActiveNav('ym-playlists');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('cards');
    try {
        const res = await fetch('/api/ym/playlists');
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        const pls = data.playlists || [];
        main.innerHTML = `
            <div class="section-head" style="margin-top:0;">
                <h1 class="section-title" style="font-size:26px;">Плейлисты Яндекс Музыки</h1>
            </div>
            ${pls.length ? `<div class="cards-grid">${pls.map(p => `
                <div class="media-card" onclick="openYmPlaylistDetail('${esc(p.kind)}', '${esc(p.title)}', true)">
                    <div class="media-card-img-wrap">
                        <img class="media-card-img" src="${esc(p.cover || DEFAULT_COVER)}" loading="lazy" alt="">
                    </div>
                    <div class="media-card-title">${esc(p.title)}</div>
                    <div class="media-card-sub">${p.track_count} треков · ЯМ</div>
                </div>
            `).join('')}</div>` : '<div class="empty-box"><strong>Плейлистов пока нет</strong></div>'}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка плейлистов ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function openYmPlaylistDetail(kind, title, reset = true) {
    state.view = 'ym_playlist_detail';
    state.ymPlKind = kind;
    state.ymPlTitle = title;
    setActiveNav('ym-playlists');
    const main = document.getElementById('main-content');
    if (reset) {
        state.ymPlPage = 0;
        state.ymPlTracks = [];
        main.innerHTML = renderSkeletons('tracks');
    }
    try {
        const res = await fetch(`/api/ym/playlist/${encodeURIComponent(kind)}?page=${state.ymPlPage}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        state.ymPlTracks = reset ? (data.tracks || []) : state.ymPlTracks.concat(data.tracks || []);
        state.ymPlHasMore = Boolean(data.has_more);
        const cover = state.ymPlTracks.find(t => t.cover)?.cover || DEFAULT_COVER;
        main.innerHTML = `
            <div class="detail-hero">
                <img class="detail-cover" src="${esc(cover)}" alt="">
                <div class="detail-meta">
                    <div class="detail-type ym">Плейлист Яндекс Музыки</div>
                    <h1 class="detail-title">${esc(data.title || title)}</h1>
                    <div class="detail-sub">${state.ymPlTracks.length}${data.total ? ' из ' + data.total : ''} треков</div>
                    <div class="detail-actions">
                        ${state.ymPlTracks.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}
                        <button class="btn-ghost" onclick="openYmPlaylistsView()">← Все плейлисты ЯМ</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(state.ymPlTracks)}
            ${state.ymPlHasMore ? `<button class="load-more-btn" onclick="state.ymPlPage++; openYmPlaylistDetail(state.ymPlKind, state.ymPlTitle, false)">Загрузить ещё</button>` : ''}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка плейлиста ЯМ</strong>${esc(e.message)}</div>`;
    }
}


async function launchYmStation(stationId, label = 'Волна ЯМ') {
    state.ymStationId = stationId;
    state.waveSettings.station = stationId;
    state.waveSettings.stationLabel = label;
    saveWaveSettings();
    await launchYmWave();
}

async function openYmChartView() {
    state.view = 'ym_chart';
    setActiveNav('ym-chart');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch('/api/ym/chart');
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        main.innerHTML = `
            <div class="detail-hero">
                <div class="detail-cover ym-grad" style="font-size:44px;font-weight:900;">TOP</div>
                <div class="detail-meta">
                    <div class="detail-type ym">Яндекс Музыка · 320 кбит/с</div>
                    <h1 class="detail-title">Чарт Яндекс Музыки</h1>
                    <div class="detail-sub">${(data.tracks || []).length} главных треков прямо сейчас</div>
                    <div class="detail-actions">
                        ${data.tracks?.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать чарт</button>` : ''}
                        <button class="btn-ghost" onclick="launchYmWave()">Моя волна</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(data.tracks || [])}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка чарта ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function openYmExtPlaylist(uid, kind, title) {
    state.view = 'ym_ext_pl';
    setActiveNav('ym-playlists');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/ym/playlist_ext/${encodeURIComponent(uid)}/${encodeURIComponent(kind)}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        const cov = data.cover || (data.tracks || []).find(t => t.cover)?.cover || DEFAULT_COVER;
        main.innerHTML = `
            <div class="detail-hero">
                <img class="detail-cover" src="${esc(cov)}" alt="">
                <div class="detail-meta">
                    <div class="detail-type ym">Подборка Яндекс Музыки · 320 кбит/с</div>
                    <h1 class="detail-title">${esc(data.title || title)}</h1>
                    <div class="detail-sub">${esc(data.description || '')}${data.description ? ' · ' : ''}${(data.tracks || []).length} треков</div>
                    <div class="detail-actions">
                        ${data.tracks?.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}
                        <button class="btn-ghost" onclick="navigate('home')">← На главную</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(data.tracks || [])}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка подборки ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function loadYmLandingHome() {
    const box = document.getElementById('ym-landing-home');
    if (!box || !state.ymEnabled) return;
    if (!state.ymLanding) {
        try {
            const res = await fetch('/api/ym/landing');
            state.ymLanding = await res.json();
        } catch (e) {
            state.ymLanding = { playlists: [], chart: [] };
        }
    }
    if (state.view !== 'home') return;
    const ld = state.ymLanding;
    let html = '';
    if (ld.playlists?.length) {
        html += `
            <div class="section-head">
                <h2 class="section-title">Подборки Яндекс Музыки</h2>
                <span class="section-sub">Плейлист дня · Дежавю · Премьера · Тайник</span>
            </div>
            <div class="cards-grid">
                ${ld.playlists.slice(0, 6).map(p => `
                    <div class="media-card" onclick="openYmExtPlaylist('${esc(p.uid)}', '${esc(p.kind)}', '${esc(p.title)}')">
                        <div class="media-card-img-wrap">
                            <img class="media-card-img" src="${esc(p.cover || DEFAULT_COVER)}" loading="lazy" alt="">
                            <button class="card-play-fab" style="background:var(--ym-accent);color:#09090d;"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></button>
                        </div>
                        <div class="media-card-title">${esc(p.title)}</div>
                        <div class="media-card-sub">${esc(p.description || (p.track_count + ' треков · ЯМ'))}</div>
                    </div>
                `).join('')}
            </div>
        `;
    }
    if (ld.chart?.length) {
        registerTrackList(ld.chart, 'ym_chart_home_full');
        html += `
            <div class="section-head">
                <h2 class="section-title">Чарт Яндекс Музыки</h2>
                <div style="display:flex;gap:8px;">
                    <button class="btn-ghost" onclick="openYmChartView()">Весь чарт</button>
                    <button class="btn-primary ym" style="padding:8px 16px;font-size:12.5px;" onclick="playFromList('ym_chart_home_full', 0, 'ym')">▶ Слушать</button>
                </div>
            </div>
            ${renderTrackListHtml(ld.chart.slice(0, 12), { listKey: 'ym_chart_home' })}
        `;
    }
    box.innerHTML = html;
}

async function fetchLibrary() {
    try {
        const res = await fetch('/api/library');
        const data = await res.json();
        state.library = data;
        state.likedSet = new Set((data.likes || []).map(t => t.id));
        state.dislikedSet = new Set(data.dislikes || []);
        renderSidebarPlaylists();
        updateLikeIcons();
    } catch (e) {}
}

function renderSidebarPlaylists() {
    const box = document.getElementById('sidebar-playlists');
    const likesCount = (state.library.likes || []).length;
    let html = `
        <button class="pl-nav-item ${state.view === 'likes' ? 'active' : ''}" onclick="navigate('likes')">
            <div class="pl-thumb likes">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
            </div>
            <div class="pl-nav-meta">
                <div class="pl-nav-name">Любимые Rift</div>
                <div class="pl-nav-sub">${likesCount} треков</div>
            </div>
        </button>
    `;
    for (const pl of state.library.playlists || []) {
        const thumb = pl.cover
            ? `<img class="pl-thumb" src="${esc(pl.cover)}" alt="">`
            : `<div class="pl-thumb"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg></div>`;
        html += `
            <button class="pl-nav-item ${state.view === 'playlist' && state.activePlaylistId === pl.id ? 'active' : ''}" onclick="openPlaylistView(${pl.id})">
                ${thumb}
                <div class="pl-nav-meta">
                    <div class="pl-nav-name">${esc(pl.name)}</div>
                    <div class="pl-nav-sub">Плейлист · ${pl.track_count}</div>
                </div>
            </button>
        `;
    }
    box.innerHTML = html;
}

async function toggleLikeTrack(track, btnEl = null) {
    if (!track || !track.id) return;
    try {
        const res = await fetch('/api/likes/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        const data = await res.json();
        if (data.liked) { state.likedSet.add(track.id); toast(`В Любимых Rift: ${track.title}`); }
        else { state.likedSet.delete(track.id); toast(`Удалено из Любимых: ${track.title}`); }
        if (btnEl) {
            btnEl.classList.toggle('liked', data.liked);
            const svg = btnEl.querySelector('svg');
            if (svg) svg.setAttribute('fill', data.liked ? 'currentColor' : 'none');
        }
        updateLikeIcons();
        await fetchLibrary();
        if (state.view === 'likes') renderLikesView();
    } catch (e) { toast('Не удалось обновить лайк', true); }
}

function toggleCurrentLike() { const t = getCurrentTrack(); if (t) toggleLikeTrack(t); }

async function toggleDislikeTrack(track, btnEl = null) {
    if (!track || !track.id) return;
    try {
        const res = await fetch('/api/dislikes/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        const data = await res.json();
        if (data.disliked) {
            state.dislikedSet.add(track.id);
            state.likedSet.delete(track.id);
            state.tasteMixDirty = true;
            state.shuffleBag = state.shuffleBag.filter(i => state.queue[i]?.id !== track.id);
            toast(`Дизлайк «${track.title}» — больше не включу`, true);
        } else {
            state.dislikedSet.delete(track.id);
            toast(`Дизлайк снят: ${track.title}`);
        }
        if (btnEl) {
            btnEl.classList.toggle('disliked', data.disliked);
            const svg = btnEl.querySelector('svg');
            if (svg) svg.setAttribute('fill', data.disliked ? 'currentColor' : 'none');
        }
        updateLikeIcons();
        pushPlayerStateToIsland();
        // Если дизлайкнули текущий играющий трек — мгновенно перелистываем!
        if (data.disliked && getCurrentTrack()?.id === track.id) {
            nextTrack();
        }
    } catch (e) { toast('Не удалось поставить дизлайк', true); }
}

function toggleCurrentDislike() { const t = getCurrentTrack(); if (t) toggleDislikeTrack(t); }

async function recordHistory(track) {
    try {
        await fetch('/api/history', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
    } catch (e) {}
}

function openCreatePlaylistModal() {
    document.getElementById('pl-name-input').value = '';
    document.getElementById('pl-desc-input').value = '';
    document.getElementById('modal-create-pl').classList.add('open');
    setTimeout(() => document.getElementById('pl-name-input').focus(), 50);
}

async function submitCreatePlaylist() {
    const name = document.getElementById('pl-name-input').value.trim();
    const description = document.getElementById('pl-desc-input').value.trim();
    if (!name) return toast('Введите название плейлиста', true);
    try {
        const res = await fetch('/api/playlists', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name, description }),
        });
        const pl = await res.json();
        if (pl.error) return toast(pl.error, true);
        closeModal('modal-create-pl');
        toast(`Плейлист «${pl.name}» создан`);
        await fetchLibrary();
        if (state.pendingTrackForPlaylist) {
            await addTrackToPlaylist(pl.id, state.pendingTrackForPlaylist);
            state.pendingTrackForPlaylist = null;
        }
        if (state.view === 'library') renderLibraryView();
    } catch (e) { toast('Ошибка создания плейлиста', true); }
}

function openAddToPlaylistModal(track) {
    if (!track) return;
    state.pendingTrackForPlaylist = track;
    const list = document.getElementById('pl-pick-list');
    const pls = state.library.playlists || [];
    list.innerHTML = !pls.length
        ? '<div style="color:var(--text-sub);font-size:13px;padding:8px 0;">Пока нет плейлистов — создайте первый кнопкой ниже.</div>'
        : pls.map(p => `<button class="pl-pick-btn" onclick="addTrackToPlaylist(${p.id}, state.pendingTrackForPlaylist)"><span>${esc(p.name)}</span><span style="color:var(--text-sub);font-size:12px;">${p.track_count}</span></button>`).join('');
    document.getElementById('modal-add-pl').classList.add('open');
}

async function addTrackToPlaylist(playlistId, track) {
    if (!track) return;
    try {
        await fetch(`/api/playlists/${playlistId}/tracks`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        closeModal('modal-add-pl');
        state.pendingTrackForPlaylist = null;
        toast(`Добавлено в плейлист: ${track.title}`);
        await fetchLibrary();
        if (state.view === 'playlist' && state.activePlaylistId === playlistId) openPlaylistView(playlistId);
    } catch (e) { toast('Не удалось добавить трек', true); }
}

async function deletePlaylist(playlistId) {
    if (!confirm('Удалить этот плейлист?')) return;
    try {
        await fetch(`/api/playlists/${playlistId}`, { method: 'DELETE' });
        toast('Плейлист удалён');
        await fetchLibrary();
        navigate('library');
    } catch (e) {}
}

async function removeTrackFromPlaylist(playlistId, trackId) {
    try {
        await fetch(`/api/playlists/${playlistId}/tracks`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track_id: trackId }),
        });
        toast('Трек удалён из плейлиста');
        await fetchLibrary();
        openPlaylistView(playlistId);
    } catch (e) {}
}

function exportLibrary() { window.location.href = '/api/library/export'; }

async function importLibraryFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
        const json = JSON.parse(await file.text());
        const res = await fetch('/api/library/import', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(json),
        });
        const data = await res.json();
        if (data.error) return toast(data.error, true);
        toast(`Импортировано: ${data.imported_likes} лайков, ${data.imported_playlists} плейлистов`);
        await fetchLibrary();
        if (state.view === 'library') renderLibraryView();
    } catch (err) { toast('Неверный JSON-файл', true); }
    finally { e.target.value = ''; }
}

function closeModal(id) { document.getElementById(id).classList.remove('open'); if (id === 'modal-eq') { applyEqToNodes(); if (!state.stageOpen) stopVisualizerLoop(); } }

function setActiveNav(key) {
    ['home', 'search', 'library', 'ym-likes', 'ym-chart', 'ym-playlists'].forEach(k => {
        document.getElementById(`nav-${k}`)?.classList.toggle('active', k === key);
        document.getElementById(`mnav-${k}`)?.classList.toggle('active', k === key);
    });
}

function navigate(view) {
    state.view = view;
    setActiveNav(view);
    renderSidebarPlaylists();
    if (view === 'home') renderHomeView();
    else if (view === 'search') renderSearchView();
    else if (view === 'library') renderLibraryView();
    else if (view === 'likes') renderLikesView();
}

function badgeMeta(source) {
    if (source === 'ym') return { cls: 'ym', text: 'ЯМ' };
    if (source === 'sc') return { cls: 'sc', text: 'SC' };
    return { cls: 'ytm', text: 'YTM' };
}

function renderTrackListHtml(tracks, opts = {}) {
    const listKey = registerTrackList(tracks || [], opts.listKey || null);
    state.viewTrackList = state.trackLists[listKey];
    if (!tracks || !tracks.length) {
        return `<div class="empty-box"><strong>Список пуст</strong>${esc(opts.emptyText || 'Треки появятся здесь.')}</div>`;
    }
    const cur = getCurrentTrack();
    return `<div class="track-list">${tracks.map((t, i) => {
        const active = cur && cur.id === t.id;
        const liked = state.likedSet.has(t.id);
        const bm = badgeMeta(t.source);
        return `
            <div class="track-row ${active ? 'active' : ''} src-${bm.cls}" data-tid="${esc(t.id)}" onclick="playFromList('${listKey}', ${i})">
                <div class="tr-idx tabular">${i + 1}</div>
                <div class="tr-cover-wrap">
                    <img class="tr-cover" src="${esc(t.cover || DEFAULT_COVER)}" loading="lazy" alt="">
                    <div class="eq-mini"><svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></div>
                </div>
                <div class="tr-info">
                    <div class="tr-title">${esc(t.title)}</div>
                    <div class="tr-sub">
                        <span class="src-badge ${bm.cls}">${bm.text}</span>
                        <span class="tr-artist-link" title="Открыть исполнителя" onclick="event.stopPropagation(); openArtistFromTrack('${esc(t.artist_id || '')}', '${esc(t.artist)}')">${esc(t.artist)}</span>${t.album ? `<span> · ${esc(t.album)}</span>` : ''}
                    </div>
                </div>
                <button class="tr-act-btn wave-btn" title="Моя волна по этой песне" onclick="event.stopPropagation(); launchWaveByTrack(getTrackFromList('${listKey}', ${i}))">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
                </button>
                <button class="tr-act-btn wave-btn" title="Моя волна по исполнителю ${esc(t.artist)}" onclick="event.stopPropagation(); { const _t = getTrackFromList('${listKey}', ${i}); if (_t) launchWaveByArtist(_t.artist, _t.artist_id || ''); }">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
                </button>
                <button class="tr-act-btn ${state.dislikedSet.has(t.id) ? 'disliked' : ''}" title="Дизлайк" onclick="event.stopPropagation(); toggleDislikeTrack(getTrackFromList('${listKey}', ${i}), this)">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="${state.dislikedSet.has(t.id) ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>
                </button>
                <button class="tr-act-btn ${liked ? 'liked' : ''}" title="Лайк" onclick="event.stopPropagation(); toggleLikeTrack(getTrackFromList('${listKey}', ${i}), this)">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="${liked ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </button>
                ${opts.playlistId ? `
                    <button class="tr-act-btn" title="Удалить" onclick="event.stopPropagation(); removeTrackFromPlaylist(${opts.playlistId}, '${esc(t.id)}')">✕</button>
                ` : `
                    <button class="tr-act-btn" title="В плейлист" onclick="event.stopPropagation(); openAddToPlaylistModal(getTrackFromList('${listKey}', ${i}))">
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                    </button>
                `}
                <div class="tr-dur tabular">${fmtTime(t.duration)}</div>
            </div>
        `;
    }).join('')}</div>`;
}

function highlightActiveTrackRows() {
    const cur = getCurrentTrack();
    document.querySelectorAll('.track-row').forEach(row => {
        row.classList.toggle('active', Boolean(cur && row.dataset.tid === cur.id));
    });
}

function renderSkeletons(type = 'tracks') {
    if (type === 'cards') return `<div class="cards-grid">${Array(6).fill('<div class="skeleton skel-card"></div>').join('')}</div>`;
    return Array(7).fill('<div class="skeleton skel-row"></div>').join('');
}

async function renderHomeView() {
    const main = document.getElementById('main-content');
    const histSlice = (state.library.history || []).slice(0, 10);
    if (histSlice.length) registerTrackList(histSlice, 'history_home');
    const historyHtml = histSlice.length
        ? `
            <div class="section-head"><h2 class="section-title">Недавно слушали</h2></div>
            <div class="cards-grid">
                ${histSlice.map((t, idx) => `
                    <div class="media-card" onclick="playFromList('history_home', ${idx})">
                        <div class="media-card-img-wrap">
                            <span class="card-src-pill ${badgeMeta(t.source).cls}">${badgeMeta(t.source).text}</span>
                            <img class="media-card-img" src="${esc(t.cover || DEFAULT_COVER)}" loading="lazy" alt="">
                            <button class="card-play-fab" onclick="event.stopPropagation(); playFromList('history_home', ${idx})"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></button>
                        </div>
                        <div class="media-card-title">${esc(t.title)}</div>
                        <div class="media-card-sub"><span class="tr-artist-link" onclick="event.stopPropagation(); openArtistFromTrack('${esc(t.artist_id || '')}', '${esc(t.artist)}')">${esc(t.artist)}</span></div>
                    </div>
                `).join('')}
            </div>
        ` : '';

    const ymQuickHtml = state.ymEnabled ? `
        <div class="section-head"><h2 class="section-title">Яндекс Музыка</h2><span class="section-sub">Подключено · 320 кбит/с</span></div>
        <div class="cards-grid">
            <div class="media-card" onclick="launchYmWave()">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#ffcc00,#ff6a00,#8b5cf6);display:flex;align-items:center;justify-content:center;">
                    <svg width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="#0a0a0d" stroke-width="2.4"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
                </div>
                <div class="media-card-title">Моя волна</div>
                <div class="media-card-sub">Персональный поток ЯМ</div>
            </div>
            <div class="media-card" onclick="openYmLikesView(true)">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#ffcc00,#ff7b00);display:flex;align-items:center;justify-content:center;color:#0a0a0d;">
                    <svg width="52" height="52" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </div>
                <div class="media-card-title">Любимые ЯМ</div>
                <div class="media-card-sub">Твоя коллекция</div>
            </div>
            <div class="media-card" onclick="openYmPlaylistsView()">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#1e1e2c,#3b3b58);display:flex;align-items:center;justify-content:center;color:#ffcc00;">
                    <svg width="50" height="50" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M3 7h18M3 12h14M3 17h10"/></svg>
                </div>
                <div class="media-card-title">Плейлисты ЯМ</div>
                <div class="media-card-sub">Подборки аккаунта</div>
            </div>
        </div>
    ` : '';

    const ws = state.waveSettings;
    main.innerHTML = `
        <section class="portal-banner">
            <div class="portal-content">
                <div class="portal-kicker">
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
                    Rift · Яндекс Музыка + SoundCloud + YouTube Music
                </div>
                <h1 class="portal-title">Моя волна и музыка без лишнего</h1>
                <p class="portal-desc">${state.ymEnabled
                    ? 'Яндекс Музыка (320 кбит/с), SoundCloud без токена и YouTube Music. Включай «Незнакомое», волну по любой песне или исполнителю и настраивай вайб под себя.'
                    : 'SoundCloud и YouTube Music работают сразу без токена. Добавь токен в настройках (⚙), чтобы включить Яндекс Музыку (320 кбит/с) и Мою волну.'}</p>
                <div style="margin-top:10px;"><span class="active-wave-banner">⚡ Сейчас выбрано: ${esc(describeWaveSettings())}</span></div>
            </div>
            <div class="portal-actions">
                <button class="portal-cta ${state.ymEnabled ? 'ym-cta' : ''}" onclick="launchSmartWave()">▶ Моя волна</button>
                <button class="btn-ghost" onclick="openWaveTunerModal()">🎛 Настроить волну</button>
            </div>
        </section>

        <div class="filter-pills" style="margin-top:-8px;margin-bottom:18px;">
            <button class="filter-pill ym ${ws.diversity === 'discover' ? 'active' : ''}" onclick="quickLaunchWavePreset({diversity:'discover', station:'user:onyourwave', stationLabel:'Моя волна'})">✨ Незнакомое</button>
            <button class="filter-pill ym ${ws.diversity === 'default' && ws.mood_energy === 'all' && ws.station === 'user:onyourwave' ? 'active' : ''}" onclick="quickLaunchWavePreset({diversity:'default', mood_energy:'all', language:'any', station:'user:onyourwave', stationLabel:'Моя волна'})">⚖️ Баланс</button>
            <button class="filter-pill ym ${ws.diversity === 'favorite' ? 'active' : ''}" onclick="quickLaunchWavePreset({diversity:'favorite', station:'user:onyourwave', stationLabel:'Моя волна'})">❤️ Любимое</button>
            <button class="filter-pill ym ${ws.diversity === 'popular' ? 'active' : ''}" onclick="quickLaunchWavePreset({diversity:'popular', station:'user:onyourwave', stationLabel:'Моя волна'})">🔥 Популярное</button>
            <button class="filter-pill ym ${ws.mood_energy === 'active' ? 'active' : ''}" onclick="quickLaunchWavePreset({mood_energy:'active', station:'user:onyourwave', stationLabel:'Моя волна'})">⚡ Бодрое</button>
            <button class="filter-pill ym ${ws.mood_energy === 'fun' ? 'active' : ''}" onclick="quickLaunchWavePreset({mood_energy:'fun', station:'user:onyourwave', stationLabel:'Моя волна'})">🎉 Весёлое</button>
            <button class="filter-pill ym ${ws.mood_energy === 'calm' ? 'active' : ''}" onclick="quickLaunchWavePreset({mood_energy:'calm', station:'user:onyourwave', stationLabel:'Моя волна'})">🌙 Спокойное</button>
            <button class="filter-pill ym ${ws.mood_energy === 'sad' ? 'active' : ''}" onclick="quickLaunchWavePreset({mood_energy:'sad', station:'user:onyourwave', stationLabel:'Моя волна'})">🌧 Грустное</button>
            <button class="filter-pill ym ${ws.language === 'russian' ? 'active' : ''}" onclick="quickLaunchWavePreset({language:'russian', station:'user:onyourwave', stationLabel:'Моя волна'})">🇷🇺 Русское</button>
            <button class="filter-pill ym ${ws.language === 'not-russian' ? 'active' : ''}" onclick="quickLaunchWavePreset({language:'not-russian', station:'user:onyourwave', stationLabel:'Моя волна'})">🌍 Иностранное</button>
            <button class="filter-pill" onclick="openWaveTunerModal()">🎛 По песне / артисту / жанрам...</button>
        </div>

        <div id="taste-mix-box">
            <div class="section-head"><h2 class="section-title">Под твой вайб</h2></div>
            ${renderSkeletons('cards')}
        </div>
        ${ymQuickHtml}
        ${state.ymEnabled ? `<div id="ym-landing-home">${renderSkeletons('cards')}</div>` : ''}
        ${historyHtml}
        <div id="home-dynamic">${renderSkeletons('tracks')}</div>
    `;
    loadTasteMixSection();
    if (state.ymEnabled) loadYmLandingHome();

    if (!state.homeData) {
        try {
            const res = await fetch('/api/home');
            state.homeData = await res.json();
        } catch (e) { state.homeData = { trending: [], artists: [], albums: [] }; }
    }
    if (state.view !== 'home') return;

    const dyn = document.getElementById('home-dynamic');
    const d = state.homeData;
    let html = '';
    if (d.trending?.length) {
        html += `
            <div class="section-head">
                <h2 class="section-title">Мировые чарты YouTube Music</h2>
                <button class="btn-ghost" onclick="playFromList('ytm_chart_home', 0, 'ytm')">Слушать всё</button>
            </div>
            ${renderTrackListHtml(d.trending, { listKey: 'ytm_chart_home' })}
        `;
    }
    if (d.artists?.length) {
        html += `
            <div class="section-head"><h2 class="section-title">Популярные артисты</h2></div>
            <div class="cards-grid">
                ${d.artists.map(a => `
                    <div class="media-card" onclick="openArtistView('${esc(a.id)}', '${esc(a.name)}')">
                        <div class="media-card-img-wrap round"><img class="media-card-img" src="${esc(a.cover || DEFAULT_COVER)}" loading="lazy" alt=""></div>
                        <div class="media-card-title">${esc(a.name)}</div>
                        <div class="media-card-sub">${esc(a.subscribers || 'Исполнитель')}</div>
                    </div>
                `).join('')}
            </div>
        `;
    }
    if (d.albums?.length) {
        html += `
            <div class="section-head"><h2 class="section-title">Подборка альбомов</h2></div>
            <div class="cards-grid">
                ${d.albums.map(al => `
                    <div class="media-card" onclick="openAlbumView('${esc(al.id)}')">
                        <div class="media-card-img-wrap"><img class="media-card-img" src="${esc(al.cover || DEFAULT_COVER)}" loading="lazy" alt=""></div>
                        <div class="media-card-title">${esc(al.title)}</div>
                        <div class="media-card-sub">${esc(al.artist)}${al.year ? ' · ' + esc(al.year) : ''}</div>
                    </div>
                `).join('')}
            </div>
        `;
    }
    dyn.innerHTML = html || '<div class="empty-box"><strong>Чарты недоступны</strong>Используйте поиск сверху.</div>';
}


async function loadTasteMixSection(refresh = false) {
    const box = document.getElementById('taste-mix-box');
    if (!box) return;
    const needFetch = refresh || !state.tasteMix || !state.tasteMix.tracks?.length || state.tasteMixDirty;
    if (refresh) {
        box.innerHTML = `<div class="section-head"><h2 class="section-title">Под твой вайб</h2></div>${renderSkeletons('cards')}`;
    }
    if (needFetch) {
        try {
            const tp = new URLSearchParams({
                diversity: state.waveSettings.diversity || 'default',
                mood_energy: state.waveSettings.mood_energy || 'all',
                language: state.waveSettings.language || 'any',
            });
            if (refresh) tp.set('refresh', '1');
            const r = await fetch(`/api/taste/for_you?${tp.toString()}`);
            const fetched = await r.json();
            if (fetched && Array.isArray(fetched.tracks) && fetched.tracks.length) {
                state.tasteMix = fetched;
                state.tasteMixTracks = fetched.tracks.slice();
                state.tasteMixDirty = false;
            } else if (!state.tasteMix) {
                state.tasteMix = fetched || { tracks: [] };
                state.tasteMixTracks = [];
                state.tasteMixDirty = false;
            }
        } catch (e) {
            if (!state.tasteMixTracks.length) {
                box.innerHTML = '';
                return;
            }
        }
    }
    if (state.view !== 'home') return;
    const tm = state.tasteMix;
    const tracks = (tm && tm.tracks && tm.tracks.length) ? tm.tracks : state.tasteMixTracks;
    state.tasteMixTracks = tracks.slice();
    if (tracks.length) registerTrackList(tracks, 'taste_home');
    if (!tracks.length) {
        box.innerHTML = `
            <div class="section-head">
                <div>
                    <h2 class="section-title">Под твой вайб</h2>
                    <div class="section-sub">Послушай 1–2 трека или включи Волну — Rift сразу подстроится под твой вкус</div>
                </div>
                <button class="btn-primary" onclick="launchSmartWave()">▶ Настроить вайб</button>
            </div>
        `;
        return;
    }
    box.innerHTML = `
        <div class="section-head">
            <div>
                <h2 class="section-title">Под твой вайб</h2>
                ${tm?.reason ? `<div style="margin-top:5px;"><span class="vibe-chip">✦ ${esc(tm.reason)}</span></div>` : ''}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button class="btn-ghost" onclick="loadTasteMixSection(true)">Обновить</button>
                <button class="btn-primary" onclick="playTasteMixTrack(0)">▶ Слушать вайб</button>
            </div>
        </div>
        <div class="cards-grid">
            ${tracks.slice(0, 10).map((t, idx) => `
                <div class="media-card" onclick="playTasteMixTrack(${idx})">
                    <div class="media-card-img-wrap">
                        <span class="card-src-pill ${badgeMeta(t.source).cls}">${badgeMeta(t.source).text}</span>
                        <img class="media-card-img" src="${esc(t.cover || DEFAULT_COVER)}" loading="lazy" alt="">
                        <button class="card-play-fab" onclick="event.stopPropagation(); playTasteMixTrack(${idx})"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></button>
                    </div>
                    <div class="media-card-title">${esc(t.title)}</div>
                    <div class="media-card-sub"><span class="tr-artist-link" onclick="event.stopPropagation(); openArtistFromTrack('${esc(t.artist_id || '')}', '${esc(t.artist)}')">${esc(t.artist)}</span></div>
                </div>
            `).join('')}
        </div>
    `;
}

let searchTimer = null;
const searchInput = document.getElementById('search-input');
const searchClear = document.getElementById('search-clear');

searchInput.addEventListener('input', () => {
    const val = searchInput.value.trim();
    searchClear.classList.toggle('show', val.length > 0);
    clearTimeout(searchTimer);
    if (!val) {
        state.searchQuery = '';
        if (state.view === 'search') renderSearchView();
        return;
    }
    searchTimer = setTimeout(() => {
        state.searchQuery = val;
        if (state.view !== 'search') { state.view = 'search'; setActiveNav('search'); }
        runSearch();
    }, 350);
});

searchInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && searchInput.value.trim()) {
        clearTimeout(searchTimer);
        state.searchQuery = searchInput.value.trim();
        state.view = 'search';
        setActiveNav('search');
        runSearch();
    }
});

function clearSearch() {
    searchInput.value = '';
    searchClear.classList.remove('show');
    state.searchQuery = '';
    if (state.view === 'search') renderSearchView();
}

function setSearchTab(tab) {
    state.searchTab = tab;
    if (state.searchQuery) runSearch();
    else renderSearchView();
}

async function runSearch() {
    const q = state.searchQuery;
    const tab = state.searchTab;
    renderSearchShell(true);
    try {
        const res = await fetch(`/api/search?q=${encodeURIComponent(q)}&tab=${encodeURIComponent(tab)}`);
        const data = await res.json();
        if (state.searchQuery !== q || state.searchTab !== tab) return;
        state.searchData = data;
        renderSearchResults();
    } catch (e) {
        if (state.view === 'search') {
            document.getElementById('search-results-box').innerHTML = '<div class="empty-box"><strong>Ошибка сети</strong>Попробуйте ещё раз.</div>';
        }
    }
}

function renderSearchShell(loading = false) {
    const main = document.getElementById('main-content');
    const tabs = [
        ['all', 'Всё', ''],
        ['ym', 'Яндекс Музыка', 'ym'],
        ['sc', 'SoundCloud', 'sc'],
        ['tracks', 'YouTube Music', ''],
        ['artists', 'Артисты', ''],
        ['albums', 'Альбомы', ''],
    ];
    main.innerHTML = `
        <div class="filter-pills">
            ${tabs.map(([id, label, cls]) => `
                <button class="filter-pill ${cls} ${state.searchTab === id ? 'active' : ''}" onclick="setSearchTab('${id}')">${label}</button>
            `).join('')}
        </div>
        <div id="search-results-box">${loading ? renderSkeletons(state.searchTab === 'artists' || state.searchTab === 'albums' ? 'cards' : 'tracks') : ''}</div>
    `;
}

function renderSearchView() {
    if (!state.searchQuery) {
        renderSearchShell(false);
        document.getElementById('search-results-box').innerHTML = `
            <div class="empty-box">
                <strong>Поиск: Яндекс Музыка, SoundCloud и YouTube Music</strong>
                Введите название трека, артиста или вставьте прямую ссылку <b>soundcloud.com/...</b> — SoundCloud работает сразу без токена.
            </div>
        `;
        return;
    }
    renderSearchShell(false);
    renderSearchResults();
}

function renderArtistCardsHtml(list) {
    return `<div class="cards-grid">${list.map(a => {
        const src = a.source || (String(a.id || '').startsWith('ym_') ? 'ym' : (String(a.id || '').startsWith('sc_') ? 'sc' : 'ytm'));
        const bm = badgeMeta(src);
        const fallbackSub = src === 'ym' ? 'Яндекс Музыка' : (src === 'sc' ? 'SoundCloud' : 'YouTube Music');
        return `
            <div class="media-card" onclick="openArtistView('${esc(a.id)}', '${esc(a.name)}')">
                <div class="media-card-img-wrap round">
                    <span class="card-src-pill ${bm.cls}">${bm.text}</span>
                    <img class="media-card-img" src="${esc(a.cover || DEFAULT_COVER)}" loading="lazy" alt="">
                </div>
                <div class="media-card-title">${esc(a.name)}</div>
                <div class="media-card-sub">${esc(a.subscribers || fallbackSub)}</div>
            </div>
        `;
    }).join('')}</div>`;
}

function renderAlbumCardsHtml(list) {
    return `<div class="cards-grid">${list.map(al => {
        const isYm = al.source === 'ym' || String(al.id || '').startsWith('ym_');
        return `
            <div class="media-card" onclick="openAlbumView('${esc(al.id)}')">
                <div class="media-card-img-wrap">
                    <span class="card-src-pill ${isYm ? 'ym' : 'ytm'}">${isYm ? 'ЯМ' : 'YTM'}</span>
                    <img class="media-card-img" src="${esc(al.cover || DEFAULT_COVER)}" loading="lazy" alt="">
                </div>
                <div class="media-card-title">${esc(al.title)}</div>
                <div class="media-card-sub">${esc(al.artist)}${al.year ? ' · ' + esc(al.year) : ''}</div>
            </div>
        `;
    }).join('')}</div>`;
}

function renderSearchResults() {
    const box = document.getElementById('search-results-box');
    if (!box) return;
    const d = state.searchData;
    const tab = state.searchTab;

    if (tab === 'ym') {
        if (d.error) { box.innerHTML = `<div class="empty-box"><strong>Яндекс Музыка</strong>${esc(d.error)}</div>`; return; }
        let html = '';
        if (d.artists?.length) {
            html += `<div class="section-head" style="margin-top:0;"><h2 class="section-title">Артисты Яндекс Музыки</h2></div>${renderArtistCardsHtml(d.artists)}`;
        }
        if (d.ym_tracks?.length) {
            html += `<div class="section-head"><h2 class="section-title">Треки Яндекс Музыки (320k)</h2></div>${renderTrackListHtml(d.ym_tracks)}`;
        }
        if (d.albums?.length) {
            html += `<div class="section-head"><h2 class="section-title">Альбомы Яндекс Музыки</h2></div>${renderAlbumCardsHtml(d.albums)}`;
        }
        box.innerHTML = html || '<div class="empty-box"><strong>В Яндекс Музыке ничего не найдено</strong></div>';
        return;
    }
    if (tab === 'sc') {
        if (d.error) { box.innerHTML = `<div class="empty-box"><strong>SoundCloud</strong>${esc(d.error)}</div>`; return; }
        let html = '';
        if (d.artists?.length) {
            html += `<div class="section-head" style="margin-top:0;"><h2 class="section-title">Артисты SoundCloud</h2></div>${renderArtistCardsHtml(d.artists)}`;
        }
        if (d.sc_tracks?.length) {
            html += `<div class="section-head"><h2 class="section-title">Треки SoundCloud</h2></div>${renderTrackListHtml(d.sc_tracks)}`;
        }
        box.innerHTML = html || '<div class="empty-box"><strong>В SoundCloud ничего не найдено</strong>Попробуйте другое название или вставьте прямую ссылку soundcloud.com/...</div>';
        return;
    }
    if (tab === 'tracks') {
        box.innerHTML = renderTrackListHtml(d.tracks || [], { emptyText: 'Треки YouTube Music не найдены.' });
        return;
    }
    if (tab === 'artists') {
        const list = d.artists || [];
        box.innerHTML = list.length ? renderArtistCardsHtml(list) : '<div class="empty-box"><strong>Артисты не найдены</strong></div>';
        return;
    }
    if (tab === 'albums') {
        const list = d.albums || [];
        box.innerHTML = list.length ? renderAlbumCardsHtml(list) : '<div class="empty-box"><strong>Альбомы не найдены</strong></div>';
        return;
    }

    const combinedTracks = [...(d.ym_tracks || []), ...(d.sc_tracks || []), ...(d.tracks || [])];
    let html = '';
    if (d.artists?.length) {
        html += `<div class="section-head" style="margin-top:0;"><h2 class="section-title">Артисты</h2></div>${renderArtistCardsHtml(d.artists)}`;
    }
    if (combinedTracks.length) {
        html += `<div class="section-head"><h2 class="section-title">Треки (ЯМ + SC + YTM)</h2></div>${renderTrackListHtml(combinedTracks)}`;
    }
    if (d.albums?.length) {
        html += `<div class="section-head"><h2 class="section-title">Альбомы</h2></div>${renderAlbumCardsHtml(d.albums)}`;
    }
    box.innerHTML = html || '<div class="empty-box"><strong>Ничего не найдено</strong>Попробуйте переключить вкладку Яндекс Музыка, SoundCloud или YouTube Music.</div>';
}

function renderArtistPageHtml(data) {
    const src = data.source || (String(data.id || '').startsWith('ym_') ? 'ym' : (String(data.id || '').startsWith('sc_') ? 'sc' : 'ytm'));
    const isYm = src === 'ym';
    const isSc = src === 'sc';
    const typeLabel = isYm ? 'Яндекс Музыка · 320 кбит/с' : (isSc ? 'SoundCloud · без токена' : 'YouTube Music');
    const secSuffix = isYm ? ' (ЯМ 320k)' : (isSc ? ' (SoundCloud)' : '');
    return `
        <div class="detail-hero">
            <img class="detail-cover round" src="${esc(data.cover || DEFAULT_COVER)}" alt="">
            <div class="detail-meta">
                <div class="detail-type ${isYm ? 'ym' : (isSc ? 'sc' : '')}">Исполнитель · ${typeLabel}</div>
                <h1 class="detail-title">${esc(data.name)}</h1>
                <div class="detail-sub">${esc(data.subscribers || '')}</div>
                <div class="detail-actions">
                    ${data.tracks?.length ? `<button class="btn-primary ${isYm ? 'ym' : (isSc ? 'sc' : '')}" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}
                    <button class="btn-ghost" style="border-color:rgba(255,204,0,0.45);color:var(--ym-accent);" onclick="launchWaveByArtist('${esc(data.name)}', '${esc(isYm ? data.id : '')}')">🌊 Моя волна по артисту</button>
                    ${(!isYm && state.ymEnabled) ? `<button class="btn-ghost" onclick="openArtistByName('${esc(data.name)}', 'ym')">⚡ Яндекс Музыка</button>` : ''}
                    ${!isSc ? `<button class="btn-ghost" onclick="openArtistByName('${esc(data.name)}', 'sc')">☁️ SoundCloud</button>` : ''}
                    ${(isYm || isSc) ? `<button class="btn-ghost" onclick="openArtistByName('${esc(data.name)}', 'ytm')">YouTube Music</button>` : ''}
                </div>
            </div>
        </div>
        <div class="section-head"><h2 class="section-title">Популярные треки${secSuffix}</h2></div>
        ${renderTrackListHtml(data.tracks || [])}
        ${data.albums?.length ? `<div class="section-head"><h2 class="section-title">Релизы и альбомы</h2></div>${renderAlbumCardsHtml(data.albums)}` : ''}
        ${data.similar_artists?.length ? `<div class="section-head"><h2 class="section-title">Похожие исполнители</h2></div>${renderArtistCardsHtml(data.similar_artists)}` : ''}
    `;
}

async function openArtistByName(name, prefer = 'ym') {
    state.view = 'artist';
    setActiveNav('');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/artist/resolve?name=${encodeURIComponent(name)}&prefer=${encodeURIComponent(prefer)}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        main.innerHTML = renderArtistPageHtml(data);
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка артиста</strong>${esc(e.message)}</div>`; }
}

async function openArtistView(artistId, artistName = '') {
    state.view = 'artist';
    setActiveNav('');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const params = new URLSearchParams();
        if (artistName) params.set('name', artistName);
        // Если карточка пришла с YTM (например, из глобального чарта), но подключена ЯМ —
        // сначала проверяем, есть ли этот же артист в Яндекс Музыке (320k)!
        if (!String(artistId).startsWith('ym_') && !String(artistId).startsWith('sc_') && state.ymEnabled && artistName) {
            params.set('prefer_ym', '1');
        }
        const qs = params.toString() ? `?${params.toString()}` : '';
        const res = await fetch(`/api/artist/${encodeURIComponent(artistId)}${qs}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        main.innerHTML = renderArtistPageHtml(data);
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка артиста</strong>${esc(e.message)}</div>`; }
}

async function openAlbumView(albumId) {
    state.view = 'album';
    setActiveNav('');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/album/${encodeURIComponent(albumId)}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        const isYm = data.source === 'ym' || String(data.id || '').startsWith('ym_');
        main.innerHTML = `
            <div class="detail-hero">
                <img class="detail-cover" src="${esc(data.cover || DEFAULT_COVER)}" alt="">
                <div class="detail-meta">
                    <div class="detail-type ${isYm ? 'ym' : ''}">Альбом · ${isYm ? 'Яндекс Музыка · 320 кбит/с' : 'YouTube Music'}</div>
                    <h1 class="detail-title">${esc(data.title)}</h1>
                    <div class="detail-sub">
                        <span class="tr-artist-link" onclick="openArtistFromTrack('${esc(data.artist_id || '')}', '${esc(data.artist)}')">${esc(data.artist)}</span>${data.year ? ' · ' + esc(data.year) : ''} · ${data.track_count} треков
                    </div>
                    <div class="detail-actions">
                        <button class="btn-primary ${isYm ? 'ym' : ''}" onclick="playFromCurrentView(0)">▶ Слушать</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(data.tracks || [])}
        `;
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка альбома</strong>${esc(e.message)}</div>`; }
}

function renderLibraryView() {
    const main = document.getElementById('main-content');
    const likes = state.library.likes || [];
    const pls = state.library.playlists || [];
    main.innerHTML = `
        <div class="section-head" style="margin-top:0;">
            <h1 class="section-title" style="font-size:26px;">Медиатека</h1>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button class="btn-primary" onclick="openCreatePlaylistModal()">+ Плейлист</button>
                <button class="btn-ghost" onclick="exportLibrary()">Экспорт</button>
                <button class="btn-ghost" onclick="document.getElementById('import-file').click()">Импорт</button>
            </div>
        </div>
        <div class="cards-grid">
            ${state.ymEnabled ? `
                <div class="media-card" onclick="openYmLikesView(true)">
                    <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#ffcc00,#ff7b00);display:flex;align-items:center;justify-content:center;color:#09090d;">
                        <svg width="52" height="52" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                    </div>
                    <div class="media-card-title">Любимые ЯМ</div>
                    <div class="media-card-sub">Яндекс Музыка</div>
                </div>
                <div class="media-card" onclick="openYmPlaylistsView()">
                    <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#252538,#121218);display:flex;align-items:center;justify-content:center;color:#ffcc00;">
                        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M3 7h18M3 12h14M3 17h10"/></svg>
                    </div>
                    <div class="media-card-title">Плейлисты ЯМ</div>
                    <div class="media-card-sub">Яндекс Музыка</div>
                </div>
            ` : ''}
            <div class="media-card" onclick="navigate('likes')">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#4f46e5,#1ed760);display:flex;align-items:center;justify-content:center;">
                    <svg width="52" height="52" viewBox="0 0 24 24" fill="#fff"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </div>
                <div class="media-card-title">Любимые Rift</div>
                <div class="media-card-sub">${likes.length} треков</div>
            </div>
            ${pls.map(p => `
                <div class="media-card" onclick="openPlaylistView(${p.id})">
                    <div class="media-card-img-wrap"><img class="media-card-img" src="${esc(p.cover || DEFAULT_COVER)}" loading="lazy" alt=""></div>
                    <div class="media-card-title">${esc(p.name)}</div>
                    <div class="media-card-sub">${p.track_count} треков</div>
                </div>
            `).join('')}
        </div>
        ${(state.library.history || []).length ? `<div class="section-head"><h2 class="section-title">История прослушивания</h2></div>${renderTrackListHtml(state.library.history)}` : ''}
    `;
}

function renderLikesView() {
    const main = document.getElementById('main-content');
    const likes = state.library.likes || [];
    main.innerHTML = `
        <div class="detail-hero">
            <div class="detail-cover likes-grad">
                <svg width="68" height="68" viewBox="0 0 24 24" fill="#fff"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
            </div>
            <div class="detail-meta">
                <div class="detail-type">Локальная коллекция</div>
                <h1 class="detail-title">Любимые Rift</h1>
                <div class="detail-sub">${likes.length} треков</div>
                <div class="detail-actions">${likes.length ? `<button class="btn-primary" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}</div>
            </div>
        </div>
        ${renderTrackListHtml(likes, { emptyText: 'Нажмите на сердце рядом с любым треком.' })}
    `;
}

async function openPlaylistView(playlistId) {
    state.view = 'playlist';
    state.activePlaylistId = playlistId;
    setActiveNav('library');
    renderSidebarPlaylists();
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/playlists/${playlistId}`);
        const pl = await res.json();
        if (pl.error) throw new Error(pl.error);
        main.innerHTML = `
            <div class="detail-hero">
                <img class="detail-cover" src="${esc(pl.cover || DEFAULT_COVER)}" alt="">
                <div class="detail-meta">
                    <div class="detail-type">Плейлист</div>
                    <h1 class="detail-title">${esc(pl.name)}</h1>
                    <div class="detail-sub">${esc(pl.description || '')}${pl.description ? ' · ' : ''}${pl.tracks.length} треков</div>
                    <div class="detail-actions">
                        ${pl.tracks.length ? `<button class="btn-primary" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}
                        <button class="btn-ghost danger" onclick="deletePlaylist(${pl.id})">Удалить</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(pl.tracks, { playlistId: pl.id, emptyText: 'Плейлист пока пуст.' })}
        `;
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка плейлиста</strong>${esc(e.message)}</div>`; }
}

function toggleDrawer(mode) { if (state.drawerMode === mode) closeDrawer(); else openDrawer(mode); }
function openDrawer(mode) {
    state.drawerMode = mode;
    document.getElementById('side-drawer').classList.add('open');
    document.getElementById('dtab-lyrics').classList.toggle('active', mode === 'lyrics');
    document.getElementById('dtab-queue').classList.toggle('active', mode === 'queue');
    document.getElementById('btn-lyrics').classList.toggle('active', mode === 'lyrics');
    document.getElementById('btn-queue').classList.toggle('active', mode === 'queue');
    if (mode === 'queue') renderQueueDrawer();
    else loadLyricsDrawer(getCurrentTrack());
}
function closeDrawer() {
    state.drawerMode = null;
    document.getElementById('side-drawer').classList.remove('open');
    document.getElementById('btn-lyrics').classList.remove('active');
    document.getElementById('btn-queue').classList.remove('active');
}

function renderQueueDrawer() {
    const body = document.getElementById('drawer-body');
    if (!state.queue.length) {
        body.innerHTML = '<div class="empty-box"><strong>Очередь пуста</strong>Включите трек или Волну.</div>';
        return;
    }
    body.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
            <span style="font-size:11.5px;color:var(--text-sub);">Авто +10 (после 5): <b>${state.autoplayWave ? 'Вкл' : 'Выкл'}</b> · прослушано ${state.playedSinceBatch}/5</span>
            <button class="mini-action-btn" style="flex:0 0 auto;" onclick="state.autoplayWave=!state.autoplayWave; renderQueueDrawer();">Перекл.</button>
        </div>
        ${state.queue.map((t, i) => `
            <div class="queue-item ${i === state.currentIndex ? 'current' : ''}" onclick="playIndex(${i})">
                <img src="${esc(t.cover || DEFAULT_COVER)}" alt="">
                <div class="queue-meta">
                    <div class="queue-title">${esc(t.title)}</div>
                    <div class="queue-artist">${esc(t.artist)}</div>
                </div>
            </div>
        `).join('')}
    `;
}

function updateLyricOffsetUi() {
    const el = document.getElementById('lrc-offset-val');
    if (el) el.textContent = `${state.lrcOffset > 0 ? '+' : ''}${state.lrcOffset.toFixed(1)}с`;
}

function loadSavedLyricOffset(trackId) {
    try {
        const map = JSON.parse(localStorage.getItem('rift_lrc_offsets') || '{}');
        state.lrcOffset = Number(map[trackId] || 0);
    } catch (e) { state.lrcOffset = 0; }
    updateLyricOffsetUi();
}

function nudgeLyricOffset(delta) {
    state.lrcOffset = Math.round((state.lrcOffset + delta) * 10) / 10;
    state.lrcOffset = Math.max(-25, Math.min(25, state.lrcOffset));
    updateLyricOffsetUi();
    const t = getCurrentTrack();
    if (t) {
        try {
            const map = JSON.parse(localStorage.getItem('rift_lrc_offsets') || '{}');
            map[t.id] = state.lrcOffset;
            localStorage.setItem('rift_lrc_offsets', JSON.stringify(map));
        } catch (e) {}
    }
    state.lrcActiveIdx = -2;
    syncKaraokeLyrics(audio.currentTime || 0);
}

function resetLyricOffset() {
    state.lrcOffset = 0;
    updateLyricOffsetUi();
    const t = getCurrentTrack();
    if (t) {
        try {
            const map = JSON.parse(localStorage.getItem('rift_lrc_offsets') || '{}');
            delete map[t.id];
            localStorage.setItem('rift_lrc_offsets', JSON.stringify(map));
        } catch (e) {}
    }
    state.lrcActiveIdx = -2;
    syncKaraokeLyrics(audio.currentTime || 0);
}

function scrollChildToCenter(container, el) {
    if (!container || !el) return;
    const cRect = container.getBoundingClientRect();
    const eRect = el.getBoundingClientRect();
    if (!cRect.height) return;
    const delta = (eRect.top + eRect.height / 2) - (cRect.top + cRect.height / 2);
    const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);
    const targetTop = Math.max(0, Math.min(maxScroll, container.scrollTop + delta));
    container.scrollTo({ top: targetTop, behavior: 'smooth' });
}

function syncKaraokeLyrics(curTime) {
    if (!state.lrcLines.length) return;
    if (state.drawerMode !== 'lyrics' && !state.stageOpen) return;

    const effTime = curTime - 0.12 + (state.lrcOffset || 0);
    let active = -1;
    for (let i = 0; i < state.lrcLines.length; i++) {
        if (effTime >= state.lrcLines[i].time) active = i;
        else break;
    }
    if (active === state.lrcActiveIdx) return;
    state.lrcActiveIdx = active;

    if (state.drawerMode === 'lyrics') {
        const drawerBody = document.getElementById('drawer-body');
        const nodes = document.querySelectorAll('#lrc-stage .lrc-line');
        nodes.forEach((el, idx) => {
            el.classList.remove('active', 'past');
            if (idx < active) el.classList.add('past');
            else if (idx === active) {
                el.classList.add('active');
                scrollChildToCenter(drawerBody, el);
            }
        });
    }

    if (state.stageOpen) {
        const stageCol = document.getElementById('stage-lyrics-col');
        const snodes = document.querySelectorAll('#stage-lyrics-col .ym-lrc-line');
        snodes.forEach((el, idx) => {
            el.classList.remove('active', 'past', 'future', 'next-up');
            if (idx < active) el.classList.add('past');
            else if (idx === active) {
                el.classList.add('active');
                scrollChildToCenter(stageCol, el);
            } else if (idx === active + 1) {
                el.classList.add('next-up');
            } else {
                el.classList.add('future');
            }
        });
    }
}

function seekToLyric(sec) {
    if (!audio.duration || isNaN(audio.duration)) return;
    audio.currentTime = Math.max(0, Math.min(audio.duration, sec));
    if (audio.paused) audio.play().catch(() => {});
    state.lrcActiveIdx = -2;
    syncKaraokeLyrics(audio.currentTime);
}

function renderStageLyricsView(track, data) {
    const col = document.getElementById('stage-lyrics-col');
    if (!col) return;
    col.classList.toggle('reveal-cue', state.lyricRevealMode);
    if (!track) {
        col.innerHTML = '<div class="empty-box" style="margin:auto;"><strong>Включите трек</strong>Текст будет появляться точно в момент вокала.</div>';
        return;
    }
    if (track.source === 'radio') {
        col.innerHTML = '<div class="empty-box" style="margin:auto;"><strong>Прямой эфир радио</strong><br>Для живых радиостанций текст недоступен.</div>';
        return;
    }
    if (!data || !data.found) {
        col.innerHTML = `<div class="empty-box" style="margin:auto;"><strong>Текст не найден</strong>Для «${esc(track.title)}» пока нет текста в LRCLIB и YTM.</div>`;
        return;
    }
    if (data.instrumental) {
        col.innerHTML = `<div class="empty-box" style="margin:auto;"><strong>Инструментальный трек</strong>В «${esc(track.title)}» нет вокала.</div>`;
        return;
    }
    if (data.synced && Array.isArray(data.lines) && data.lines.length) {
        col.innerHTML = data.lines.map((ln, idx) =>
            `<div class="ym-lrc-line future" data-idx="${idx}" onclick="seekToLyric(${ln.time})">${esc(ln.text)}</div>`
        ).join('') + `<div class="lyrics-src" style="padding:18px 16px;">${esc(data.source || 'LRCLIB · Sync')}</div>`;
        state.lrcActiveIdx = -2;
        syncKaraokeLyrics(audio.currentTime || 0);
        return;
    }
    col.innerHTML = `
        <div style="white-space:pre-wrap;font-size:21px;line-height:1.7;font-weight:700;color:rgba(245,247,250,0.88);padding:10px 16px;">${esc(data.lyrics)}</div>
        ${data.source ? `<div class="lyrics-src" style="padding:10px 16px;">${esc(data.source)}</div>` : ''}
    `;
}

async function loadLyricsDrawer(track) {
    const body = document.getElementById('drawer-body');
    const stageCol = document.getElementById('stage-lyrics-col');
    state.lrcLines = [];
    state.lrcActiveIdx = -1;
    state.lrcTrackId = track ? track.id : null;
    if (!track) {
        if (state.drawerMode === 'lyrics') body.innerHTML = '<div class="empty-box"><strong>Нет активного трека</strong></div>';
        renderStageLyricsView(null, null);
        return;
    }
    if (track.source === 'radio') {
        if (state.drawerMode === 'lyrics') body.innerHTML = '<div class="empty-box"><strong>Прямой эфир радио</strong>Для радиопотоков текст песни не отображается.</div>';
        renderStageLyricsView(track, null);
        return;
    }
    if (state.drawerMode === 'lyrics') body.innerHTML = renderSkeletons('tracks');
    if (state.stageOpen && stageCol) stageCol.innerHTML = renderSkeletons('tracks');
    try {
        const params = new URLSearchParams({
            title: track.title || '',
            artist: track.artist || '',
            album: track.album || '',
            duration: String(Math.round(audio.duration || track.duration || 0)),
            q: `${track.artist} ${track.title}`,
        });
        const res = await fetch(`/api/lyrics/${encodeURIComponent(track.id)}?${params.toString()}`);
        const data = await res.json();
        if (getCurrentTrack()?.id !== track.id) return;

        state.lrcIsEstimated = Boolean(data.estimated);
        state.lrcLoadedDuration = Math.round(audio.duration || track.duration || 0);
        loadSavedLyricOffset(track.id);
        if (data.synced && Array.isArray(data.lines) && data.lines.length) {
            state.lrcLines = data.lines;
        }
        const pill = document.getElementById('stage-source-pill');
        if (pill && data.source) {
            pill.textContent = `RIFT · ${data.source}`;
        }
        renderStageLyricsView(track, data);

        if (state.drawerMode === 'lyrics') {
            if (!data.found) {
                body.innerHTML = `<div class="empty-box"><strong>Текст не найден</strong>Для «${esc(track.title)}» текст отсутствует в LRCLIB и YTM.</div>`;
                return;
            }
            if (data.instrumental) {
                body.innerHTML = `<div class="empty-box"><strong>Инструментальный трек</strong>В «${esc(track.title)}» нет вокала.</div>`;
                return;
            }
            if (data.synced && Array.isArray(data.lines) && data.lines.length) {
                body.innerHTML = `
                    <div style="margin-bottom:10px;">
                        <div class="lrc-badge">♪ ${esc(data.source || 'LRCLIB · Sync')} · клик перематывает</div>
                        <div style="font-size:15px;font-weight:800;">${esc(track.title)}</div>
                        <div style="font-size:12.5px;color:var(--text-sub);">${esc(track.artist)}</div>
                    </div>
                    <div class="lrc-stage" id="lrc-stage">
                        ${data.lines.map((ln, idx) => `<div class="lrc-line" data-idx="${idx}" onclick="seekToLyric(${ln.time})">${esc(ln.text)}</div>`).join('')}
                    </div>
                `;
                state.lrcActiveIdx = -2;
                syncKaraokeLyrics(audio.currentTime || 0);
                return;
            }
            body.innerHTML = `
                <div style="margin-bottom:14px;">
                    <div style="font-size:15px;font-weight:800;">${esc(track.title)}</div>
                    <div style="font-size:12.5px;color:var(--text-sub);">${esc(track.artist)}</div>
                </div>
                <div class="lyrics-text">${esc(data.lyrics)}</div>
                ${data.source ? `<div class="lyrics-src">${esc(data.source)}</div>` : ''}
            `;
        }
    } catch (e) {
        if (state.drawerMode === 'lyrics') body.innerHTML = '<div class="empty-box"><strong>Не удалось загрузить текст</strong></div>';
        if (stageCol) stageCol.innerHTML = '<div class="empty-box" style="margin:auto;"><strong>Не удалось загрузить текст</strong></div>';
    }
}

function toggleYmStage() {
    if (state.stageOpen) closeYmStage();
    else openYmStage();
}

let _stageLrcTimer = null;

function startStageLyricSync() {
    if (_stageLrcTimer) return;
    _stageLrcTimer = setInterval(() => {
        if (!state.stageOpen) {
            clearInterval(_stageLrcTimer);
            _stageLrcTimer = null;
            return;
        }
        if (!document.hidden && !audio.paused) {
            syncKaraokeLyrics(audio.currentTime || 0);
        }
    }, 120);
}

function stopStageLyricSync() {
    if (_stageLrcTimer) {
        clearInterval(_stageLrcTimer);
        _stageLrcTimer = null;
    }
}

function openYmStage() {
    state.stageOpen = true;
    const stEl = document.getElementById('ym-stage');
    stEl.classList.add('open');
    stEl.scrollTop = 0;
    window.scrollTo(0, 0);
    document.getElementById('btn-stage')?.classList.add('active');
    const cur = getCurrentTrack();
    if (cur) {
        if (state.lrcTrackId !== cur.id) loadLyricsDrawer(cur);
        else {
            state.lrcActiveIdx = -2;
            syncKaraokeLyrics(audio.currentTime || 0);
        }
    }
    startStageLyricSync();
}

function closeYmStage() {
    state.stageOpen = false;
    document.getElementById('ym-stage').classList.remove('open');
    document.getElementById('btn-stage')?.classList.remove('active');
    stopStageLyricSync();
    applyEqToNodes();
}

function toggleLyricRevealMode() {
    state.lyricRevealMode = !state.lyricRevealMode;
    document.getElementById('stage-lyrics-col')?.classList.toggle('reveal-cue', state.lyricRevealMode);
    const btn = document.getElementById('btn-reveal-mode');
    if (btn) btn.textContent = state.lyricRevealMode ? 'В такт: ВКЛ' : 'Весь текст';
}

// ==============================================================================
// 10-BAND REAL-TIME WEB AUDIO EQUALIZER & LIVE SPECTRUM VISUALIZER
// ==============================================================================

const EQ_FREQS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const EQ_LABELS = ['32', '64', '125', '250', '500', '1K', '2K', '4K', '8K', '16K'];
const EQ_PRESETS = {
    flat:   { name: 'Flat',         gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0], preamp: 0 },
    bass:   { name: 'Bass Boost',   gains: [7, 6, 4.5, 2, 0, -0.5, 0, 1, 1.5, 2], preamp: -1.5 },
    phonk:  { name: 'Phonk / Trap', gains: [8, 7, 5, 1.5, -1.5, -1, 1.5, 3, 4, 3.5], preamp: -2 },
    club:   { name: 'Club / EDM',   gains: [5.5, 4.5, 2, 0, -1, 1, 2.5, 4, 5, 4.5], preamp: -1 },
    rock:   { name: 'Rock',         gains: [4.5, 3, 1.5, -1, -1.5, 0.5, 2.5, 4, 4.5, 3.5], preamp: -1 },
    vocal:  { name: 'Vocal',        gains: [-2, -1.5, 0, 2, 4, 4.5, 3.5, 1.5, 0, -1], preamp: 0 },
    pop:    { name: 'Pop',          gains: [-1, 1.5, 3, 3.5, 2, 0, -1, 1.5, 2.5, 2.5], preamp: 0 },
    night:  { name: 'Ночной',       gains: [-3, -2, 0, 1, 1.5, 1, 0, -1.5, -2.5, -3], preamp: 0 },
};

const eqState = {
    enabled: true,
    preset: 'flat',
    preamp: 0,
    gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    ctx: null,
    src: null,
    preampNode: null,
    filters: [],
    analyser: null,
    vizRaf: null,
};

try {
    const savedEq = JSON.parse(localStorage.getItem('rift_eq_v6') || 'null');
    if (savedEq && Array.isArray(savedEq.gains) && savedEq.gains.length === 10) {
        eqState.enabled = savedEq.enabled !== false;
        eqState.preset = savedEq.preset || 'custom';
        eqState.preamp = Number(savedEq.preamp || 0);
        eqState.gains = savedEq.gains.map(Number);
    }
} catch (e) {}

function saveEqConfig() {
    try {
        localStorage.setItem('rift_eq_v6', JSON.stringify({
            enabled: eqState.enabled,
            preset: eqState.preset,
            preamp: eqState.preamp,
            gains: eqState.gains,
        }));
    } catch (e) {}
}

function isEqNonFlat() {
    return eqState.enabled && (Math.abs(eqState.preamp) > 0.05 || eqState.gains.some(g => Math.abs(g) > 0.05));
}

function ensureEqAudioGraph(forceCreate = false) {
    try {
        // Не создаём AudioContext и 10 DSP-фильтров впустую, если эквалайзер в нуле (экономит 5-10% ЦП!)
        if (!eqState.ctx && !forceCreate && !isEqNonFlat()) {
            document.getElementById('btn-eq')?.classList.remove('eq-active');
            return;
        }
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return;
        if (!eqState.ctx) {
            eqState.ctx = new AC();
            eqState.src = eqState.ctx.createMediaElementSource(audio);
            eqState.preampNode = eqState.ctx.createGain();
            eqState.filters = EQ_FREQS.map((freq, idx) => {
                const f = eqState.ctx.createBiquadFilter();
                f.type = idx === 0 ? 'lowshelf' : (idx === EQ_FREQS.length - 1 ? 'highshelf' : 'peaking');
                f.frequency.value = freq;
                f.Q.value = 1.15;
                f.gain.value = 0;
                return f;
            });
            eqState.analyser = eqState.ctx.createAnalyser();
            eqState.analyser.fftSize = 64;
            eqState.analyser.smoothingTimeConstant = 0.8;
            eqState.wiredDsp = false;
            eqState.src.connect(eqState.ctx.destination);
            applyEqToNodes();
        }
        if (eqState.ctx.state === 'suspended') {
            eqState.ctx.resume().catch(() => {});
        }
    } catch (e) {}
}

function rewireEqGraph(needDsp, needAnalyser) {
    if (!eqState.ctx || !eqState.src) return;
    if (eqState.wiredDsp === needDsp && eqState.wiredAnalyser === needAnalyser) return;
    try {
        eqState.src.disconnect();
        eqState.preampNode.disconnect();
        eqState.filters.forEach(f => f.disconnect());
        eqState.analyser.disconnect();
    } catch (e) {}

    let node = eqState.src;
    if (needDsp) {
        node.connect(eqState.preampNode);
        node = eqState.preampNode;
        for (const f of eqState.filters) {
            node.connect(f);
            node = f;
        }
    }
    if (needAnalyser) {
        node.connect(eqState.analyser);
        node = eqState.analyser;
    }
    node.connect(eqState.ctx.destination);
    eqState.wiredDsp = needDsp;
    eqState.wiredAnalyser = needAnalyser;
}

function applyEqToNodes() {
    const active = isEqNonFlat();
    document.getElementById('btn-eq')?.classList.toggle('eq-active', active);
    if (!eqState.ctx || !eqState.preampNode) return;
    const eqOpen = document.getElementById('modal-eq')?.classList.contains('open');
    rewireEqGraph(active, Boolean(eqOpen));
    const linPreamp = active ? Math.pow(10, eqState.preamp / 20) : 1.0;
    eqState.preampNode.gain.setTargetAtTime(linPreamp, eqState.ctx.currentTime, 0.02);
    eqState.filters.forEach((f, idx) => {
        f.gain.setTargetAtTime(active ? eqState.gains[idx] : 0, eqState.ctx.currentTime, 0.02);
    });
}

function buildEqUi() {
    const presetsBox = document.getElementById('eq-presets');
    const grid = document.getElementById('eq-bands-grid');
    if (!presetsBox || !grid) return;

    presetsBox.innerHTML = Object.entries(EQ_PRESETS).map(([key, p]) => `
        <button class="eq-preset-btn ${eqState.preset === key ? 'active' : ''}" onclick="applyEqPreset('${key}')">${esc(p.name)}</button>
    `).join('');

    grid.innerHTML = EQ_LABELS.map((lbl, idx) => `
        <div class="eq-band">
            <div class="eq-db tabular" id="eq-db-${idx}">${eqState.gains[idx] > 0 ? '+' : ''}${eqState.gains[idx]}</div>
            <div class="eq-slider-wrap">
                <input class="eq-slider" id="eq-sl-${idx}" type="range" min="-12" max="12" step="0.5" value="${eqState.gains[idx]}" oninput="setEqBand(${idx}, this.value)">
            </div>
            <div class="eq-freq">${lbl}</div>
        </div>
    `).join('');

    const toggleBtn = document.getElementById('btn-eq-toggle');
    if (toggleBtn) toggleBtn.textContent = eqState.enabled ? 'EQ: ВКЛ' : 'EQ: ВЫКЛ';
    const preSl = document.getElementById('eq-preamp-slider');
    const preVal = document.getElementById('eq-preamp-val');
    if (preSl) preSl.value = eqState.preamp;
    if (preVal) preVal.textContent = `${eqState.preamp > 0 ? '+' : ''}${eqState.preamp} dB`;
}

function openEqModal() {
    ensureEqAudioGraph(true);
    buildEqUi();
    document.getElementById('modal-eq').classList.add('open');
    applyEqToNodes();
    startVisualizerLoop();
}

function toggleEqEnabled() {
    eqState.enabled = !eqState.enabled;
    ensureEqAudioGraph(true);
    applyEqToNodes();
    saveEqConfig();
    buildEqUi();
}

function setEqBand(idx, val) {
    eqState.gains[idx] = parseFloat(val);
    eqState.preset = 'custom';
    const lbl = document.getElementById(`eq-db-${idx}`);
    if (lbl) lbl.textContent = `${eqState.gains[idx] > 0 ? '+' : ''}${eqState.gains[idx]}`;
    document.querySelectorAll('.eq-preset-btn').forEach(b => b.classList.remove('active'));
    ensureEqAudioGraph(true);
    applyEqToNodes();
    saveEqConfig();
}

function setEqPreamp(val) {
    eqState.preamp = parseFloat(val);
    const lbl = document.getElementById('eq-preamp-val');
    if (lbl) lbl.textContent = `${eqState.preamp > 0 ? '+' : ''}${eqState.preamp} dB`;
    ensureEqAudioGraph(true);
    applyEqToNodes();
    saveEqConfig();
}

function applyEqPreset(key) {
    const p = EQ_PRESETS[key];
    if (!p) return;
    eqState.preset = key;
    eqState.gains = [...p.gains];
    eqState.preamp = p.preamp;
    eqState.enabled = true;
    ensureEqAudioGraph(isEqNonFlat());
    applyEqToNodes();
    saveEqConfig();
    buildEqUi();
    toast(`Эквалайзер: ${p.name}`);
}

let _vizTimer = null;
let _vizBins = null;

function stopVisualizerLoop() {
    if (_vizTimer) {
        clearInterval(_vizTimer);
        _vizTimer = null;
    }
    if (eqState.ctx && !isEqNonFlat()) {
        rewireEqGraph(false, false);
    }
}

function startVisualizerLoop() {
    if (_vizTimer) return;
    const eqCanvas = document.getElementById('eq-viz');
    const eqCtx = eqCanvas ? eqCanvas.getContext('2d') : null;
    if (!eqCtx || !eqCanvas) return;

    const eqGradOled = (() => {
        const g = eqCtx.createLinearGradient(0, 0, 0, eqCanvas.height);
        g.addColorStop(0, '#00f5d4'); g.addColorStop(0.55, '#6366f1'); g.addColorStop(1, '#d946ef');
        return g;
    })();
    const darkMonoFill = 'rgba(220, 224, 234, 0.72)';

    _vizTimer = setInterval(() => {
        const eqOpen = document.getElementById('modal-eq')?.classList.contains('open');
        if (document.hidden || !eqOpen) {
            if (!eqOpen) stopVisualizerLoop();
            return;
        }
        const w = eqCanvas.width, h = eqCanvas.height;
        eqCtx.clearRect(0, 0, w, h);
        eqCtx.fillStyle = currentThemeId === 'dark' ? darkMonoFill : eqGradOled;
        const count = 28;
        const barW = (w / count) - 3;
        if (eqState.analyser && eqState.wiredAnalyser && !audio.paused) {
            if (!_vizBins || _vizBins.length !== eqState.analyser.frequencyBinCount) {
                _vizBins = new Uint8Array(eqState.analyser.frequencyBinCount);
            }
            eqState.analyser.getByteFrequencyData(_vizBins);
            for (let i = 0; i < count; i++) {
                const raw = (_vizBins[i % _vizBins.length] || 0) / 255;
                const bh = Math.max(3, raw * (h - 6));
                eqCtx.fillRect(i * (barW + 3) + 1, h - bh, barW, bh);
            }
        } else {
            for (let i = 0; i < count; i++) {
                eqCtx.fillRect(i * (barW + 3) + 1, h - 3, barW, 3);
            }
        }
    }, 55);
}

// ==============================================================================
// IN-APP SETTINGS MODAL (TOKENS WITHOUT EDITING TXT FILES)
// ==============================================================================

function renderDiscordRpcStatusText(d) {
    const stEl = document.getElementById('set-rpc-st');
    if (!stEl || !d) return;
    if (!d.enabled) {
        stEl.textContent = 'Выключено';
        stEl.style.color = 'var(--text-sub)';
    } else if (d.connected) {
        stEl.textContent = 'Подключено к Discord ✓ (обновляется в реальном времени)';
        stEl.style.color = 'var(--accent)';
    } else if (d.error) {
        stEl.textContent = d.error;
        stEl.style.color = '#fb7185';
    } else {
        stEl.textContent = 'Ожидание подключения к Discord...';
        stEl.style.color = 'var(--ym-accent)';
    }
}

async function openSettingsModal() {
    const el = document.getElementById('set-ym-input');
    if (el) el.value = '';
    document.getElementById('modal-settings').classList.add('open');
    try {
        const [rTok, rRpc] = await Promise.all([
            fetch('/api/settings/tokens'),
            fetch('/api/settings/discord'),
        ]);
        const st = await rTok.json();
        document.getElementById('set-ym-st').textContent = st.ym_set ? '· подключён ✓' : '· не задан';
        const rpc = await rRpc.json();
        const chk = document.getElementById('set-rpc-enabled');
        const cid = document.getElementById('set-rpc-cid');
        const dm = document.getElementById('set-rpc-mode');
        if (chk) chk.checked = Boolean(rpc.enabled);
        if (cid) cid.value = rpc.client_id || '';
        if (dm) dm.value = rpc.display_mode || 'app';
        renderDiscordRpcStatusText(rpc);
    } catch (e) {}
}

async function saveSettingsTokens() {
    const ymVal = (document.getElementById('set-ym-input')?.value || '').trim();
    const rpcEnabled = Boolean(document.getElementById('set-rpc-enabled')?.checked);
    const rpcCid = (document.getElementById('set-rpc-cid')?.value || '').trim();
    const rpcMode = document.getElementById('set-rpc-mode')?.value || 'app';

    if (rpcEnabled && !rpcCid.replace(/\D+/g, '')) {
        toast('Для Discord RPC вставьте Application ID (только цифры)', true);
        return;
    }

    try {
        const rpcRes = await fetch('/api/settings/discord', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: rpcEnabled, client_id: rpcCid, display_mode: rpcMode }),
        });
        const rpcData = await rpcRes.json();
        renderDiscordRpcStatusText(rpcData);

        if (ymVal) {
            const res = await fetch('/api/settings/tokens', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ym_token: ymVal }),
            });
            const data = await res.json();
            if (data.ok) {
                state.ymLanding = null;
                state.tasteMixDirty = true;
                await checkYmStatus();
                if (state.view === 'home') renderHomeView();
            }
        }

        closeModal('modal-settings');
        if (rpcEnabled) {
            toast(rpcData.connected ? 'Discord RPC подключён ✓' : (rpcData.error || 'Discord RPC сохранён — подключится при запуске Discord'));
        } else {
            toast(ymVal ? 'Настройки и токен ЯМ сохранены ✓' : 'Настройки сохранены ✓');
        }
    } catch (e) {
        toast('Не удалось сохранить настройки', true);
    }
}

function openFullscreenPlayer() { document.getElementById('fs-player').classList.add('open'); }
function closeFullscreenPlayer() { document.getElementById('fs-player').classList.remove('open'); }

(() => {
    const zone = document.getElementById('fs-swipe-zone');
    let sx = 0, sy = 0;
    zone.addEventListener('touchstart', (e) => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, { passive: true });
    zone.addEventListener('touchend', (e) => {
        const dx = e.changedTouches[0].clientX - sx;
        const dy = e.changedTouches[0].clientY - sy;
        if (Math.abs(dy) > 75 && dy > Math.abs(dx)) closeFullscreenPlayer();
        else if (Math.abs(dx) > 65 && Math.abs(dx) > Math.abs(dy)) { if (dx < 0) nextTrack(); else prevTrack(); }
    }, { passive: true });
})();


// ==============================================================================
// THEME SYSTEM — ПРЯМОЙ ТУМБЛЕР (OLED / ТЁМНАЯ МИНИМАЛИЗМ)
// ==============================================================================

const RIFT_THEMES = [
    { id: 'oled', label: 'OLED',   cls: 'theme-oled' },
    { id: 'dark', label: 'Тёмная', cls: 'theme-dark' },
];
let currentThemeId = localStorage.getItem('rift_theme_v6') === 'dark' ? 'dark' : 'oled';

function applyTheme(themeId, notifyDesktop = true) {
    const found = themeId === 'dark' ? RIFT_THEMES[1] : RIFT_THEMES[0];
    currentThemeId = found.id;
    document.body.classList.remove('theme-oled', 'theme-dark', 'theme-midnight', 'theme-light');
    document.body.classList.add(found.cls);
    document.getElementById('theme-opt-oled')?.classList.toggle('active', found.id === 'oled');
    document.getElementById('theme-opt-dark')?.classList.toggle('active', found.id === 'dark');
    try { localStorage.setItem('rift_theme_v6', found.id); } catch (e) {}
    if (notifyDesktop) {
        fetch('/api/desktop/theme', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ theme: found.id }),
        }).catch(() => {});
    }
}

audio.addEventListener('play', () => ensureEqAudioGraph());

// ==============================================================================
// DESKTOP FRAMELESS WINDOW CONTROLS (ZERO WHITE TITLEBAR)
// ==============================================================================

const isFramelessDesktop = new URLSearchParams(window.location.search).get('desktop') === '1';
if (isFramelessDesktop) {
    document.body.classList.add('is-desktop');
}
window.addEventListener('pywebviewready', () => {
    document.body.classList.add('is-desktop');
});

function desktopWinAction(action) {
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[action] === 'function') {
        try {
            window.pywebview.api[action]();
            return;
        } catch (e) {}
    }
    fetch(`/api/desktop/window/${encodeURIComponent(action)}`, { method: 'POST' }).catch(() => {});
}


// ==============================================================================
// PC DYNAMIC ISLAND SYNC BRIDGE (EVENT-DRIVEN LONG-POLLING -> ~0% IDLE CPU)
// ==============================================================================

let _lastIslandPush = 0;

function pushPlayerStateToIsland(force = false) {
    const now = Date.now();
    // В обычном воспроизведении отправляем не чаще раза в 5 сек (островок сам тикает локально!)
    if (!force && now - _lastIslandPush < 5000) return;
    _lastIslandPush = now;
    const t = getCurrentTrack();
    const payload = {
        id: t ? t.id : '',
        title: t ? t.title : 'Портал Rift готов',
        artist: t ? t.artist : 'Выберите трек или Волну',
        album: t ? (t.album || '') : '',
        cover: t ? (t.cover || '') : '',
        source: t ? t.source : 'ytm',
        playing: !audio.paused && Boolean(audio.src),
        current_time: Number(audio.currentTime || 0),
        duration: Number(audio.duration || t?.duration || 0),
        liked: Boolean(t && state.likedSet.has(t.id)),
        disliked: Boolean(t && state.dislikedSet.has(t.id)),
        rgb: state.dynamicRgb || '0, 245, 212',
        volume: Number(audio.volume ?? 0.9),
        muted: Boolean(audio.muted),
        theme: currentThemeId || 'oled',
    };
    fetch('/api/player/state', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    }).catch(() => {});
}

async function runIslandCommandLoop() {
    // Event-driven long-polling: спит на сервере до 12 сек без единого лишнего запроса, но срабатывает мгновенно!
    while (true) {
        try {
            const res = await fetch('/api/player/commands?wait=12');
            if (!res.ok) { await new Promise(r => setTimeout(r, 2000)); continue; }
            const data = await res.json();
            for (const item of data.commands || []) {
                if (item.cmd === 'toggle') togglePlay();
                else if (item.cmd === 'next') nextTrack();
                else if (item.cmd === 'prev') prevTrack();
                else if (item.cmd === 'like') toggleCurrentLike();
                else if (item.cmd === 'dislike') toggleCurrentDislike();
                else if (item.cmd === 'mute') toggleMute();
                else if (item.cmd === 'volume' && item.value != null) {
                    const v = Math.max(0, Math.min(1, Number(item.value)));
                    audio.muted = v === 0;
                    audio.volume = v;
                    if (v > 0) state.lastVolume = v;
                    volSlider.value = v;
                    syncVolumeIcon();
                    pushPlayerStateToIsland(true);
                }
                else if (item.cmd === 'seek' && item.value != null && audio.duration) {
                    audio.currentTime = Math.max(0, Math.min(audio.duration, Number(item.value)));
                    paintWaveform(audio.currentTime / audio.duration);
                    pushPlayerStateToIsland(true);
                }
            }
        } catch (e) {
            await new Promise(r => setTimeout(r, 2000));
        }
    }
}

async function toggleDesktopIsland() {
    try {
        const res = await fetch('/api/desktop/island/toggle', { method: 'POST' });
        const data = await res.json();
        if (!data.ok) {
            toast(data.error || 'Островок работает в ПК-приложении Rift', true);
            return;
        }
        const btn = document.getElementById('btn-island-toggle');
        if (btn) btn.classList.toggle('island-on', Boolean(data.visible));
        toast(data.visible ? 'Островок включён наверху экрана' : 'Островок скрыт');
    } catch (e) {
        toast('Островок доступен при запуске через Rift_Desktop.bat / Rift.exe', true);
    }
}

document.addEventListener('visibilitychange', () => {
    document.body.classList.toggle('tab-hidden', document.hidden);
});

audio.addEventListener('playing', () => pushPlayerStateToIsland(true));
audio.addEventListener('pause', () => pushPlayerStateToIsland(true));
audio.addEventListener('seeked', () => pushPlayerStateToIsland(true));
audio.addEventListener('loadedmetadata', () => {
    pushPlayerStateToIsland(true);
    const cur = getCurrentTrack();
    if (cur && state.lrcIsEstimated && audio.duration && Math.abs(audio.duration - state.lrcLoadedDuration) > 6) {
        loadLyricsDrawer(cur);
    }
});
runIslandCommandLoop();

applyTheme(currentThemeId, true);

(async function init() {
    await Promise.all([checkYmStatus(), fetchLibrary()]);
    renderHomeView();
})();
</script>
</body>
</html>"""



ISLAND_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Rift Island</title>
<style>
:root { --dyn: 0, 245, 212; }
* {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
    user-select: none;
    -webkit-user-select: none;
    -webkit-user-drag: none;
    outline: none !important;
    -webkit-tap-highlight-color: transparent;
}
html, body {
    width: 100%;
    height: 100%;
    overflow: hidden;
    background: #05060b;
    color: #f8fafc;
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
    -webkit-font-smoothing: antialiased;
}
.island {
    position: relative;
    width: 100%;
    height: 100%;
    background:
        radial-gradient(circle at 14% 20%, rgba(var(--dyn), 0.22), transparent 56%),
        #05060b;
    border: 1.5px solid rgba(var(--dyn), 0.56);
    border-radius: 30px;
    padding: 10px 18px 10px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 4px;
    cursor: grab;
    overflow: hidden;
}
.island.dragging { cursor: grabbing; }
body.compact .island {
    border-radius: 26px;
    padding: 6px 16px;
    justify-content: center;
    gap: 0;
}
.top-row {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
}
.cover {
    width: 34px;
    height: 34px;
    border-radius: 10px;
    object-fit: cover;
    background: #141624;
    border: 1px solid rgba(255,255,255,0.12);
    flex-shrink: 0;
    pointer-events: none;
}
body.compact .cover {
    width: 30px;
    height: 30px;
    border-radius: 9px;
}
.meta {
    flex: 1;
    min-width: 0;
    pointer-events: none;
}
.title {
    font-size: 13px;
    font-weight: 800;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    line-height: 1.2;
}
body.compact .title { font-size: 12.5px; }
.artist {
    font-size: 11px;
    color: rgba(248,250,252,0.62);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    margin-top: 1px;
}
.right-mini {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
}
.eq {
    display: flex;
    align-items: flex-end;
    gap: 2.5px;
    height: 14px;
    pointer-events: none;
}
.eq span {
    width: 3px;
    height: 12px;
    border-radius: 2px;
    background: rgb(var(--dyn));
    animation: eqB 0.65s ease-in-out infinite alternate;
    animation-play-state: paused;
    transform-origin: bottom;
}
body.playing .eq span { animation-play-state: running; }
.eq span:nth-child(2) { height: 14px; animation-delay: 0.16s; }
.eq span:nth-child(3) { height: 8px; animation-delay: 0.32s; }
.eq span:nth-child(4) { height: 11px; animation-delay: 0.48s; }
@keyframes eqB { from { transform: scaleY(0.24); } to { transform: scaleY(1); } }

.mini-btn {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    border: none;
    background: rgba(255,255,255,0.08);
    color: rgba(248,250,252,0.78);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
}
.mini-btn:hover { background: rgba(255,255,255,0.18); color: #fff; }

.extra {
    display: flex;
    flex-direction: column;
    gap: 4px;
}
body.compact .extra { display: none; }

.prog-wrap {
    display: flex;
    align-items: center;
    gap: 8px;
}
.t-lbl {
    font-size: 10px;
    color: rgba(248,250,252,0.58);
    font-variant-numeric: tabular-nums;
    min-width: 28px;
    pointer-events: none;
}
.t-lbl.r { text-align: right; }
.prog-hit {
    flex: 1;
    height: 12px;
    display: flex;
    align-items: center;
    cursor: pointer;
}
.prog-track {
    width: 100%;
    height: 4px;
    border-radius: 99px;
    background: rgba(255,255,255,0.16);
    overflow: hidden;
}
.prog-fill {
    height: 100%;
    width: 0%;
    border-radius: 99px;
    background: linear-gradient(90deg, rgb(var(--dyn)), #ffffff);
}
.ctrls {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 12px;
}
.cbtn {
    width: 26px;
    height: 26px;
    border-radius: 50%;
    border: none;
    background: transparent;
    color: rgba(248,250,252,0.82);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
}
.cbtn:hover { background: rgba(255,255,255,0.13); color: #fff; }
.cbtn.play {
    width: 30px;
    height: 30px;
    background: #ffffff;
    color: #05060b;
}
.cbtn.play:hover { background: rgb(var(--dyn)); color: #05060b; }
.cbtn.liked { color: #1ed760; }
.cbtn.disliked { color: #fb7185; }

.vol-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 0 8px;
}
.vol-btn {
    width: 20px;
    height: 20px;
    border-radius: 50%;
    border: none;
    background: transparent;
    color: rgba(248,250,252,0.75);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    flex-shrink: 0;
}
.vol-btn:hover { color: #fff; background: rgba(255,255,255,0.12); }
.vol-btn.muted { color: #fb7185; }
.vol-hit {
    flex: 1;
    height: 16px;
    display: flex;
    align-items: center;
    cursor: pointer;
    touch-action: none;
}
.vol-track {
    position: relative;
    width: 100%;
    height: 4px;
    border-radius: 99px;
    background: rgba(255,255,255,0.18);
}
.vol-fill {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    width: 90%;
    border-radius: 99px;
    background: rgb(var(--dyn));
}
.vol-knob {
    position: absolute;
    top: 50%;
    left: 90%;
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: #ffffff;
    transform: translate(-50%, -50%);
    box-shadow: 0 0 6px rgba(var(--dyn), 0.7);
}
.vol-pct {
    font-size: 10px;
    color: rgba(248,250,252,0.58);
    font-variant-numeric: tabular-nums;
    min-width: 28px;
    text-align: right;
    pointer-events: none;
}

/* Тёмная тема Островка — глубокий тёмный минимализм (OLED остаётся с неоном и динамическим цветом) */
html.theme-dark, body.theme-dark {
    background: #050507;
    color: #e6e8ee;
}
body.theme-dark .island {
    background: #050507;
    border: 1px solid rgba(255, 255, 255, 0.09);
}
body.theme-dark .cover {
    background: #0d0d12;
    border-color: rgba(255, 255, 255, 0.07);
}
body.theme-dark .artist,
body.theme-dark .t-lbl,
body.theme-dark .vol-pct {
    color: #7e8494;
}
body.theme-dark .eq span {
    background: #cfd4df;
}
body.theme-dark .mini-btn {
    background: rgba(255, 255, 255, 0.055);
    color: #8f95a6;
}
body.theme-dark .mini-btn:hover {
    background: rgba(255, 255, 255, 0.13);
    color: #ffffff;
}
body.theme-dark .prog-track,
body.theme-dark .vol-track {
    background: rgba(255, 255, 255, 0.1);
}
body.theme-dark .prog-fill,
body.theme-dark .vol-fill {
    background: #cfd4df;
}
body.theme-dark .vol-knob {
    background: #e6e8ee;
    box-shadow: none;
}
body.theme-dark .cbtn {
    color: rgba(230, 232, 238, 0.72);
}
body.theme-dark .cbtn:hover {
    background: rgba(255, 255, 255, 0.09);
    color: #ffffff;
}
body.theme-dark .cbtn.play {
    background: #e6e8ee;
    color: #050507;
}
body.theme-dark .cbtn.play:hover {
    background: #ffffff;
    color: #050507;
}
body.theme-dark .cbtn.liked {
    color: #ffffff;
}
body.theme-dark .cbtn.disliked {
    color: #c97886;
}
body.theme-dark .vol-btn {
    color: #8f95a6;
}
body.theme-dark .vol-btn:hover {
    background: rgba(255, 255, 255, 0.09);
    color: #ffffff;
}
body.theme-dark .vol-btn.muted {
    color: #c97886;
}
</style>
</head>
<body oncontextmenu="return false;" ondragstart="return false;">
<div class="island" id="island">
    <div class="top-row">
        <img id="cov" class="cover" src="" alt="" draggable="false">
        <div class="meta">
            <div id="tit" class="title">Rift</div>
            <div id="art" class="artist">Ожидание музыки...</div>
        </div>
        <div class="right-mini">
            <button id="b-mode" class="mini-btn" title="Свернуть / развернуть островок" onclick="toggleCompact(event)">
                <svg id="i-chev" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="18 15 12 9 6 15"/></svg>
            </button>
        </div>
    </div>
    <div class="extra">
        <div class="prog-wrap">
            <span id="tc" class="t-lbl">0:00</span>
            <div class="prog-hit" id="prog-hit">
                <div class="prog-track"><div id="pfill" class="prog-fill"></div></div>
            </div>
            <span id="tt" class="t-lbl r">0:00</span>
        </div>
        <div class="ctrls">
            <button id="b-dis" class="cbtn" title="Дизлайк и пропустить" onclick="sendCmd('dislike')">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>
            </button>
            <button class="cbtn" title="Предыдущий" onclick="sendCmd('prev')">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>
            </button>
            <button class="cbtn play" title="Старт / Пауза" onclick="sendCmd('toggle')">
                <svg id="i-pl" width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
                <svg id="i-ps" width="14" height="14" viewBox="0 0 24 24" fill="currentColor" style="display:none"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>
            </button>
            <button class="cbtn" title="Следующий" onclick="sendCmd('next')">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
            </button>
            <button id="b-lik" class="cbtn" title="Лайк" onclick="sendCmd('like')">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
            </button>
        </div>
        <div class="vol-row" id="vol-row">
            <button id="b-mute" class="vol-btn" title="Вкл / выкл звук" onclick="sendCmd('mute')">
                <svg id="v-on" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
                <svg id="v-off" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" style="display:none"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>
            </button>
            <div class="vol-hit" id="vol-hit">
                <div class="vol-track">
                    <div id="vfill" class="vol-fill"></div>
                    <div id="vknob" class="vol-knob"></div>
                </div>
            </div>
            <span id="vol-pct" class="vol-pct">90%</span>
        </div>
    </div>
</div>
<script>
const DEF_COV_OLED = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='80' height='80'%3E%3Crect width='80' height='80' rx='18' fill='%230d1020'/%3E%3Cpolygon points='30,22 56,40 30,58' fill='%2300f5d4'/%3E%3C/svg%3E";
const DEF_COV_DARK = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='80' height='80'%3E%3Crect width='80' height='80' rx='18' fill='%23101016'/%3E%3Cpolygon points='30,22 56,40 30,58' fill='%23cfd4df'/%3E%3C/svg%3E";
let isDarkTheme = false;
document.getElementById('cov').src = DEF_COV_OLED;

const CSS_FULL_W = 356, CSS_FULL_H = 148, CSS_FULL_R = 30;
const CSS_COMP_W = 288, CSS_COMP_H = 52,  CSS_COMP_R = 26;

let curDur = 0;
let curTime = 0;
let isPlaying = false;
let isRadio = false;
let lastVer = -1;
let isCompact = false;
let curVol = 0.9;
let isMuted = false;
let volDragging = false;

function fmt(s){ if(!s||isNaN(s)||!isFinite(s)) return '0:00'; const m=Math.floor(s/60), ss=Math.floor(s%60).toString().padStart(2,'0'); return `${m}:${ss}`; }

function syncPhysicalSize(){
    const dpr = Number(window.devicePixelRatio || 1);
    const w = isCompact ? CSS_COMP_W : CSS_FULL_W;
    const h = isCompact ? CSS_COMP_H : CSS_FULL_H;
    const r = isCompact ? CSS_COMP_R : CSS_FULL_R;
    try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.sync_size) {
            window.pywebview.api.sync_size(w, h, r, dpr);
        }
    } catch (e) {}
}

window.addEventListener('pywebviewready', () => {
    syncPhysicalSize();
    setTimeout(syncPhysicalSize, 250);
});
setTimeout(syncPhysicalSize, 350);

const islandEl = document.getElementById('island');
islandEl.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target.closest('button') || e.target.closest('#prog-hit') || e.target.closest('#vol-row')) return;
    e.preventDefault();
    islandEl.classList.add('dragging');
    try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.start_drag) {
            window.pywebview.api.start_drag();
        }
    } catch (err) {}
    setTimeout(() => islandEl.classList.remove('dragging'), 200);
});

islandEl.addEventListener('wheel', (e) => {
    e.preventDefault();
    const step = e.deltaY < 0 ? 0.05 : -0.05;
    const base = isMuted ? 0 : curVol;
    const nv = Math.max(0, Math.min(1, Math.round((base + step) * 100) / 100));
    curVol = nv;
    isMuted = nv === 0;
    renderVolUi();
    sendCmd('volume', nv);
}, { passive: false });

function toggleCompact(e){
    if(e) e.stopPropagation();
    isCompact = !isCompact;
    document.body.classList.toggle('compact', isCompact);
    const ch = document.getElementById('i-chev');
    if(ch) ch.innerHTML = isCompact
        ? '<polyline points="6 9 12 15 18 9"/>'
        : '<polyline points="18 15 12 9 6 15"/>';
    syncPhysicalSize();
}

function sendCmd(cmd, value){
    const body = value !== undefined ? {cmd, value} : {cmd};
    fetch('/api/player/command', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)}).catch(()=>{});
}

document.getElementById('prog-hit').addEventListener('click', (e) => {
    e.stopPropagation();
    if(!curDur) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const r = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    sendCmd('seek', r * curDur);
});

// Кастомный плавный ползунок звука — идеально работает даже без активации окна (WS_EX_NOACTIVATE)!
const volHit = document.getElementById('vol-hit');
let _volSendTimer = null;

function renderVolUi(){
    const pct = isMuted ? 0 : Math.round(curVol * 100);
    document.getElementById('vfill').style.width = pct + '%';
    document.getElementById('vknob').style.left = pct + '%';
    document.getElementById('vol-pct').textContent = pct + '%';
    document.getElementById('v-on').style.display = pct === 0 ? 'none' : 'block';
    document.getElementById('v-off').style.display = pct === 0 ? 'block' : 'none';
    document.getElementById('b-mute').classList.toggle('muted', pct === 0);
}

function applyVolFromEvent(e){
    const rect = volHit.getBoundingClientRect();
    const r = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    curVol = Math.round(r * 100) / 100;
    isMuted = curVol === 0;
    renderVolUi();
    clearTimeout(_volSendTimer);
    _volSendTimer = setTimeout(() => sendCmd('volume', curVol), 35);
}

volHit.addEventListener('pointerdown', (e) => {
    e.stopPropagation();
    volDragging = true;
    volHit.setPointerCapture?.(e.pointerId);
    applyVolFromEvent(e);
});
volHit.addEventListener('pointermove', (e) => {
    if (!volDragging) return;
    e.stopPropagation();
    applyVolFromEvent(e);
});
volHit.addEventListener('pointerup', () => { volDragging = false; });
volHit.addEventListener('pointercancel', () => { volDragging = false; });
window.addEventListener('pointerup', () => { volDragging = false; });

function renderTimeUi(){
    document.getElementById('tc').textContent = isRadio ? 'LIVE' : fmt(curTime);
    document.getElementById('tt').textContent = isRadio ? '∞' : fmt(curDur);
    const pct = isRadio ? 100 : (curDur > 0 ? Math.min(100, (curTime / curDur) * 100) : 0);
    document.getElementById('pfill').style.width = pct.toFixed(2) + '%';
}

function applySnap(st){
    lastVer = Number(st.ver || 0);
    isDarkTheme = st.theme === 'dark';
    document.documentElement.classList.toggle('theme-dark', isDarkTheme);
    document.body.classList.toggle('theme-dark', isDarkTheme);
    document.getElementById('tit').textContent = st.title || 'Rift';
    document.getElementById('art').textContent = st.artist || 'Ожидание музыки...';
    const defCov = isDarkTheme ? DEF_COV_DARK : DEF_COV_OLED;
    const c = st.cover || defCov;
    const covEl = document.getElementById('cov');
    if(covEl.dataset.src !== c){ covEl.src = c; covEl.dataset.src = c; }
    if(st.rgb) document.documentElement.style.setProperty('--dyn', st.rgb);
    isPlaying = Boolean(st.playing);
    isRadio = st.source === 'radio';
    document.body.classList.toggle('playing', isPlaying);
    document.getElementById('i-pl').style.display = isPlaying ? 'none' : 'block';
    document.getElementById('i-ps').style.display = isPlaying ? 'block' : 'none';
    curDur = Number(st.duration || 0);
    curTime = Number(st.current_time || 0);
    renderTimeUi();
    if(st.volume !== undefined && !volDragging){
        curVol = Number(st.volume);
        isMuted = Boolean(st.muted);
        renderVolUi();
    }
    const bl = document.getElementById('b-lik');
    bl.classList.toggle('liked', Boolean(st.liked));
    bl.querySelector('svg').setAttribute('fill', st.liked ? 'currentColor' : 'none');
    document.getElementById('b-dis').classList.toggle('disliked', Boolean(st.disliked));
}

async function stateLongPollLoop(){
    while(true){
        try {
            const url = lastVer < 0 ? '/api/player/state' : `/api/player/state?since=${lastVer}&wait=12`;
            const res = await fetch(url);
            if(res.ok) applySnap(await res.json());
            else await new Promise(r => setTimeout(r, 1500));
        } catch(e){
            await new Promise(r => setTimeout(r, 1500));
        }
    }
}

setInterval(() => {
    if(isPlaying && !isRadio && curDur > 0 && !isCompact){
        curTime = Math.min(curDur, curTime + 1);
        renderTimeUi();
    }
}, 1000);
renderVolUi();
stateLongPollLoop();
</script>
</body>
</html>"""


@app.route("/island")
def island_page():
    return Response(ISLAND_HTML, mimetype="text/html", headers={"Cache-Control": "no-store"})


@app.route("/")
def index():
    return Response(HTML_PAGE, mimetype="text/html", headers={"Cache-Control": "no-store"})


init_db()

def run_server(host: str = "127.0.0.1", port: int = 8000) -> None:
    try:
        from waitress import serve

        print(f"Rift v6 (Waitress WSGI): http://{host}:{port}", flush=True)
        serve(app, host=host, port=port, threads=8, channel_timeout=60, _quiet=True)
    except ImportError:
        print(f"Rift v6 (Flask): http://{host}:{port}", flush=True)
        app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    host = os.environ.get("HOST", "0.0.0.0")
    run_server(host=host, port=port)
