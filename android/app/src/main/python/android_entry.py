"""Точка входа встроенного Python-сервера Rift внутри Android APK (Chaquopy)."""

from __future__ import annotations

import os
import socket
import threading
import time
import urllib.request

_started_lock = threading.Lock()
_active_port: int = 0
_server_started: bool = False
_local_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _is_alive(port: int) -> bool:
    try:
        with _local_opener.open(f"http://127.0.0.1:{port}/api/health", timeout=0.6) as r:
            return r.status == 200
    except Exception:
        return False


def _pick_free_port(preferred: int = 8000) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                if _is_alive(port):
                    return port
    return preferred


def start_server(data_dir: str, preferred_port: int = 8000) -> int:
    """Настраивает Android-окружение, запускает Flask/Waitress на 127.0.0.1 и возвращает порт."""
    global _active_port, _server_started
    with _started_lock:
        os.environ["RIFT_PLATFORM"] = "android"
        os.environ["RIFT_DATA_DIR"] = str(data_dir)
        os.makedirs(data_dir, exist_ok=True)

        import db
        import rift  # noqa: E402 — импортируем строго после установки RIFT_DATA_DIR!

        # Гарантируем, что рабочие пулы живы даже после перезапуска сервиса в том же процессе
        db._search_pool.ensure_ready()
        db._prefetch_pool.ensure_ready()

        if _server_started and _active_port > 0 and _is_alive(_active_port):
            return _active_port

        port = _pick_free_port(int(preferred_port or 8000))
        if not _is_alive(port):
            t = threading.Thread(
                target=rift.run_server,
                kwargs={"host": "127.0.0.1", "port": port},
                name="rift-android-http",
                daemon=True,
            )
            t.start()

            deadline = time.time() + 18.0
            while time.time() < deadline:
                if _is_alive(port):
                    break
                time.sleep(0.15)

        _active_port = port
        _server_started = True
        return port


def send_command(cmd: str) -> bool:
    """Передаёт команду (toggle/next/prev/like/dislike) от Android MediaSession в WebView."""
    try:
        import rift

        with rift._cmd_cond:
            rift._player_cmd_queue.append({"cmd": str(cmd).strip().lower()})
            rift._cmd_cond.notify_all()
        return True
    except Exception:
        return False


def stop_server() -> None:
    """На Android сбрасываем WAL SQLite без убийства рабочих пулов (Waitress живёт пока жив процесс)."""
    try:
        import db

        db.close_db_cleanly()
    except Exception:
        pass
