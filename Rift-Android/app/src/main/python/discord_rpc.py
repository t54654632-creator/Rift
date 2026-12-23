"""Встроенный клиент Discord Rich Presence через локальный IPC-канал (без сторонних библиотек)."""

from __future__ import annotations

import atexit
import json
import os
import re
import socket
import struct
import sys
import threading
import time
import uuid

import config
from logger import get_logger

log = get_logger("discord_rpc")


class DiscordRPCManager:
    """Нативный клиент Discord IPC (\\\\.\\pipe\\discord-ipc-0..9 / Unix socket)."""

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
        self.display_mode = "app"
        if config.IS_ANDROID:
            self._running = False
            self._thread = None
            return

        self._load_config()

        self._thread = threading.Thread(
            target=self._worker_loop, name="rift-discord-rpc", daemon=True
        )
        self._thread.start()

    def _load_config(self) -> None:
        if not os.path.exists(self.config_path):
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            self.enabled = bool(d.get("enabled", False))
            self.client_id = re.sub(r"\D+", "", str(d.get("client_id") or ""))
            dm = str(d.get("display_mode") or "app").strip().lower()
            self.display_mode = dm if dm in ("app", "artist", "track") else "app"
            log.info(
                "Конфиг Discord RPC загружен (enabled=%s, mode=%s)",
                self.enabled, self.display_mode,
            )
        except Exception as exc:
            log.warning("Не удалось прочитать %s: %s", self.config_path, exc)

    def _save_config(self) -> None:
        try:
            config.atomic_write_json(
                self.config_path,
                {
                    "enabled": self.enabled,
                    "client_id": self.client_id,
                    "display_mode": self.display_mode,
                },
            )
        except Exception:
            log.exception("Не удалось сохранить конфиг Discord RPC в %s", self.config_path)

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
        log.info("Настройки Discord RPC обновлены (enabled=%s, mode=%s)", self.enabled, self.display_mode)
        return self.get_status()

    def notify(self, snap: dict) -> None:
        with self._lock:
            self._latest_snap = dict(snap)
            if self.enabled and self.client_id:
                self._wake.set()

    def shutdown(self) -> None:
        if not self._running:
            return
        self._running = False
        self._wake.set()
        try:
            if self._connected:
                self._send_clear()
                log.info("Статус Discord RPC очищен при завершении.")
        except Exception as exc:
            log.debug("Очистка статуса Discord RPC при выходе: %s", exc)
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
            except OSError as exc:
                log.debug("Закрытие IPC-пайпа Discord: %s", exc)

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
            chunk = (
                self._pipe.recv(size - len(buf))
                if self._is_socket
                else self._pipe.read(size - len(buf))
            )
            if not chunk:
                raise EOFError("Discord IPC disconnected")
            buf.extend(chunk)
        return bytes(buf)

    def _send_frame(self, opcode: int, payload: dict) -> dict | None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        header = struct.pack("<II", opcode, len(raw))
        self._write_exact(header + raw)
        resp_hdr = self._read_exact(8)
        _op, length = struct.unpack("<II", resp_hdr)
        if 0 < length <= 65536:
            body = self._read_exact(length)
            try:
                return json.loads(body.decode("utf-8", errors="ignore"))
            except ValueError:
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
                    sock_path = (
                        os.path.join(base, sub, f"discord-ipc-{i}")
                        if sub
                        else os.path.join(base, f"discord-ipc-{i}")
                    )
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
                        except OSError:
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
                log.warning("Discord RPC отклонил handshake: %s", msg)
                return False
            self._connected = True
            self._connected_client_id = cid
            with self._lock:
                self._last_error = ""
            log.info("Discord RPC подключён (client_id=%s)", cid)
            return True
        except Exception as exc:
            self._close_pipe()
            with self._lock:
                self._last_error = f"Ошибка Discord IPC: {exc}"
            log.warning("Ошибка handshake Discord IPC: %s", exc)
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
        s = str(text or "").strip() or fallback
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
        large_image = (
            cover if (cover.startswith(("http://", "https://")) and len(cover) <= 256) else "rift_logo"
        )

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
        sig = (
            "playing",
            str(snap.get("id")),
            title,
            artist,
            large_image,
            start_ts // 2,
            int(dur),
            display_mode,
        )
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
                    except Exception as exc:
                        log.debug("Очистка при выключении Discord RPC: %s", exc)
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
                log.warning("Потеряна связь с Discord IPC, переподключусь: %s", exc)
                self._close_pipe()
                with self._lock:
                    self._last_error = f"Переподключение к Discord ({exc})"


_discord_rpc = DiscordRPCManager(config.DISCORD_RPC_FILE)
atexit.register(_discord_rpc.shutdown)


def notify_discord_rpc(snap: dict) -> None:
    try:
        _discord_rpc.notify(snap)
    except Exception as exc:
        log.debug("notify_discord_rpc: %s", exc)


def shutdown_discord_rpc() -> None:
    try:
        _discord_rpc.shutdown()
    except Exception as exc:
        log.debug("shutdown_discord_rpc: %s", exc)


def get_discord_status() -> dict:
    return _discord_rpc.get_status()


def configure_discord(enabled=None, client_id=None, display_mode=None) -> dict:
    return _discord_rpc.configure(
        enabled=enabled, client_id=client_id, display_mode=display_mode
    )
