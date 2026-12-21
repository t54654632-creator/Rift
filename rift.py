#!/usr/bin/env python3
"""
Rift v8.0 — Модульный музыкальный портал (ЯМ 320k + SoundCloud без токена + YTM + Discord RPC).
Фронтенд вынесен в web/templates и web/static, данные — в db.py, провайдеры — в providers/.
"""

from __future__ import annotations

import base64
import gc
import gzip
import hashlib
import html as _html
import json
import math
import os
import random
import re
import sys
import threading
import time
import urllib.parse
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    stream_with_context,
)

import config
from config import (
    ALLOWED_IMAGE_HOST_SUFFIXES,
    APP_DIR,
    APP_VERSION,
    AUDIO_PREFETCH_MAX_BYTES,
    BASE_DIR,
    DATA_CACHE_TTL,
    DATA_DIR,
    HTTP_SESSION,
    STREAM_CACHE_TTL,
    WEB_STATIC_DIR,
    CUSTOM_MEDIA_DIR,
    CUSTOM_THEME_FILE,
    IS_ANDROID,
    UI_SETTINGS_FILE,
    WEB_TEMPLATES_DIR,
    OFFLINE_COVERS_DIR,
    OFFLINE_DIR,
    WIFI_ACCOUNT_FILE,
    atomic_write_json,
)
from db import (
    _audio_prefetch_inflight,
    _cache_lock,
    _data_cache,
    _prefetch_pool,
    _search_pool,
    _stream_cache,
    cache_delete,
    cache_get,
    cache_set,
    close_db_cleanly,
    get_db,
    get_hls_track_lock,
    hls_cache_delete,
    hls_cache_get,
    hls_cache_set,
    init_db,
    row_to_track,
    save_tracks_bulk,
    shutdown_pools,
    upsert_track,
)
from discord_rpc import (
    configure_discord,
    get_discord_status,
    notify_discord_rpc,
    shutdown_discord_rpc,
)
from logger import get_logger, setup_logging
from lyrics import (
    build_estimated_sync_lines,
    clean_track_title_for_lrc,
    fetch_lrclib_lyrics,
    parse_track_metadata_for_lyrics,
    score_lyrics_candidate,
)
from providers import (
    LRC_LINE_RE,
    best_thumbnail,
    enforce_artist_variety,
    normalize_artist_key,
    parse_duration_seconds,
    parse_lrc_lines,
)
from providers.soundcloud import (
    extract_sc_stream_info,
    fetch_sc_artist_page,
    fetch_sc_related_tracks,
    resolve_sc_url,
    search_sc_artists,
    search_sc_tracks,
)
from providers.yandex import (
    _ym_playlist_cover_url,
    apply_ym_rotor_settings,
    fetch_ym_album_page,
    fetch_ym_artist_page,
    fetch_ym_station_batch,
    fetch_ym_synced_lyrics,
    get_ym_client,
    get_ym_error,
    load_ym_token_raw,
    normalize_ym_tracks,
    resolve_ym_artist_id_for_wave,
    resolve_ym_track_id_for_wave,
    save_ym_token,
    search_ym_albums,
    search_ym_all,
    search_ym_artists,
    search_ym_tracks,
)
from providers.youtube import (
    extract_stream_info,
    set_preferred_yt_profile,
    get_ytm,
    normalize_ytm_album,
    normalize_ytm_artist,
    normalize_ytm_track,
    resolve_ytm_seed_for_track,
)

setup_logging()
log = get_logger("server")

app = Flask(
    __name__,
    template_folder=WEB_TEMPLATES_DIR,
    static_folder=WEB_STATIC_DIR,
    static_url_path="/static",
)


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
            if ctype.startswith(
                ("application/json", "text/html", "text/css", "application/javascript")
            ):
                data = resp.get_data()
                if len(data) > 1024:
                    compressed = gzip.compress(data, compresslevel=5)
                    resp.set_data(compressed)
                    resp.headers["Content-Encoding"] = "gzip"
                    resp.headers["Content-Length"] = str(len(compressed))
                    resp.headers["Vary"] = "Accept-Encoding"
    except Exception as exc:
        log.debug("Ошибка gzip-сжатия ответа: %s", exc)
    return resp


# ==============================================================================
# DESKTOP HOOKS & LIVE ISLAND STATE BRIDGE
# ==============================================================================

_desktop_theme_hook = None
_desktop_window_hook = None
_desktop_island_hook = None

_island_lock = threading.Lock()
_state_cond = threading.Condition(_island_lock)
_cmd_cond = threading.Condition(_island_lock)
_island_visible_state = {"visible": True}
_player_state_version = 0
_player_live_state: dict = {
    "ver": 0,
    "id": "",
    "title": "Ничего не играет",
    "artist": "Включи трек или волну",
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
    "preset": "quality",
    "updated_at": 0.0,
}
_player_cmd_queue: deque = deque(maxlen=40)
_chatgpt_pending: dict = {}


def _chatgpt_loopback() -> bool:
    origin = request.headers.get("Origin")
    return (
        request.remote_addr == "127.0.0.1"
        and request.host.split(":", 1)[0] == "127.0.0.1"
        and (not origin or origin == f"http://{request.host}")
        and request.is_json
        and (request.content_length or 0) <= 128 * 1024
    )


@app.post("/api/chatgpt/request")
def api_chatgpt_request():
    """Send a bounded request to the active player and wait for its result."""
    if not _chatgpt_loopback():
        return jsonify(error="Local Rift connection required"), 403
    data = request.get_json(silent=True)
    allowed = {"status", "queue", "play", "pause", "next", "prev", "volume", "seek", "play_playlist", "queue_playlist", "play_queue_item", "list_playlists", "get_playlist", "create_playlist", "add_current_to_playlist"}
    if not isinstance(data, dict) or not isinstance(data.get("action"), str) or data["action"] not in allowed:
        return jsonify(error="Unsupported player action"), 400
    rid = uuid.uuid4().hex
    deadline = time.time() + 8
    with _cmd_cond:
        if len(_chatgpt_pending) >= 3 or len(_player_cmd_queue) >= 35:
            return jsonify(error="Rift is busy; try again"), 429
        _chatgpt_pending[rid] = None
        _player_cmd_queue.append({"cmd": "chatgpt", "value": {"id": rid, "deadline": deadline, **{k: data[k] for k in ("action", "value") if k in data}}})
        _cmd_cond.notify_all()
        _cmd_cond.wait_for(lambda: _chatgpt_pending.get(rid) is not None, timeout=8)
        result = _chatgpt_pending.pop(rid, None)
    if result is None:
        return jsonify(error="Player did not respond; check Rift before retrying"), 504
    return jsonify(result)


@app.post("/api/chatgpt/result")
def api_chatgpt_result():
    if not _chatgpt_loopback():
        return jsonify(error="Local Rift connection required"), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not isinstance(data.get("result"), dict):
        return jsonify(error="Invalid player result"), 400
    with _cmd_cond:
        if data["id"] not in _chatgpt_pending:
            return jsonify(error="Expired request"), 404
        _chatgpt_pending[data["id"]] = data["result"]
        _cmd_cond.notify_all()
    return jsonify(ok=True)


def set_desktop_theme_hook(cb) -> None:
    global _desktop_theme_hook
    _desktop_theme_hook = cb


def set_desktop_window_hook(cb) -> None:
    global _desktop_window_hook
    _desktop_window_hook = cb


def set_desktop_island_hook(cb) -> None:
    global _desktop_island_hook
    _desktop_island_hook = cb


def shutdown_backend() -> None:
    """Штатное завершение бэкенда: будит long-poll клиентов, гасит RPC, пулы и WAL SQLite."""
    log.info("Остановка бэкенда Rift v%s...", APP_VERSION)
    with _state_cond:
        _state_cond.notify_all()
    with _cmd_cond:
        _cmd_cond.notify_all()
    shutdown_discord_rpc()
    shutdown_pools()
    close_db_cleanly()


@app.route("/api/health")
def api_health():
    return jsonify({"ok": True, "version": APP_VERSION, "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}", "is_frozen": bool(getattr(sys, "frozen", False))})


@app.route("/api/desktop/island/<action>", methods=["POST", "GET"])
def api_desktop_island(action: str):
    act = action.strip().lower()
    if act == "status":
        return jsonify(
            {
                "ok": True,
                "visible": _island_visible_state["visible"],
                "supported": _desktop_island_hook is not None,
            }
        )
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
            log.exception("Ошибка управления Островком (%s)", act)
            return jsonify({"ok": False, "error": str(e)}), 500
    return (
        jsonify(
            {
                "ok": False,
                "error": "Запустите Rift как ПК-приложение (Rift_Desktop.bat / Rift.exe)",
            }
        ),
        404,
    )


@app.route("/api/player/state", methods=["GET", "POST"])
def api_player_state():
    global _player_state_version
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        with _state_cond:
            for k in (
                "id",
                "title",
                "artist",
                "album",
                "cover",
                "source",
                "playing",
                "current_time",
                "duration",
                "liked",
                "disliked",
                "rgb",
                "volume",
                "muted",
                "theme",
                "preset",
            ):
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
    if cmd not in (
        "toggle",
        "next",
        "prev",
        "like",
        "dislike",
        "focus",
        "seek",
        "volume",
        "mute",
    ):
        return jsonify({"ok": False}), 400
    if cmd == "focus" and _desktop_window_hook is not None:
        try:
            _desktop_window_hook("focus")
        except Exception as exc:
            log.debug("desktop focus hook error: %s", exc)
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
        except Exception as exc:
            log.debug("desktop theme hook error: %s", exc)
    _save_ui_settings(theme=theme)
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
            log.exception("Ошибка desktop window hook (%s)", act)
            return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": False, "error": "not running in desktop window"}), 404


# ==============================================================================
# SETTINGS ROUTES (ATOMIC CONFIG WRITES)
# ==============================================================================



_VALID_AUDIO_QUALITIES = ("auto", "128", "192", "320")
_net_diag_lock = threading.Lock()
_net_diag_events: deque[dict] = deque(maxlen=30)
_net_diag_stats = {"resumes": 0, "errors": 0, "hls_retries": 0}


def _normalize_audio_quality(val) -> str:
    s = str(val or "auto").strip().lower()
    return s if s in _VALID_AUDIO_QUALITIES else "auto"


def _record_net_diag(
    track_id: str,
    source: str,
    stage: str,
    reason: str,
    http_code: int = 0,
    recovered: bool = False,
) -> None:
    entry = {
        "ts": round(time.time(), 2),
        "time_str": time.strftime("%H:%M:%S"),
        "track_id": str(track_id or "")[:36],
        "source": str(source or "net"),
        "stage": str(stage or "stream"),
        "reason": str(reason or "")[:160],
        "http_code": int(http_code or 0),
        "recovered": bool(recovered),
    }
    with _net_diag_lock:
        _net_diag_events.appendleft(entry)
        if recovered:
            _net_diag_stats["resumes"] += 1
        elif stage == "hls_retry":
            _net_diag_stats["hls_retries"] += 1
        else:
            _net_diag_stats["errors"] += 1


def _load_ui_settings() -> dict:
    defaults = {"theme": "oled", "preset": "quality", "audio_quality": "auto"}
    try:
        if os.path.exists(config.UI_SETTINGS_FILE):
            with open(config.UI_SETTINGS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                t = str(raw.get("theme") or "oled").strip().lower()
                p = str(raw.get("preset") or "quality").strip().lower()
                defaults["theme"] = "dark" if t == "dark" else "oled"
                defaults["preset"] = "performance" if p == "performance" else "quality"
                defaults["audio_quality"] = _normalize_audio_quality(raw.get("audio_quality"))
    except Exception as exc:
        log.debug("Не удалось прочитать ui_settings.json: %s", exc)
    return defaults


def _save_ui_settings(
    theme: str | None = None,
    preset: str | None = None,
    audio_quality: str | None = None,
) -> dict:
    cur = _load_ui_settings()
    if theme is not None:
        cur["theme"] = "dark" if str(theme).strip().lower() == "dark" else "oled"
    if preset is not None:
        cur["preset"] = "performance" if str(preset).strip().lower() == "performance" else "quality"
    if audio_quality is not None:
        cur["audio_quality"] = _normalize_audio_quality(audio_quality)
    try:
        config.atomic_write_json(config.UI_SETTINGS_FILE, cur)
    except Exception as exc:
        log.warning("Не удалось сохранить ui_settings.json: %s", exc)
    return cur


@app.route("/api/settings/ui", methods=["GET", "POST"])
def api_settings_ui():
    global _player_state_version
    if request.method == "GET":
        return jsonify(_load_ui_settings())
    data = request.get_json(silent=True) or {}
    saved = _save_ui_settings(
        theme=data.get("theme"),
        preset=data.get("preset"),
        audio_quality=data.get("audio_quality"),
    )
    with _state_cond:
        changed = False
        if _player_live_state.get("theme") != saved["theme"]:
            _player_live_state["theme"] = saved["theme"]
            changed = True
        if _player_live_state.get("preset") != saved["preset"]:
            _player_live_state["preset"] = saved["preset"]
            changed = True
        if changed:
            _player_state_version += 1
            _player_live_state["ver"] = _player_state_version
            _state_cond.notify_all()
    if "theme" in data and _desktop_theme_hook is not None:
        try:
            _desktop_theme_hook(saved["theme"])
        except Exception as exc:
            log.debug("desktop theme hook error: %s", exc)
    return jsonify({"ok": True, **saved})


@app.route("/api/diagnostics/network", methods=["GET", "DELETE"])
def api_diagnostics_network():
    if request.method == "DELETE":
        with _net_diag_lock:
            _net_diag_events.clear()
            _net_diag_stats["resumes"] = 0
            _net_diag_stats["errors"] = 0
            _net_diag_stats["hls_retries"] = 0
        return jsonify({"ok": True})
    with _net_diag_lock:
        events = list(_net_diag_events)[:20]
        stats = dict(_net_diag_stats)
    ui = _load_ui_settings()
    return jsonify({
        "ok": True,
        "audio_quality": ui.get("audio_quality", "auto"),
        "stats": stats,
        "events": events,
        "ym_enabled": get_ym_client() is not None,
    })


@app.route("/api/settings/tokens", methods=["GET", "POST"])
def api_settings_tokens():
    if request.method == "GET":
        return jsonify({"ym_set": bool(load_ym_token_raw())})

    data = request.get_json(silent=True) or {}
    if "ym_token" in data and data["ym_token"] is not None:
        try:
            save_ym_token(str(data["ym_token"]))
        except Exception as exc:
            log.exception("Не удалось сохранить токен Яндекс Музыки")
            return jsonify({"ok": False, "error": str(exc)}), 500

    cache_delete(_data_cache, "taste_for_you")
    cache_delete(_data_cache, "ym_landing_v68")
    return jsonify({"ok": True})


@app.route("/api/settings/discord", methods=["GET", "POST"])
def api_settings_discord():
    if request.method == "GET":
        return jsonify(get_discord_status())
    data = request.get_json(silent=True) or {}
    configure_discord(
        enabled=data.get("enabled"),
        client_id=data.get("client_id"),
        display_mode=data.get("display_mode"),
    )
    with _state_cond:
        snap = dict(_player_live_state)
    notify_discord_rpc(snap)
    time.sleep(0.25)
    return jsonify({"ok": True, **get_discord_status()})


# ==============================================================================
# HLS ASSEMBLY, LYRICS & TASTE ENGINE
# ==============================================================================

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

    r = HTTP_SESSION.get(meta["url"], headers=req_headers, timeout=(4, 8))
    if r.status_code in (403, 410) and not force_refresh:
        cache_delete(_stream_cache, track_id)
        meta = _extract_stream_info_hq(track_id, force_refresh=True, source_url=source_url)
        req_headers = dict(meta.get("headers") or {})
        if "User-Agent" not in req_headers:
            req_headers["User-Agent"] = HTTP_SESSION.headers["User-Agent"]
        r = HTTP_SESSION.get(meta["url"], headers=req_headers, timeout=(4, 8))

    if r.status_code >= 400:
        raise RuntimeError(f"HLS-источник вернул HTTP {r.status_code}")

    init_url, segments = parse_m3u8_segments(r.text, meta["url"], req_headers)
    if not segments:
        raise RuntimeError("HLS-манифест не содержит аудиосегментов")
    return meta, init_url, segments


def _download_hls_segment_fast(url: str, seg_headers: dict, track_id: str = "") -> tuple[bytes, str]:
    """Быстрая загрузка одного HLS-сегмента (до 3 попыток с коротким таймаутом 4с/7с)."""
    last_err = None
    for attempt in range(3):
        try:
            resp = HTTP_SESSION.get(url, headers=seg_headers, timeout=(4, 7))
            if resp.status_code < 400:
                if attempt > 0 and track_id:
                    _record_net_diag(track_id, "sc", "hls_retry", f"Сегмент восстановлен с попытки {attempt + 1}", recovered=True)
                return resp.content, resp.headers.get("Content-Type", "")
            last_err = f"HTTP {resp.status_code}"
        except Exception as exc:
            last_err = str(exc)
        if attempt < 2:
            time.sleep(0.2 * (attempt + 1))
    raise RuntimeError(str(last_err or "segment error"))


def assemble_hls_audio(
    track_id: str, meta: dict, init_url: str | None, segments: list[str]
) -> tuple[bytes, str]:
    seg_headers = {"User-Agent": HTTP_SESSION.headers["User-Agent"]}
    urls = ([init_url] if init_url else []) + segments
    results: list[bytes | None] = [None] * len(urls)
    first_ctype = ""

    def _download(idx_url: tuple[int, str]) -> tuple[int, bytes, str]:
        idx, u = idx_url
        data, ct = _download_hls_segment_fast(u, seg_headers)
        return idx, data, ct

    with ThreadPoolExecutor(max_workers=6) as pool:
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

    # Живой фидбэк в Ротор Яндекс Музыки (чтобы Моя волна ЯМ адаптировалась прямо на лету!)
    if tid.startswith("ym_") and event_type in ("complete", "skip", "like", "dislike"):
        raw_ym_id = tid[3:].strip()
        if raw_ym_id:
            def _send_ym_rotor_fb():
                try:
                    c = get_ym_client()
                    if not c:
                        return
                    fb_type = {
                        "complete": "trackFinished",
                        "skip": "skip",
                        "like": "like",
                        "dislike": "dislike",
                    }.get(event_type)
                    if not fb_type:
                        return
                    if hasattr(c, "rotor_station_feedback"):
                        c.rotor_station_feedback(
                            station="user:onyourwave",
                            type_=fb_type,
                            track_id=raw_ym_id,
                            total_played_seconds=15.0 if event_type == "skip" else 180.0,
                        )
                except Exception as _exc:
                    log.debug("YM rotor feedback skipped: %s", _exc)
            try:
                _prefetch_pool.submit(_send_ym_rotor_fb)
            except Exception:
                pass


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

        neg_artist_rows = conn.execute(
            """
            SELECT artist_norm, SUM(score) AS total_score,
                   SUM(CASE WHEN event_type IN ('skip', 'dislike') THEN 1 ELSE 0 END) AS neg_cnt
            FROM taste_signals
            WHERE created_at > ?
            GROUP BY artist_norm
            HAVING total_score <= -3.0 OR neg_cnt >= 3
            """,
            (recent_cut,),
        ).fetchall()

        liked_id_rows = conn.execute("SELECT track_id FROM likes").fetchall()

    return {
        "top_artists": [
            {"norm": r["artist_norm"], "name": r["display"], "score": round(r["total_score"], 1)}
            for r in artist_rows
        ],
        "disliked_artists": {str(r["artist_norm"]) for r in neg_artist_rows if r["artist_norm"]},
        "liked_ids": {str(r["track_id"]) for r in liked_id_rows if r["track_id"]},
        "session_tracks": session_list,
        "seed_tracks": [dict(r) for r in seed_rows],
        "skipped_ids": {r["track_id"] for r in skipped_rows},
        "related_pairs": related_pairs,
    }




_wave_recent_lock = threading.Lock()
_wave_recent_ids: deque[str] = deque(maxlen=220)
_wave_recent_artists: deque[str] = deque(maxlen=45)
_CYRILLIC_RE = re.compile(r"[а-яё]", re.I)
_WAVE_TITLE_STRIP_RE = re.compile(
    r"\s*[\(\[](?:feat\.?|ft\.?|prod\.?|official|audio|video|lyrics?|sped\s*up|speed\s*up|"
    r"slowed|reverb|nightcore|remix|edit|live|remaster|explicit|clean)[^\)\]]*[\)\]]",
    re.I,
)


def _wave_track_fingerprint(artist: str, title: str) -> str:
    """Кросс-платформенный отпечаток трека (чтобы один и тот же трек не дублировался из ЯМ + YTM + SC)."""
    an = normalize_artist_key(artist or "")
    t = _WAVE_TITLE_STRIP_RE.sub("", str(title or "")).lower().replace("ё", "е")
    t = re.sub(r"\b(?:feat\.?|ft\.?)\s+.*$", "", t, flags=re.I)
    t = re.sub(r"[^a-zа-я0-9]+", "", t)
    return f"{an}:{t}" if (an or t) else ""


def _matches_language_filter(track: dict, language: str) -> bool:
    lang = str(language or "any").strip().lower()
    if lang in ("", "any", "all"):
        return True
    sample = f"{track.get('artist') or ''} {track.get('title') or ''}"
    has_cyr = bool(_CYRILLIC_RE.search(sample))
    if lang == "russian":
        return has_cyr
    if lang == "not-russian":
        return not has_cyr
    return True


def _get_recent_wave_and_history_ids(hist_limit: int = 35) -> set[str]:
    """Собирает ID недавно выданных в Волне и недавно прослушанных треков, чтобы не крутить одно и то же."""
    with _wave_recent_lock:
        recent = set(_wave_recent_ids)
    try:
        with get_db() as conn:
            rows = conn.execute(
                "SELECT track_id FROM history ORDER BY played_at DESC LIMIT ?",
                (hist_limit,),
            ).fetchall()
            for r in rows:
                if r["track_id"]:
                    recent.add(str(r["track_id"]))
    except Exception:
        pass
    return recent


def _get_recent_wave_artists() -> set[str]:
    with _wave_recent_lock:
        return set(_wave_recent_artists)


def _remember_wave_served(tracks: list[dict]) -> None:
    if not tracks:
        return
    with _wave_recent_lock:
        for t in tracks:
            tid = str(t.get("id") or "").strip()
            if tid:
                _wave_recent_ids.append(tid)
            an = normalize_artist_key(t.get("artist") or "")
            if an:
                _wave_recent_artists.append(an)


def _score_wave_candidate(
    t: dict,
    profile: dict,
    diversity: str = "default",
    mood_energy: str = "all",
    language: str = "any",
    recent_artists: set[str] | None = None,
) -> float:
    """Оценивает кандидата для Волны 2.0 с учётом вкуса, ко-оккуренса артистов, настроения, языка и кулдауна."""
    tid = str(t.get("id") or "")
    anorm = normalize_artist_key(t.get("artist") or "")
    affinity_map = {a["norm"]: float(a["score"]) for a in (profile.get("top_artists") or [])}
    liked_ids = profile.get("liked_ids") or set()
    disliked_artists = profile.get("disliked_artists") or set()

    # Ко-оккуренс-бонус (артисты, которых часто слушали в одной сессии с любимыми)
    pair_bonus = 0.0
    for pr in profile.get("related_pairs") or []:
        if pr.get("artist_a") == anorm or pr.get("artist_b") == anorm:
            pair_bonus = max(pair_bonus, min(10.0, float(pr.get("weight") or 1.0) * 1.4))

    score = 15.0 + pair_bonus + random.uniform(0.0, 5.5)

    # Жёсткий штраф за артистов, которых пользователь стабильно скипает/дизлайкает
    if anorm and anorm in disliked_artists:
        score -= 45.0

    # Кулдаун на артистов, которые только что играли в прошлой пачке Волны
    if recent_artists and anorm in recent_artists:
        score -= 10.5

    aff = affinity_map.get(anorm, 0.0)
    is_known = aff > 0.5 or tid in liked_ids

    if diversity == "discover":
        score += 14.0 if not is_known else -11.0
        if tid in liked_ids:
            score -= 18.0
    elif diversity == "favorite":
        score += min(24.0, aff * 2.2) + (16.0 if tid in liked_ids else 0.0)
    elif diversity == "popular":
        score += min(12.0, aff * 0.8) + (5.0 if t.get("source") == "ym" else 0.0)
    else:
        # Баланс: знакомые артисты + свежие открытия
        score += min(16.0, aff * 1.1) + (5.5 if not is_known else 0.0)

    # Приоритет качества потока (ЯМ 320k чуть выше при прочих равных)
    if t.get("source") == "ym":
        score += 4.0

    # Фильтр языка (особенно важен для YTM / SoundCloud)
    if not _matches_language_filter(t, language):
        score -= 36.0

    # Лёгкие эвристики настроения по метаданным трека (для не-ЯМ треков)
    ttl_low = str(t.get("title") or "").lower()
    dur = int(t.get("duration") or 0)
    if mood_energy == "active":
        if any(k in ttl_low for k in ("phonk", "remix", "sped", "club", "bass", "hard", "rave", "trap", "drill")):
            score += 6.0
        if any(k in ttl_low for k in ("acoustic", "lullaby", "ambient", "slowed", "piano")):
            score -= 7.0
    elif mood_energy == "calm":
        if any(k in ttl_low for k in ("chill", "lo-fi", "lofi", "ambient", "acoustic", "piano", "slowed", "night")):
            score += 7.0
        if any(k in ttl_low for k in ("phonk", "hardstyle", "metal", "drill", "scream")):
            score -= 8.0
    elif mood_energy == "sad":
        if any(k in ttl_low for k in ("sad", "cry", "alone", "pain", "груст", "боль", "тоск", "slowed", "acoustic")):
            score += 7.0
    elif mood_energy == "fun":
        if any(k in ttl_low for k in ("dance", "party", "summer", "pop", "disco", "funk", "vibe")):
            score += 6.0
    if dur > 540:  # Отсеиваем слишком длинные 10+ мин миксы/подкасты из Волны
        score -= 22.0

    return score


def _select_wave_flow(
    candidates: list[dict],
    profile: dict,
    limit: int,
    diversity: str = "default",
    mood_energy: str = "all",
    language: str = "any",
    max_per_artist: int = 1,
) -> list[dict]:
    """Отбирает треки с лучшим рейтингом и выстраивает плавный поток без дублей и подряд идущих артистов."""
    recent_artists = _get_recent_wave_artists()
    disliked_artists = profile.get("disliked_artists") or set()

    scored_items: list[tuple[float, dict]] = []
    seen_ids: set[str] = set()
    seen_fps: set[str] = set()

    for t in candidates or []:
        if not t or not t.get("id"):
            continue
        tid = str(t["id"])
        if tid in seen_ids:
            continue
        fp = _wave_track_fingerprint(t.get("artist") or "", t.get("title") or "")
        if fp and fp in seen_fps:
            continue
        seen_ids.add(tid)
        if fp:
            seen_fps.add(fp)
        sc = _score_wave_candidate(t, profile, diversity, mood_energy, language, recent_artists)
        scored_items.append((sc, t))

    scored_items.sort(key=lambda kv: kv[0], reverse=True)

    # Строгий проход: без disliked_artists и с лимитом на артиста
    selected: list[dict] = []
    artist_counts: dict[str, int] = {}
    overflow: list[dict] = []

    for sc, t in scored_items:
        an = normalize_artist_key(t.get("artist") or "")
        if an and an in disliked_artists:
            continue
        if an and artist_counts.get(an, 0) >= max_per_artist:
            overflow.append(t)
            continue
        if language in ("russian", "not-russian") and not _matches_language_filter(t, language):
            overflow.append(t)
            continue
        selected.append(t)
        if an:
            artist_counts[an] = artist_counts.get(an, 0) + 1
        if len(selected) >= limit:
            break

    # Мягкий добор из overflow, если строгий отбор дал меньше limit
    if len(selected) < limit:
        for t in overflow:
            an = normalize_artist_key(t.get("artist") or "")
            if an and artist_counts.get(an, 0) >= max(max_per_artist + 1, 2):
                continue
            selected.append(t)
            if an:
                artist_counts[an] = artist_counts.get(an, 0) + 1
            if len(selected) >= limit:
                break

    # Лёгкое перемешивание внутри верхнего/среднего эшелонов (топ-3 остаётся в начале, но не в одном порядке)
    if len(selected) > 4:
        head = selected[:4]
        tail = selected[4:]
        random.shuffle(head)
        random.shuffle(tail)
        selected = head + tail

    # Гарантируем, что два трека одного артиста не идут подряд
    for i in range(1, len(selected)):
        prev_a = normalize_artist_key(selected[i - 1].get("artist") or "")
        cur_a = normalize_artist_key(selected[i].get("artist") or "")
        if prev_a and prev_a == cur_a:
            for j in range(i + 1, len(selected)):
                if normalize_artist_key(selected[j].get("artist") or "") != prev_a:
                    selected[i], selected[j] = selected[j], selected[i]
                    break

    return selected[:limit]


def _mood_query_keywords(mood_energy: str, language: str) -> str:
    mood_map = {
        "active": "energetic upbeat hits",
        "calm": "chill calm atmospheric",
        "sad": "sad emotional melancholy",
        "fun": "dance party upbeat pop",
    }
    lang_map = {
        "russian": "русская музыка",
        "not-russian": "english global",
    }
    parts = [mood_map.get(mood_energy, ""), lang_map.get(language, "")]
    return " ".join(p for p in parts if p).strip()


def build_smart_recommendations(
    limit: int = 12,
    exclude_ids: set[str] | None = None,
    diversity: str = "default",
    mood_energy: str = "all",
    language: str = "any",
    force_fresh: bool = False,
) -> dict:
    profile = compute_taste_profile()
    recent_served = _get_recent_wave_and_history_ids(hist_limit=45 if force_fresh else 28)
    hard_excluded = set(profile["skipped_ids"])
    if exclude_ids:
        hard_excluded |= set(exclude_ids)
    excluded = hard_excluded | recent_served

    top_artists = profile["top_artists"]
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

    combined_pool: list[dict] = []
    seen_ids: set[str] = set(excluded)
    seen_fps: set[str] = set()

    def _add_candidate(t: dict) -> bool:
        if not t or not t.get("id"):
            return False
        tid = str(t["id"])
        if tid in seen_ids or tid in hard_excluded:
            return False
        fp = _wave_track_fingerprint(t.get("artist") or "", t.get("title") or "")
        if fp and fp in seen_fps:
            return False
        seen_ids.add(tid)
        if fp:
            seen_fps.add(fp)
        combined_pool.append(t)
        return True

    # 1. Яндекс Музыка: основная Моя волна + добор по случайным любимым трекам
    ym_client = get_ym_client()
    if ym_client is not None:
        ym_div = "discover" if (force_fresh and diversity == "default") else diversity
        ym_tracks = fetch_ym_station_batch(
            ym_client,
            station="user:onyourwave",
            limit=max(limit * 2, 22),
            excluded=excluded,
            diversity=ym_div,
            mood_energy=mood_energy,
            language=language,
            max_per_artist=1,
        )
        for t in ym_tracks:
            _add_candidate(t)

        # Всегда добавляем 1–2 свежих seed-ветки из лайков/истории, чтобы Волна шире дышала
        if len(combined_pool) < limit + 6:
            try:
                with get_db() as conn:
                    seed_rows = conn.execute(
                        """
                        SELECT id, title, artist, source FROM tracks
                        WHERE id IN (SELECT track_id FROM likes UNION SELECT track_id FROM history)
                          AND id NOT IN (SELECT track_id FROM dislikes)
                        ORDER BY RANDOM() LIMIT 4
                        """
                    ).fetchall()
                for sr in seed_rows:
                    if len(combined_pool) >= limit + 10:
                        break
                    ym_num = resolve_ym_track_id_for_wave(ym_client, sr["id"], sr["title"], sr["artist"])
                    if ym_num:
                        extra_ym = fetch_ym_station_batch(
                            ym_client,
                            station=f"track:{ym_num}",
                            limit=8,
                            excluded=seen_ids,
                            diversity="discover" if diversity != "favorite" else "default",
                            mood_energy=mood_energy,
                            language=language,
                            max_per_artist=1,
                        )
                        for t in extra_ym:
                            _add_candidate(t)
            except Exception as _exc:
                log.debug("Extra YM seed wave error: %s", _exc)

    # 2. Подмешиваем свежие треки из SoundCloud / YouTube Music по истории, лайкам и сессии
    seed_candidates = list(profile["session_tracks"][:4]) + list(profile["seed_tracks"][:6])
    random.shuffle(seed_candidates)
    seen_seed_ids: set[str] = set()
    chosen_seeds: list[dict] = []
    for s in seed_candidates:
        if s.get("source") not in ("ym", "ytm", "sc"):
            continue
        if s["track_id"] not in seen_seed_ids:
            seen_seed_ids.add(s["track_id"])
            chosen_seeds.append(s)
        if len(chosen_seeds) >= 3:
            break

    # SoundCloud related — подмешиваем похожие, если пользователь слушает SC
    for sd in chosen_seeds:
        if str(sd.get("track_id") or "").startswith("sc_"):
            try:
                sc_rel = fetch_sc_related_tracks(str(sd["track_id"])[3:], limit=8, excluded=seen_ids)
                for t in sc_rel:
                    _add_candidate(t)
            except Exception as _exc:
                log.debug("SC related mix error: %s", _exc)

    # YouTube Music Radio — добираем, если ЯМ нет или пул ещё меньше нужного
    if len(combined_pool) < limit + 4 and chosen_seeds:
        ytm = get_ytm()

        def _fetch_seed(seed_item: dict) -> list[dict]:
            out = []
            vid = resolve_ytm_seed_for_track(
                seed_item["track_id"], f"{seed_item['artist_display']} {seed_item['title']}"
            )
            if vid:
                try:
                    wp = ytm.get_watch_playlist(videoId=vid, limit=24, radio=True) or {}
                    for it in wp.get("tracks") or []:
                        t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                        if t:
                            out.append(t)
                except Exception as _exc:
                    log.debug("YTM seed radio error: %s", _exc)
            return out

        futures = [_search_pool.submit(_fetch_seed, sd) for sd in chosen_seeds]
        for fut in futures:
            try:
                for t in fut.result(timeout=10):
                    _add_candidate(t)
            except Exception as _exc:
                log.debug("YTM future error: %s", _exc)

    # Если выбран конкретный mood/language и пул всё ещё мал — точечный поисковый добор в YTM
    if len(combined_pool) < limit:
        mq = _mood_query_keywords(mood_energy, language)
        anchor_artist = vibe_names[0] if vibe_names else ""
        q_extra = f"{anchor_artist} {mq}".strip() or "new music hits mix"
        try:
            for it in get_ytm().search(q_extra, filter="songs", limit=18) or []:
                t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                if t:
                    _add_candidate(t)
        except Exception as _exc:
            log.debug("Wave mood search fallback error: %s", _exc)

    result_tracks = _select_wave_flow(
        combined_pool,
        profile=profile,
        limit=limit,
        diversity=diversity,
        mood_energy=mood_energy,
        language=language,
        max_per_artist=1,
    )

    # Мягкий фолбэк, если история маленькая и жёсткий фильтр отсёк всё
    if len(result_tracks) < max(4, limit // 2) and ym_client is not None:
        fallback_ym = fetch_ym_station_batch(
            ym_client,
            station="user:onyourwave",
            limit=limit,
            excluded=hard_excluded | {t["id"] for t in result_tracks},
            diversity="discover",
            mood_energy=mood_energy,
            language=language,
            max_per_artist=1,
        )
        result_tracks = _select_wave_flow(
            result_tracks + fallback_ym,
            profile=profile,
            limit=limit,
            diversity=diversity,
            mood_energy=mood_energy,
            language=language,
            max_per_artist=1,
        )

    save_tracks_bulk(result_tracks)
    _remember_wave_served(result_tracks)

    if not vibe_names:
        for t in result_tracks:
            nk = normalize_artist_key(t["artist"])
            if nk and nk not in vibe_seen:
                vibe_seen.add(nk)
                vibe_names.append(re.split(r",|&", t["artist"], maxsplit=1)[0].strip())
            if len(vibe_names) >= 4:
                break

    div_labels = {
        "discover": "Незнакомое",
        "favorite": "Любимое",
        "popular": "Популярное",
        "default": "Моя волна",
    }
    tag = div_labels.get(diversity, "Моя волна")
    reason = f"{tag}: {', '.join(vibe_names[:4])}" if vibe_names else tag
    return {
        "tracks": result_tracks,
        "vibe_artists": vibe_names,
        "reason": reason,
    }


# ==============================================================================
# API ROUTES (YANDEX MUSIC, CORE, STREAMING, LIBRARY)
# ==============================================================================

@app.route("/api/ym/status")
def api_ym_status():
    client = get_ym_client()
    if client is None:
        return jsonify({"enabled": False, "error": get_ym_error() or ""})
    login = ""
    try:
        acc = getattr(getattr(client, "me", None), "account", None)
        login = getattr(acc, "login", "") or getattr(acc, "display_name", "") or ""
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    return jsonify({"enabled": True, "account": login})


@app.route("/api/ym/wave")
def api_ym_wave():
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "error": get_ym_error() or "Яндекс Музыка не подключена"}), 503
    station = request.args.get("station", "user:onyourwave").strip() or "user:onyourwave"
    diversity = request.args.get("diversity", "default").strip() or "default"
    mood_energy = request.args.get("mood_energy", "all").strip() or "all"
    language = request.args.get("language", "any").strip() or "any"
    queue = request.args.get("queue", "").strip()
    if queue.startswith("ym_"):
        queue = queue[3:]
    limit = min(25, max(5, int(request.args.get("limit", 10))))
    exclude_raw = request.args.get("exclude", "").strip()
    profile = compute_taste_profile()
    excluded = (
        {x.strip() for x in exclude_raw.split(",") if x.strip()}
        | set(profile["skipped_ids"])
        | _get_recent_wave_and_history_ids(hist_limit=25)
    )
    try:
        raw_tracks = fetch_ym_station_batch(
            client,
            station=station,
            limit=min(30, max(limit * 2, 18)),
            excluded=excluded,
            queue=queue or None,
            diversity=diversity,
            mood_energy=mood_energy,
            language=language,
            max_per_artist=1,
        )
        tracks = _select_wave_flow(
            raw_tracks,
            profile=profile,
            limit=limit,
            diversity=diversity,
            mood_energy=mood_energy,
            language=language,
            max_per_artist=1,
        )
        # Если ЯМ вернула мало свежих треков — добираем умной кросс-платформенной волной
        if len(tracks) < max(5, limit - 2) and station == "user:onyourwave":
            extra = build_smart_recommendations(
                limit=limit - len(tracks),
                exclude_ids=excluded | {t["id"] for t in tracks},
                diversity=diversity,
                mood_energy=mood_energy,
                language=language,
                force_fresh=True,
            ).get("tracks") or []
            tracks = _select_wave_flow(
                tracks + extra,
                profile=profile,
                limit=limit,
                diversity=diversity,
                mood_energy=mood_energy,
                language=language,
                max_per_artist=1,
            )
        save_tracks_bulk(tracks)
        _remember_wave_served(tracks)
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
            if len(tracks) < max(5, limit // 2):
                pad_excl = set(excluded) | {t["id"] for t in tracks}
                pad = fetch_ym_station_batch(
                    client,
                    station="user:onyourwave",
                    limit=max(6, limit - len(tracks)),
                    excluded=pad_excl,
                    diversity=diversity,
                    mood_energy=mood_energy,
                    language=language,
                    max_per_artist=2,
                )
                tracks = (tracks + pad)[:limit]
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
            t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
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
            if len(tracks) < max(5, limit // 2):
                pad_excl = set(excluded) | {t["id"] for t in tracks}
                pad = fetch_ym_station_batch(
                    client,
                    station="user:onyourwave",
                    limit=max(6, limit - len(tracks)),
                    excluded=pad_excl,
                    diversity=diversity,
                    mood_energy=mood_energy,
                    language=language,
                    max_per_artist=2,
                )
                tracks = (tracks + pad)[:limit]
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
                t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                if t and t["id"] not in seen:
                    seen.add(t["id"])
                    collected.append(t)
        if len(collected) < limit:
            for it in ytm.search(f"{primary} similar artists mix", filter="songs", limit=18) or []:
                t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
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
        return jsonify({"tracks": [], "has_more": False, "error": get_ym_error() or "ЯМ не подключена"}), 503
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
        return jsonify({"playlists": [], "error": get_ym_error() or "ЯМ не подключена"}), 503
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
        return jsonify({"tracks": [], "has_more": False, "error": get_ym_error() or "ЯМ не подключена"}), 503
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



@app.route("/api/ym/playlist/<kind>/tracks", methods=["POST"])
def api_ym_playlist_add_track(kind: str):
    """Добавляет трек в выбранный плейлист Яндекс Музыки (при необходимости находит трек в ЯМ)."""
    client = get_ym_client()
    if client is None:
        return jsonify({"ok": False, "error": get_ym_error() or "Яндекс Музыка не подключена"}), 503
    data = request.get_json(silent=True) or {}
    track = data.get("track") or data
    tid = str(track.get("id") or "").strip()
    title = str(track.get("title") or "").strip()
    artist = str(track.get("artist") or "").strip()

    ym_tid = ""
    ym_aid = ""
    if tid.startswith("ym_"):
        raw = tid[3:]
        parts = raw.split(":")
        ym_tid = parts[0].strip()
        ym_aid = parts[1].strip() if len(parts) > 1 else ""
        if ym_tid and not ym_aid:
            try:
                objs = client.tracks([ym_tid]) or []
                if objs and getattr(objs[0], "albums", None):
                    ym_aid = str(objs[0].albums[0].id)
            except Exception as exc:
                log.debug("Не удалось получить album_id ЯМ для %s: %s", ym_tid, exc)
    else:
        q = f"{artist} {title}".strip()
        if q:
            hits = search_ym_tracks(q, limit=3)
            if hits:
                raw = hits[0]["id"][3:]
                parts = raw.split(":")
                ym_tid = parts[0].strip()
                ym_aid = parts[1].strip() if len(parts) > 1 else ""

    if not ym_tid or not ym_aid:
        return jsonify({"ok": False, "error": "Этот трек не найден в каталоге Яндекс Музыки — добавьте его в локальный плейлист Rift"}), 404

    try:
        pl = client.users_playlists(kind)
        if isinstance(pl, list):
            pl = pl[0]
        rev = int(getattr(pl, "revision", 1) or 1)
        client.users_playlists_insert_track(kind=kind, track_id=ym_tid, album_id=ym_aid, revision=rev)
        return jsonify({"ok": True, "added": True, "kind": kind, "title": getattr(pl, "title", "Плейлист ЯМ")})
    except Exception as e:
        log.warning("Ошибка добавления трека в плейлист ЯМ %s: %s", kind, e)
        return jsonify({"ok": False, "error": f"Не удалось добавить в плейлист ЯМ: {e}"}), 502


@app.route("/api/ym/chart")
def api_ym_chart():
    client = get_ym_client()
    if client is None:
        return jsonify({"tracks": [], "error": get_ym_error() or "Яндекс Музыка не подключена"}), 503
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
        return jsonify({"playlists": [], "chart": [], "error": get_ym_error() or "ЯМ не подключена"}), 503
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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)

    if not chart_tracks:
        try:
            ch = client.chart("russia")
            if ch and getattr(ch, "chart", None):
                chart_tracks = normalize_ym_tracks(getattr(ch.chart, "tracks", None) or [])[:25]
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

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
        return jsonify({"tracks": [], "error": get_ym_error() or "ЯМ не подключена"}), 503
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
        return jsonify({"tracks": [], "error": get_ym_error() or "ЯМ не подключена"}), 503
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




@app.route("/api/sources/status")
def api_sources_status():
    ym_ok = get_ym_client() is not None
    ym_acc = ""
    if ym_ok:
        try:
            acc = getattr(getattr(get_ym_client(), "me", None), "account", None)
            ym_acc = getattr(acc, "login", "") or getattr(acc, "display_name", "") or ""
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
    return jsonify({"ym": {"enabled": ym_ok, "account": ym_acc}, "sc": {"enabled": True}, "ytm": {"enabled": True}})


@app.route("/api/taste/signal", methods=["POST"])
def api_taste_signal():
    data = request.get_json(silent=True) or {}
    track = data.get("track") or {}
    if track.get("source") not in ("ym", "ytm", "sc", "free"):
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
        force_fresh=force,
    )
    if data.get("tracks"):
        cache_set(_data_cache, cache_key, data, 150)
    return jsonify(data)


@app.route("/api/home")
def api_home():
    cached = cache_get(_data_cache, "home_feed_v2")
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
                    t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)

    if len(trending_tracks) < 10:
        for fallback_q in ("top global hits", "phonk electronic mix", "new pop hits"):
            try:
                raw = ytm.search(fallback_q, filter="songs", limit=15) or []
                for it in raw:
                    t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)

    dedup = {}
    for t in trending_tracks:
        dedup.setdefault(t["id"], t)
    trending_tracks = list(dedup.values())[:24]
    _fill_missing_ytm_durations(trending_tracks, max_song_lookups=12)

    save_tracks_bulk(trending_tracks)
    payload = {
        "trending": trending_tracks,
        "artists": top_artists[:10],
        "albums": picks_albums[:10],
    }
    cache_set(_data_cache, "home_feed_v2", payload, DATA_CACHE_TTL)
    return jsonify(payload)




# ==============================================================================
# RESILIENT SOUNDCLOUD FALLBACK ENGINE (API-V2 + HYDRATION + YT-DLP)
# ==============================================================================

_sc_cid_lock = threading.Lock()
_sc_cid_cache: dict = {"id": "", "exp": 0.0}
_SC_UA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
    "Origin": "https://soundcloud.com",
    "Referer": "https://soundcloud.com/",
}


def _sc_get_fresh_client_id(force: bool = False) -> str:
    now = time.time()
    with _sc_cid_lock:
        if not force and _sc_cid_cache["id"] and now < _sc_cid_cache["exp"]:
            return str(_sc_cid_cache["id"])

    found_id = ""
    for page_url in ("https://soundcloud.com", "https://m.soundcloud.com"):
        try:
            rp = HTTP_SESSION.get(page_url, headers=_SC_UA_HEADERS, timeout=(5, 8))
            if rp.status_code != 200 or not rp.text:
                continue
            scripts = re.findall(r'https://a-v2\.sndcdn\.com/assets/[^\s"\'<>]+\.js', rp.text)
            for js_url in reversed(scripts[-10:]):
                try:
                    rj = HTTP_SESSION.get(js_url, headers=_SC_UA_HEADERS, timeout=(4, 7))
                    if rj.status_code != 200:
                        continue
                    m = re.search(r'client_id\s*[:=]\s*["\']([a-zA-Z0-9]{20,40})["\']', rj.text)
                    if m:
                        found_id = m.group(1)
                        break
                except Exception:
                    continue
            if found_id:
                break
        except Exception as exc:
            log.debug("SC client_id scrape error (%s): %s", page_url, exc)

    if found_id:
        with _sc_cid_lock:
            _sc_cid_cache["id"] = found_id
            _sc_cid_cache["exp"] = time.time() + 1800.0
    return found_id


def _sc_normalize_v2_track(item: dict) -> dict | None:
    if not isinstance(item, dict) or not item.get("id"):
        return None
    tid = f"sc_{item['id']}"
    user = item.get("user") if isinstance(item.get("user"), dict) else {}
    artist = str(user.get("username") or user.get("full_name") or "SoundCloud").strip()
    title = str(item.get("title") or "Без названия").strip()
    dur_ms = item.get("duration") or item.get("full_duration") or 0
    art = str(item.get("artwork_url") or user.get("avatar_url") or "").strip()
    if art:
        art = art.replace("-large.", "-t500x500.").replace("-t200x200.", "-t500x500.")
    uid = user.get("id")
    return {
        "id": tid,
        "source": "sc",
        "title": title,
        "artist": artist,
        "album": "SoundCloud",
        "duration": int(dur_ms // 1000) if dur_ms > 1000 else int(dur_ms or 0),
        "cover": art,
        "webpage_url": str(item.get("permalink_url") or ""),
        "artist_id": f"sc_{uid}" if uid else "",
        "album_id": "",
        "plays": int(item.get("playback_count") or 0),
        "likes": int(item.get("likes_count") or item.get("favoritings_count") or 0),
    }


def _sc_normalize_v2_user(u: dict) -> dict | None:
    if not isinstance(u, dict) or not u.get("id"):
        return None
    name = str(u.get("username") or u.get("full_name") or "").strip()
    if not name:
        return None
    av = str(u.get("avatar_url") or "").strip()
    if av:
        av = av.replace("-large.", "-t500x500.")
    fc = int(u.get("followers_count") or 0)
    tc = int(u.get("track_count") or 0)
    subs = f"{fc:,}".replace(",", " ") + " подписчиков" if fc > 0 else (f"{tc} треков · SC" if tc > 0 else "SoundCloud")
    return {
        "id": f"sc_{u['id']}",
        "source": "sc",
        "name": name,
        "cover": av,
        "subscribers": subs,
    }


def _sc_api_v2_search(kind: str, query: str, limit: int) -> list[dict]:
    for attempt in range(2):
        cid = _sc_get_fresh_client_id(force=(attempt > 0))
        if not cid:
            return []
        try:
            r = HTTP_SESSION.get(
                f"https://api-v2.soundcloud.com/search/{kind}",
                params={"q": query, "client_id": cid, "limit": limit, "offset": 0},
                headers=_SC_UA_HEADERS,
                timeout=(5, 9),
            )
            if r.status_code in (401, 403):
                with _sc_cid_lock:
                    _sc_cid_cache["id"] = ""
                    _sc_cid_cache["exp"] = 0.0
                continue
            if r.status_code == 200:
                col = (r.json() or {}).get("collection") or []
                return col if isinstance(col, list) else []
        except Exception as exc:
            log.debug("SC api-v2 search (%s) error: %s", kind, exc)
            break
    return []


def _sc_hydration_search(kind: str, query: str) -> list[dict]:
    """Парсит window.__sc_hydration со страницы поиска SoundCloud (работает без client_id)."""
    path = "sounds" if kind == "tracks" else "people"
    try:
        r = HTTP_SESSION.get(
            f"https://soundcloud.com/search/{path}",
            params={"q": query},
            headers={
                "User-Agent": _SC_UA_HEADERS["User-Agent"],
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
            },
            timeout=(5, 9),
        )
        if r.status_code != 200 or "__sc_hydration" not in r.text:
            return []
        m = re.search(r"window\.__sc_hydration\s*=\s*(\[.*?\]);\s*</script>", r.text, flags=re.S)
        if not m:
            return []
        hyd = json.loads(m.group(1))
        out = []
        for entry in hyd:
            if not isinstance(entry, dict):
                continue
            data = entry.get("data")
            if isinstance(data, dict) and isinstance(data.get("collection"), list):
                out.extend(data["collection"])
        return out
    except Exception as exc:
        log.debug("SC hydration search (%s) error: %s", kind, exc)
        return []


def _sc_ytdlp_search_tracks(query: str, limit: int) -> list[dict]:
    """Резервный поиск SoundCloud через yt-dlp scsearch (не зависит от веб-вёрстки SC)."""
    try:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "skip_download": True,
            "socket_timeout": 10,
            "ignoreerrors": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"scsearch{max(1, min(limit, 25))}:{query}", download=False) or {}
        entries = info.get("entries") or []
        tracks: list[dict] = []
        seen: set[str] = set()
        for it in entries:
            if not isinstance(it, dict):
                continue
            raw_id = str(it.get("id") or "").strip()
            wurl = str(it.get("webpage_url") or it.get("url") or "").strip()
            if not raw_id and wurl:
                raw_id = hashlib.sha1(wurl.encode("utf-8")).hexdigest()[:12]
            if not raw_id:
                continue
            tid = raw_id if raw_id.startswith("sc_") else f"sc_{raw_id}"
            if tid in seen:
                continue
            seen.add(tid)
            thumbs = it.get("thumbnails") or []
            cover = str(it.get("thumbnail") or "")
            if not cover and thumbs and isinstance(thumbs, list):
                best = max(
                    (x for x in thumbs if isinstance(x, dict) and x.get("url")),
                    key=lambda x: (x.get("width") or 0) * (x.get("height") or 0),
                    default=None,
                )
                if best:
                    cover = str(best.get("url") or "")
            uid = str(it.get("uploader_id") or "").strip()
            tracks.append({
                "id": tid,
                "source": "sc",
                "title": str(it.get("title") or "Без названия").strip(),
                "artist": str(it.get("uploader") or it.get("channel") or "SoundCloud").strip(),
                "album": "SoundCloud",
                "duration": int(it.get("duration") or 0),
                "cover": cover,
                "webpage_url": wurl,
                "artist_id": f"sc_{uid}" if uid.isdigit() else "",
                "album_id": "",
                "plays": int(it.get("view_count") or 0),
                "likes": int(it.get("like_count") or 0),
            })
        return tracks[:limit]
    except Exception as exc:
        log.debug("SC yt-dlp search fallback error: %s", exc)
        return []


def _sc_search_tracks_resilient(query: str, limit: int = 20) -> list[dict]:
    # 1. Основной провайдер providers.soundcloud
    try:
        res = search_sc_tracks(query, limit) or []
        if res:
            return _enrich_sc_tracks_stats(res[:limit])
    except Exception as exc:
        log.debug("providers.soundcloud search_sc_tracks failed: %s", exc)

    # 2. Прямой api-v2 с пересобранным client_id (tracks + общий search)
    col = _sc_api_v2_search("tracks", query, limit)
    tracks = [t for t in (_sc_normalize_v2_track(x) for x in col) if t]
    if not tracks:
        col_all = _sc_api_v2_search("", query, limit) if False else []
        cid_g = _sc_get_fresh_client_id(force=False)
        if cid_g:
            try:
                rg = HTTP_SESSION.get(
                    "https://api-v2.soundcloud.com/search",
                    params={"q": query, "client_id": cid_g, "limit": limit, "offset": 0},
                    headers=_SC_UA_HEADERS,
                    timeout=(5, 9),
                )
                if rg.status_code == 200:
                    col_all = (rg.json() or {}).get("collection") or []
            except Exception:
                col_all = []
        tracks = [t for t in (_sc_normalize_v2_track(x) for x in col_all if isinstance(x, dict) and x.get("kind") == "track") if t]
    if tracks:
        save_tracks_bulk(tracks)
        return tracks[:limit]

    # 3. Парсинг __sc_hydration без client_id
    col_h = _sc_hydration_search("tracks", query)
    tracks_h = [t for t in (_sc_normalize_v2_track(x) for x in col_h) if t]
    if tracks_h:
        save_tracks_bulk(tracks_h)
        return tracks_h[:limit]

    # 4. Надёжный резерв через yt-dlp scsearch
    tracks_y = _sc_ytdlp_search_tracks(query, limit)
    if tracks_y:
        save_tracks_bulk(tracks_y)
    return tracks_y[:limit]


def _sc_search_artists_resilient(query: str, limit: int = 10) -> list[dict]:
    # 1. Основной провайдер providers.soundcloud
    try:
        res = search_sc_artists(query, limit) or []
        if res:
            return res[:limit]
    except Exception as exc:
        log.debug("providers.soundcloud search_sc_artists failed: %s", exc)

    # 2. Прямой api-v2/search/users со свежим client_id
    col = _sc_api_v2_search("users", query, limit)
    arts = [a for a in (_sc_normalize_v2_user(x) for x in col) if a]
    if arts:
        return arts[:limit]

    # 3. Парсинг __sc_hydration (people) без client_id
    col_h = _sc_hydration_search("users", query)
    arts_h = [a for a in (_sc_normalize_v2_user(x) for x in col_h) if a]
    if arts_h:
        return arts_h[:limit]

    return []


def _sc_direct_api_v2_stream(track_id: str, source_url: str = "", quality: str = "auto") -> dict | None:
    """Быстрое извлечение потока SoundCloud через api-v2 с приоритетом прямого progressive MP3 (1 запрос вместо 50 кусков HLS)."""
    raw_id = str(track_id or "").strip()
    if raw_id.startswith("sc_"):
        raw_id = raw_id[3:]
    wurl = str(source_url or "").strip()
    if not wurl and not raw_id.isdigit():
        try:
            with get_db() as conn:
                row = conn.execute("SELECT webpage_url FROM tracks WHERE id = ?", (track_id,)).fetchone()
                if row and row["webpage_url"]:
                    wurl = str(row["webpage_url"]).strip()
        except Exception:
            pass

    for attempt in range(2):
        cid = _sc_get_fresh_client_id(force=(attempt > 0))
        if not cid:
            return None
        try:
            if raw_id.isdigit():
                rt = HTTP_SESSION.get(
                    f"https://api-v2.soundcloud.com/tracks/{raw_id}",
                    params={"client_id": cid},
                    headers=_SC_UA_HEADERS,
                    timeout=(3.5, 6),
                )
            elif wurl:
                rt = HTTP_SESSION.get(
                    "https://api-v2.soundcloud.com/resolve",
                    params={"url": wurl, "client_id": cid},
                    headers=_SC_UA_HEADERS,
                    timeout=(3.5, 6),
                )
            else:
                return None

            if rt.status_code in (401, 403):
                with _sc_cid_lock:
                    _sc_cid_cache["id"] = ""
                    _sc_cid_cache["exp"] = 0.0
                continue
            if rt.status_code != 200:
                return None

            obj = rt.json() or {}
            if not isinstance(obj, dict):
                return None
            transcodings = ((obj.get("media") or {}).get("transcodings") or [])
            if not isinstance(transcodings, list) or not transcodings:
                return None
            track_auth = str(obj.get("track_authorization") or "").strip()

            def _tc_rank(tc: dict) -> tuple:
                fmt = tc.get("format") if isinstance(tc.get("format"), dict) else {}
                proto = str(fmt.get("protocol") or "").lower()
                mime = str(fmt.get("mime_type") or "").lower()
                snipped = bool(tc.get("snipped"))
                is_prog = 1 if proto == "progressive" else 0
                is_mp3 = 1 if ("mpeg" in mime or "mp3" in mime) else 0
                is_aac = 1 if ("mp4" in mime or "aac" in mime) else 0
                is_hq = 1 if str(tc.get("quality") or "").lower() == "hq" else 0
                # Для 128k бережём мобильный трафик (предпочитаем стандартный progressive MP3 без тяжёлого HQ)
                hq_pref = (0 if is_hq else 1) if quality == "128" else is_hq
                return (0 if snipped else 1, is_prog, is_mp3, hq_pref, is_aac)

            valid_tcs = [t for t in transcodings if isinstance(t, dict) and t.get("url")]
            valid_tcs.sort(key=_tc_rank, reverse=True)

            for tc in valid_tcs:
                t_url = str(tc["url"]).strip()
                fmt = tc.get("format") if isinstance(tc.get("format"), dict) else {}
                proto = str(fmt.get("protocol") or "").lower()
                mime = str(fmt.get("mime_type") or "").lower()
                params = {"client_id": cid}
                if track_auth:
                    params["track_authorization"] = track_auth
                rs = HTTP_SESSION.get(t_url, params=params, headers=_SC_UA_HEADERS, timeout=(3.5, 6))
                if rs.status_code in (401, 403):
                    with _sc_cid_lock:
                        _sc_cid_cache["id"] = ""
                        _sc_cid_cache["exp"] = 0.0
                    break
                if rs.status_code != 200:
                    continue
                cdn_url = str((rs.json() or {}).get("url") or "").strip()
                if not cdn_url:
                    continue
                is_hls = (proto != "progressive") and (("hls" in proto) or (".m3u8" in cdn_url.lower()))
                if "mpeg" in mime or "mp3" in mime:
                    ext, ctype = "mp3", "audio/mpeg"
                elif "mp4" in mime or "aac" in mime:
                    ext, ctype = "m4a", "audio/mp4"
                elif "ogg" in mime or "opus" in mime:
                    ext, ctype = "opus", "audio/ogg"
                else:
                    ext, ctype = "mp3", "audio/mpeg"
                q_norm = _normalize_audio_quality(quality)
                cache_k = track_id if q_norm == "auto" else f"{track_id}:q{q_norm}"
                meta = {
                    "url": cdn_url,
                    "headers": {"User-Agent": _SC_UA_HEADERS["User-Agent"]},
                    "ext": ext,
                    "content_type": ctype,
                    "is_hls": is_hls,
                    "sc_proto": proto,
                    "bitrate": 128 if q_norm == "128" or str(tc.get("quality") or "").lower() != "hq" else 256,
                }
                cache_set(_stream_cache, cache_k, meta, STREAM_CACHE_TTL)
                return meta
        except Exception as exc:
            log.debug("SC direct api-v2 stream (%s) error: %s", track_id, exc)
            break
    return None


def _sc_ytdlp_stream_fallback(track_id: str, source_url: str = "", quality: str = "auto") -> dict | None:
    """Резервное извлечение аудиопотока SoundCloud через yt-dlp, если api-v2 недоступен."""
    url = str(source_url or "").strip()
    if not url:
        try:
            with get_db() as conn:
                row = conn.execute("SELECT webpage_url FROM tracks WHERE id = ?", (track_id,)).fetchone()
                if row and row["webpage_url"]:
                    url = str(row["webpage_url"]).strip()
        except Exception:
            pass
    if not url:
        return None
    try:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "skip_download": True,
            "socket_timeout": 8,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
        fmts = [f for f in (info.get("formats") or []) if isinstance(f, dict) and f.get("url") and f.get("acodec") != "none"]
        def _sc_fmt_rank(f: dict) -> tuple:
            abr = float(f.get("abr") or f.get("tbr") or 0.0)
            proto = str(f.get("protocol") or "").lower()
            is_direct = 1 if proto in ("http", "https") else 0
            ext_low = str(f.get("ext") or "").lower()
            ext_w = 2 if ext_low == "mp3" else (1 if ext_low in ("m4a", "aac", "opus") else 0)
            q_norm = _normalize_audio_quality(quality)
            if q_norm == "128":
                fit = 1 if (64 <= abr <= 145) else 0
                return (1 if (is_direct and fit) else 0, is_direct, fit, -abs(abr - 128.0), ext_w)
            if q_norm == "192":
                fit = 1 if (96 <= abr <= 210) else 0
                return (1 if (is_direct and fit) else 0, is_direct, fit, abr, ext_w)
            # Прямой progressive MP3 (>=96k) ВСЕГДА выше HLS-нарезки — 1 запрос через Zapret вместо 50!
            return (1 if (is_direct and abr >= 96) else 0, is_direct, 1 if abr >= 128 else 0, abr, ext_w)
        chosen = max(fmts, key=_sc_fmt_rank) if fmts else (info if info.get("url") else None)
        if not chosen or not chosen.get("url"):
            return None
        stream_url = str(chosen["url"])
        ext = str(chosen.get("ext") or "mp3").lower()
        proto = str(chosen.get("protocol") or "").lower()
        is_hls = ("m3u8" in proto) or (".m3u8" in stream_url.lower())
        meta = {
            "url": stream_url,
            "headers": dict(chosen.get("http_headers") or info.get("http_headers") or {}),
            "ext": ext,
            "content_type": "audio/mp4" if ext in ("m4a", "mp4") else "audio/mpeg",
            "is_hls": is_hls,
        }
        cache_set(_stream_cache, track_id, meta, STREAM_CACHE_TTL)
        return meta
    except Exception as exc:
        log.debug("SC yt-dlp stream fallback failed (%s): %s", track_id, exc)
        return None


def _sc_extract_tracks_from_ytdlp_url(url: str, limit: int = 30) -> list[dict]:
    if not url:
        return []
    try:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "skip_download": True,
            "playlistend": max(1, min(limit, 40)),
            "socket_timeout": 10,
            "ignoreerrors": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
        entries = info.get("entries") or []
        tracks: list[dict] = []
        seen: set[str] = set()
        for it in entries:
            if not isinstance(it, dict):
                continue
            raw_id = str(it.get("id") or "").strip()
            wurl = str(it.get("webpage_url") or it.get("url") or "").strip()
            if not raw_id and wurl:
                raw_id = hashlib.sha1(wurl.encode("utf-8")).hexdigest()[:12]
            if not raw_id:
                continue
            tid = raw_id if raw_id.startswith("sc_") else f"sc_{raw_id}"
            if tid in seen:
                continue
            seen.add(tid)
            cover = str(it.get("thumbnail") or "")
            thumbs = it.get("thumbnails") or []
            if not cover and thumbs and isinstance(thumbs, list):
                best = max(
                    (x for x in thumbs if isinstance(x, dict) and x.get("url")),
                    key=lambda x: (x.get("width") or 0) * (x.get("height") or 0),
                    default=None,
                )
                if best:
                    cover = str(best.get("url") or "")
            uid = str(it.get("uploader_id") or "").strip()
            tracks.append({
                "id": tid,
                "source": "sc",
                "title": str(it.get("title") or "Без названия").strip(),
                "artist": str(it.get("uploader") or it.get("channel") or "SoundCloud").strip(),
                "album": "SoundCloud",
                "duration": int(it.get("duration") or 0),
                "cover": cover,
                "webpage_url": wurl,
                "artist_id": f"sc_{uid}" if uid.isdigit() else "",
                "album_id": "",
                "plays": int(it.get("view_count") or 0),
                "likes": int(it.get("like_count") or 0),
            })
        return tracks[:limit]
    except Exception as exc:
        log.debug("SC yt-dlp artist url extract error (%s): %s", url, exc)
        return []


def _track_matches_query_relevance(track: dict, query: str) -> float:
    """Оценивает релевантность трека запросу (0.0 = мусор вроде 'Hero — Enrique Iglesias' на запрос 'Villian')."""
    if not isinstance(track, dict):
        return 0.0
    q_raw = str(query or "").strip()
    if not q_raw:
        return 1.0
    q_skel = _artist_skeleton(q_raw, strip_suffixes=False)
    q_clean = _artist_skeleton(q_raw, strip_suffixes=True) or q_skel
    q_words = [w for w in re.findall(r"[a-zа-яё0-9]+", q_raw.lower().replace("ё", "е")) if len(w) >= 2]

    artist_raw = str(track.get("artist") or "")
    title_raw = str(track.get("title") or "")
    artist_parts = [p.strip() for p in re.split(r",|&|feat\.?|ft\.?|×|\bx\b", artist_raw, flags=re.I) if p.strip()]
    artist_skels = [_artist_skeleton(p, strip_suffixes=True) for p in artist_parts]
    artist_raw_skels = [_artist_skeleton(p, strip_suffixes=False) for p in artist_parts]
    full_artist_skel = _artist_skeleton(artist_raw, strip_suffixes=False)
    title_skel = _artist_skeleton(title_raw, strip_suffixes=False)
    hay_low = f"{artist_raw} {title_raw}".lower().replace("ё", "е")

    score = 0.0
    # 1. Точное совпадение имени артиста (напр. VILLIAN == villian, madk1d == madk1d)
    if q_skel and (q_skel in artist_raw_skels or q_clean in artist_skels):
        score += 120.0
    elif q_clean and len(q_clean) >= 3 and (q_clean in full_artist_skel):
        score += 75.0

    # 2. Точное вхождение запроса в название трека (часто на SoundCloud: "madk1d - трек")
    if q_skel and len(q_skel) >= 3 and q_skel in title_skel:
        score += 90.0
    elif q_clean and len(q_clean) >= 3 and q_clean in title_skel:
        score += 65.0

    # 3. Совпадение по отдельным словам запроса (для многословных запросов "madk1d династия")
    if q_words:
        hits = sum(1 for w in q_words if w in hay_low)
        if hits == len(q_words):
            score += 50.0
        elif hits > 0:
            score += 20.0 * (hits / len(q_words))

    return score


def _rank_and_filter_search_tracks(tracks: list[dict], query: str, strict: bool = False) -> list[dict]:
    """Поднимает точные совпадения наверх и выкидывает мусор без единого совпадения с запросом."""
    if not tracks or not str(query or "").strip():
        return list(tracks or [])
    scored: list[tuple[float, int, dict]] = []
    for idx, t in enumerate(tracks):
        sc = _track_matches_query_relevance(t, query)
        scored.append((sc, idx, t))

    matched = [x for x in scored if x[0] >= (60.0 if strict else 15.0)]
    if matched:
        matched.sort(key=lambda kv: (kv[0], -kv[1]), reverse=True)
        return [x[2] for x in matched]

    if strict:
        return []
    # Если точных совпадений не было вообще — хотя бы оставим в исходном порядке
    return list(tracks)


def _ytm_search_safe(ytm, query: str, filter_name: str, limit: int) -> list:
    """Вызывает ytmusicapi search с ignore_spelling=True (чтобы 'Villian' не автоисправлялось в 'Villain'/'Hero')."""
    try:
        res = ytm.search(query, filter=filter_name, limit=limit, ignore_spelling=True) or []
        if res:
            return res
    except TypeError:
        pass
    except Exception as exc:
        log.debug("YTM search ignore_spelling error (%s/%s): %s", filter_name, query, exc)
    try:
        return ytm.search(query, filter=filter_name, limit=limit) or []
    except Exception as exc:
        log.debug("YTM search fallback error (%s/%s): %s", filter_name, query, exc)
        return []


def _sc_fetch_artist_page_resilient(uid: str, name_hint: str = "") -> dict:
    """Загружает профиль и ТОЛЬКО собственные треки артиста SoundCloud (без чужих репостов!)."""
    base_payload: dict | None = None
    try:
        p = fetch_sc_artist_page(uid)
        if isinstance(p, dict):
            base_payload = dict(p)
            if base_payload.get("tracks"):
                save_tracks_bulk(base_payload["tracks"])
                return base_payload
    except Exception as exc:
        log.debug("providers.soundcloud fetch_sc_artist_page(%s) failed: %s", uid, exc)

    name = str((base_payload or {}).get("name") or name_hint or "SoundCloud Артист").strip()
    cover = str((base_payload or {}).get("cover") or "").strip()
    description = str((base_payload or {}).get("description") or "").strip()
    subscribers = str((base_payload or {}).get("subscribers") or "").strip()
    permalink_url = ""
    tracks: list[dict] = []
    seen_ids: set[str] = set()

    def _add_own_items(items: list) -> None:
        for it in items or []:
            if not isinstance(it, dict):
                continue
            # Жёстко отсекаем любые репосты чужих артистов
            if str(it.get("type") or "").lower().endswith("repost"):
                continue
            obj = it.get("track") if isinstance(it.get("track"), dict) else it
            if obj.get("kind") and obj.get("kind") != "track":
                continue
            owner_id = str(obj.get("user_id") or ((obj.get("user") or {}).get("id") if isinstance(obj.get("user"), dict) else "") or "")
            if owner_id and str(uid).isdigit() and owner_id != str(uid):
                continue
            t = _sc_normalize_v2_track(obj)
            if t and t["id"] not in seen_ids:
                seen_ids.add(t["id"])
                tracks.append(t)

    # 2. Прямой api-v2 со свежим client_id: ТОЛЬКО /toptracks и /tracks (НИКАКИХ /stream репостов!)
    cid = _sc_get_fresh_client_id(force=False)
    for attempt in range(2):
        if attempt == 1:
            cid = _sc_get_fresh_client_id(force=True)
        if not cid:
            break
        need_retry = False
        try:
            ru = HTTP_SESSION.get(
                f"https://api-v2.soundcloud.com/users/{uid}",
                params={"client_id": cid},
                headers=_SC_UA_HEADERS,
                timeout=(5, 8),
            )
            if ru.status_code in (401, 403):
                need_retry = True
            elif ru.status_code == 200:
                u = ru.json() or {}
                if isinstance(u, dict):
                    name = str(u.get("username") or u.get("full_name") or name).strip()
                    av = str(u.get("avatar_url") or "").strip()
                    if av:
                        cover = av.replace("-large.", "-t500x500.")
                    description = str(u.get("description") or description).strip()
                    permalink_url = str(u.get("permalink_url") or "").strip()
                    fc = int(u.get("followers_count") or 0)
                    if fc > 0 and not subscribers:
                        subscribers = f"{fc:,}".replace(",", " ") + " подп."
        except Exception as exc:
            log.debug("SC user info(%s) error: %s", uid, exc)

        if need_retry:
            continue

        for endpoint in (
            f"https://api-v2.soundcloud.com/users/{uid}/toptracks",
            f"https://api-v2.soundcloud.com/users/{uid}/tracks",
        ):
            if len(tracks) >= 24:
                break
            try:
                rt = HTTP_SESSION.get(
                    endpoint,
                    params={"client_id": cid, "limit": 30, "representation": "full"},
                    headers=_SC_UA_HEADERS,
                    timeout=(5, 9),
                )
                if rt.status_code in (401, 403):
                    need_retry = True
                    break
                if rt.status_code == 200:
                    col = (rt.json() or {}).get("collection") or []
                    if isinstance(col, list):
                        _add_own_items(col)
            except Exception as exc:
                log.debug("SC artist endpoint %s error: %s", endpoint, exc)
        if not need_retry:
            break

    # 3. Если у профиля есть ссылка soundcloud.com/<slug>, пробуем yt-dlp ТОЛЬКО по /tracks (не главная страница с репостами!)
    if not tracks and permalink_url:
        yt_tr = _sc_extract_tracks_from_ytdlp_url(permalink_url.rstrip("/") + "/tracks", limit=28)
        for t in yt_tr:
            if t["id"] not in seen_ids:
                seen_ids.add(t["id"])
                tracks.append(t)

    # 4. Если на этом профиле SC реально 0 загруженных треков (пустой/архивный профиль) —
    #    ищем в SoundCloud ТОЛЬКО треки, где в артисте или названии реально есть имя этого артиста!
    if not tracks and name and name != "SoundCloud Артист":
        found = _sc_search_tracks_resilient(name, limit=28)
        strict_found = _rank_and_filter_search_tracks(found, name, strict=True)
        for t in strict_found:
            if t["id"] not in seen_ids:
                seen_ids.add(t["id"])
                tracks.append(t)

    save_tracks_bulk(tracks)
    return {
        "id": f"sc_{uid}",
        "source": "sc",
        "name": name,
        "cover": cover or (tracks[0].get("cover") if tracks else ""),
        "description": description,
        "subscribers": subscribers or (f"{len(tracks)} треков · SoundCloud" if tracks else "SoundCloud"),
        "tracks": tracks,
        "albums": (base_payload or {}).get("albums") or [],
        "similar_artists": (base_payload or {}).get("similar_artists") or [],
    }


_ARTIST_CLONE_MARKER_RE = re.compile(
    r"\b("
    r"archive|archived|архив|архивы|"
    r"repost|reposts|репост|репосты|"
    r"reupload|reuploads|reup|перезалив|перезаливы|"
    r"leak|leaks|слив|сливы|unreleased|невышедшее|"
    r"fan|fans|fanpage|fanclub|фан|фанклуб|фанаты|"
    r"sped\s*up|speed\s*up|slowed|reverb|nightcore|8d|"
    r"lyrics|lyric|текст|тексты|karaoke|караоке|"
    r"tribute|cover|covers|кавер|каверы|"
    r"type\s*beat|type\s*beats|beats|instrumental|минус|минуса|"
    r"unofficial|backup|резерв|резервный|clone|клон|fake|фейк|"
    r"clips|shorts|edit|edits|эдит|эдиты|highlights|"
    r"mp3|wav|vault|stash|dump|dumps|twink|твинк|rare|exclusive|"
    r"playlist|плейлист|hits|хиты|best"
    r")\b",
    re.I,
)

_ARTIST_STRIP_TAG_RE = re.compile(
    r"[\(\[\{][^\)\]\}]*(?:official|офиц|archive|архив|fan|фан|music|vevo|topic|тема|"
    r"repost|reupload|leak|слив|sped|slowed|backup|live|tv|channel|prod|beats|remix|cover|tribute|mp3)[^\)\]\}]*[\)\]\}]",
    re.I,
)

_ARTIST_STRIP_SUFFIX_RE = re.compile(
    r"(?:[\s\-_•·|/.]+(?:"
    r"official|официальный|офиц|"
    r"music|музыка|vevo|topic|тема|"
    r"archive|archived|архив|"
    r"repost|reposts|репост|reupload|reup|перезалив|"
    r"leak|leaks|слив|сливы|unreleased|"
    r"fan|fans|fanpage|фан|club|клуб|"
    r"sped\s*up|speed\s*up|slowed|reverb|nightcore|"
    r"lyrics|текст|karaoke|караоке|tribute|cover|"
    r"channel|канал|tv|live|clips|shorts|radio|daily|news|backup|резерв|"
    r"records|rec|hq|hd|mp3|wav|songs|tracks|треки|песни|audio|аудио|"
    r"vault|stash|dump|dumps|twink|твинк|"
    r"2\.0|2|3|0|00|01|1|202\d"
    r"))+\s*$",
    re.I,
)

_ARTIST_HOMOGLYPH_MAP = str.maketrans({
    "ё": "е",
    "а": "a", "в": "b", "с": "c", "е": "e", "н": "h",
    "і": "i", "к": "k", "м": "m", "о": "o", "р": "p",
    "т": "t", "х": "x", "у": "y",
})


def _artist_skeleton(name: str, strip_suffixes: bool = True) -> str:
    s = str(name or "").strip().lower().replace("ё", "е")
    if strip_suffixes:
        s = _ARTIST_STRIP_TAG_RE.sub(" ", s)
        for _ in range(3):
            s2 = _ARTIST_STRIP_SUFFIX_RE.sub("", s).strip()
            if s2 == s or len(re.sub(r"[^a-zа-я0-9]", "", s2)) < 2:
                break
            s = s2
    s = s.translate(_ARTIST_HOMOGLYPH_MAP)
    return re.sub(r"[^a-zа-я0-9]+", "", s)


def _is_clone_artist_name(name: str, query: str) -> bool:
    q_low = str(query or "").lower()
    m = _ARTIST_CLONE_MARKER_RE.search(str(name or ""))
    if not m:
        return False
    if m.group(0).lower() in q_low:
        return False
    return True


def _parse_subs_count(subs: str) -> float:
    s = str(subs or "").strip().lower().replace("\xa0", " ").replace(",", ".")
    if not s:
        return 0.0
    m = re.search(r"(\d+(?:\.\d+)?)\s*(млн|тыс|m|k|b)?", s)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = (m.group(2) or "").strip()
    if unit == "b":
        val *= 1_000_000_000
    elif unit in ("m", "млн"):
        val *= 1_000_000
    elif unit in ("k", "тыс"):
        val *= 1_000
    return val


def _dedupe_and_rank_artists(
    candidates: list[dict],
    query: str,
    limit: int,
    boost_artist_ids: dict[str, float] | None = None,
) -> list[dict]:
    """Убирает клоны/архивы/перезаливы и кросс-платформенные дубли, но сохраняет реальных омонимов ЯМ (напр. VILLIAN и Villian) и поднимает артистов из топ-треков."""
    q_skel = _artist_skeleton(query, strip_suffixes=False)
    q_clean_skel = _artist_skeleton(query, strip_suffixes=True) or q_skel
    boost_map = boost_artist_ids or {}

    src_bonus = {"ym": 34.0, "ytm": 18.0, "sc": 8.0}
    scored: list[tuple[float, int, str, str, bool, float, bool, dict]] = []
    seen_ids: set[str] = set()

    for idx, raw_a in enumerate(candidates):
        if not isinstance(raw_a, dict) or not raw_a.get("id") or not raw_a.get("name"):
            continue
        aid = str(raw_a["id"])
        if aid in seen_ids:
            continue
        seen_ids.add(aid)

        a = dict(raw_a)
        name = str(a["name"]).strip()
        src = str(a.get("source") or ("ym" if aid.startswith("ym_") else ("sc" if aid.startswith("sc_") else "ytm")))
        a["source"] = src

        raw_skel = _artist_skeleton(name, strip_suffixes=False)
        clean_skel = _artist_skeleton(name, strip_suffixes=True) or raw_skel
        if not clean_skel:
            continue
        is_clone = _is_clone_artist_name(name, query)
        subs = _parse_subs_count(a.get("subscribers", ""))
        has_cover = bool(str(a.get("cover") or "").strip())

        score = src_bonus.get(src, 10.0)
        if has_cover:
            score += 10.0
        if subs > 0:
            score += min(45.0, math.log10(subs + 1.0) * 8.0)

        # Главный сигнал релевантности: артист реально поёт топ-треки в результатах поиска!
        track_boost = float(boost_map.get(aid, 0.0))
        if track_boost > 0:
            score += track_boost

        if q_skel and raw_skel == q_skel:
            score += 65.0
        elif q_clean_skel and clean_skel == q_clean_skel:
            score += 48.0
        elif q_clean_skel and clean_skel.startswith(q_clean_skel):
            score += 16.0
        elif q_clean_skel and q_clean_skel in clean_skel:
            score += 8.0

        if is_clone:
            score -= 65.0
        if q_skel and raw_skel != q_skel and clean_skel == q_skel:
            score -= 14.0
        score -= idx * 0.35

        scored.append((score, idx, clean_skel, raw_skel, is_clone, subs, has_cover, a))

    scored.sort(key=lambda item: item[0], reverse=True)

    result: list[dict] = []
    kept_skels: list[str] = []
    kept_skel_sources: dict[str, set[str]] = {}
    kept_skel_ym_count: dict[str, int] = {}
    kept_skel_covers: dict[str, set[str]] = {}
    has_clean_exact = False
    exact_subs = 0.0

    for _score, _idx, clean_skel, raw_skel, is_clone, subs, has_cover, a in scored:
        src = str(a.get("source") or "ytm")
        aid = str(a.get("id") or "")
        cov = str(a.get("cover") or "").strip()
        is_track_backed = float(boost_map.get(aid, 0.0)) > 0

        # 1. Дедупликация по каноническому скелету имени:
        #    - Кросс-платформенные дубли (ЯМ + YTM + SC) всегда схлопываем в 1 карточку.
        #    - Но если внутри Яндекс Музыки есть 2 реальных разных омонима с разными ID и обложками
        #      (например, VILLIAN с 15 треками и Villian с 35 треками) — сохраняем до 2 (или 3, если из топ-треков)!
        if clean_skel in kept_skel_sources:
            allow_ym_homonym = (
                src == "ym"
                and "ym" in kept_skel_sources[clean_skel]
                and not is_clone
                and has_cover
                and cov not in kept_skel_covers.get(clean_skel, set())
                and (kept_skel_ym_count.get(clean_skel, 0) < (3 if is_track_backed else 2))
                and (is_track_backed or subs >= 3)
            )
            if not allow_ym_homonym:
                continue

        # 2. Если оригинал уже найден — выкидываем любые архивы, фан-аккаунты, сливы, перезаливы и sped-up
        if has_clean_exact and is_clone:
            continue

        # 3. Выкидываем клоны с приписанными цифрами/мусором к имени уже найденного артиста (madk1d1, madk1d99, madk1dx)
        is_near_clone = False
        for ks in kept_skels:
            if ks == clean_skel:
                continue
            if len(ks) >= 4:
                if clean_skel.startswith(ks):
                    rem = clean_skel[len(ks):]
                    if re.fullmatch(r"[0-9x_]{1,4}", rem):
                        is_near_clone = True
                        break
                if clean_skel.endswith(ks):
                    rem = clean_skel[:-len(ks)]
                    if re.fullmatch(r"[0-9_]{1,3}", rem) or (rem in ("the", "real", "official", "lil", "dj") and is_clone):
                        is_near_clone = True
                        break
        if is_near_clone:
            continue

        # 4. Если оригинал уже есть — скрываем малоизвестные клоны-подражатели из SC/YTM, содержащие имя оригинала
        #    (но сохраняем реальные дуэты вида "Miyagi & Эндшпиль" / "feat.")
        if has_clean_exact and q_clean_skel and len(q_clean_skel) >= 4 and q_clean_skel in raw_skel and clean_skel != q_clean_skel:
            is_collab = bool(re.search(r"(&|,|feat\.?|ft\.?|x|и)", str(a.get("name") or ""), re.I))
            if not is_collab:
                if src == "sc" and subs < 10_000:
                    continue
                if src == "ytm" and (subs < 5_000 or (exact_subs >= 50_000 and subs < exact_subs * 0.03)):
                    continue
                if src == "ym" and not has_cover:
                    continue

        result.append(a)
        if clean_skel not in kept_skels:
            kept_skels.append(clean_skel)
        kept_skel_sources.setdefault(clean_skel, set()).add(src)
        if src == "ym":
            kept_skel_ym_count[clean_skel] = kept_skel_ym_count.get(clean_skel, 0) + 1
        if cov:
            kept_skel_covers.setdefault(clean_skel, set()).add(cov)
        if q_clean_skel and clean_skel == q_clean_skel and not is_clone:
            has_clean_exact = True
            exact_subs = max(exact_subs, subs)

        if len(result) >= limit:
            break

    return result



def _parse_compact_count(val) -> int:
    """Парсит числа и компактные строки счётчиков ('1.4M', '250K', '12 тыс.', '1,234,567')."""
    if val is None or isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return max(0, int(val))
    s = str(val).strip().lower().replace("\xa0", " ").replace(" ", "")
    if not s:
        return 0
    # Простая строка с запятыми-разделителями тысяч ("1,234,567")
    if re.fullmatch(r"\d{1,3}(,\d{3})+", s):
        return int(s.replace(",", ""))
    s = s.replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(млрд|млн|тыс|b|m|k)?", s)
    if not m:
        return 0
    num = float(m.group(1))
    unit = (m.group(2) or "").strip()
    if unit in ("b", "млрд"):
        num *= 1_000_000_000
    elif unit in ("m", "млн"):
        num *= 1_000_000
    elif unit in ("k", "тыс"):
        num *= 1_000
    return max(0, int(round(num)))


def _enrich_sc_tracks_stats(tracks: list[dict]) -> list[dict]:
    """Одним батч-запросом api-v2/tracks?ids=... дописывает plays/likes всем SC-трекам выдачи."""
    if not tracks:
        return tracks
    need_ids = []
    for t in tracks:
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id") or "")
        if tid.startswith("sc_") and not t.get("plays") and not t.get("likes"):
            raw = tid[3:]
            if raw.isdigit():
                need_ids.append(raw)
    if not need_ids:
        return tracks
    cid = _sc_get_fresh_client_id(force=False)
    if not cid:
        return tracks
    try:
        r = HTTP_SESSION.get(
            "https://api-v2.soundcloud.com/tracks",
            params={"ids": ",".join(need_ids[:30]), "client_id": cid},
            headers=_SC_UA_HEADERS,
            timeout=(3, 5),
        )
        if r.status_code == 200:
            arr = r.json()
            if isinstance(arr, list):
                stat_map = {}
                for it in arr:
                    if isinstance(it, dict) and it.get("id"):
                        stat_map[f"sc_{it['id']}"] = (
                            int(it.get("playback_count") or 0),
                            int(it.get("likes_count") or it.get("favoritings_count") or 0),
                        )
                for t in tracks:
                    hit = stat_map.get(str(t.get("id") or ""))
                    if hit:
                        t["plays"], t["likes"] = hit
    except Exception as exc:
        log.debug("SC batch stats enrich skipped: %s", exc)
    return tracks


def _attach_ytm_inline_views(track: dict | None, raw_item: dict) -> dict | None:
    if not track or not isinstance(raw_item, dict):
        return track
    v = raw_item.get("views")
    if v:
        plays = _parse_compact_count(v)
        if plays > 0:
            track["plays"] = plays
    if not int(track.get("duration") or 0):
        d_sec = raw_item.get("duration_seconds") or raw_item.get("lengthSeconds") or 0
        if not d_sec:
            d_str = raw_item.get("duration") or raw_item.get("length") or ""
            if d_str:
                d_sec = parse_duration_seconds(d_str)
        if d_sec and int(d_sec) > 0:
            track["duration"] = int(d_sec)
    return track


def _fill_missing_ytm_durations(
    tracks: list[dict],
    songs_browse_id: str = "",
    max_song_lookups: int = 12,
) -> list[dict]:
    """Дозаполняет duration==0 у YTM-треков (страница артиста, чарты, альбомы) из БД, плейлиста артиста или get_song."""
    if not tracks:
        return tracks

    missing = [
        t for t in tracks
        if isinstance(t, dict)
        and t.get("id")
        and int(t.get("duration") or 0) <= 0
        and not str(t.get("id")).startswith(("ym_", "sc_", "local_", "radio_", "free_"))
    ]
    if not missing:
        return tracks

    # 1. Проверяем кэш и локальную БД SQLite (мгновенно, без сети)
    still_missing: list[dict] = []
    need_db_ids: list[str] = []
    for t in missing:
        tid = str(t["id"])
        cd = cache_get(_data_cache, f"ytm_dur:{tid}")
        if cd and int(cd) > 0:
            t["duration"] = int(cd)
        else:
            still_missing.append(t)
            need_db_ids.append(tid)

    if need_db_ids:
        try:
            with get_db() as conn:
                placeholders = ",".join("?" for _ in need_db_ids)
                rows = conn.execute(
                    f"SELECT id, duration FROM tracks WHERE id IN ({placeholders}) AND duration > 0",
                    need_db_ids,
                ).fetchall()
            db_map = {str(r["id"]): int(r["duration"]) for r in rows if int(r["duration"] or 0) > 0}
            for t in still_missing:
                d = db_map.get(str(t["id"]))
                if d:
                    t["duration"] = d
                    cache_set(_data_cache, f"ytm_dur:{t['id']}", d, DATA_CACHE_TTL * 6)
        except Exception as exc:
            log.debug("DB duration lookup skipped: %s", exc)

    still_missing = [t for t in still_missing if int(t.get("duration") or 0) <= 0]
    if not still_missing:
        return tracks

    # 2. Если есть playlist browseId треков артиста (YTM get_artist -> songs.browseId) — одним запросом получаем все длительности!
    if songs_browse_id:
        ytm = get_ytm()
        pl_dur_map: dict[str, int] = {}
        for pl_id_cand in (songs_browse_id, songs_browse_id[2:] if songs_browse_id.startswith("VL") else ""):
            if not pl_id_cand:
                continue
            try:
                pl = ytm.get_playlist(pl_id_cand, limit=30) or {}
                for it in pl.get("tracks") or []:
                    if not isinstance(it, dict):
                        continue
                    vid = str(it.get("videoId") or "").strip()
                    if not vid:
                        continue
                    d = int(it.get("duration_seconds") or 0) or parse_duration_seconds(it.get("duration") or "")
                    if d > 0:
                        pl_dur_map[vid] = d
                if pl_dur_map:
                    break
            except Exception as exc:
                log.debug("YTM artist songs playlist duration lookup (%s) skipped: %s", pl_id_cand, exc)

        if pl_dur_map:
            for t in still_missing:
                d = pl_dur_map.get(str(t["id"]))
                if d and d > 0:
                    t["duration"] = d
                    cache_set(_data_cache, f"ytm_dur:{t['id']}", d, DATA_CACHE_TTL * 6)

    still_missing = [t for t in still_missing if int(t.get("duration") or 0) <= 0]
    if not still_missing or max_song_lookups <= 0:
        return tracks

    # 3. Параллельно дотягиваем оставшиеся через get_song(vid) -> videoDetails.lengthSeconds
    ytm = get_ytm()

    def _lookup_one(vid: str) -> tuple[str, int]:
        try:
            song = ytm.get_song(vid) or {}
            vd = song.get("videoDetails") or {}
            sec = int(vd.get("lengthSeconds") or 0)
            return vid, max(0, sec)
        except Exception:
            return vid, 0

    target_batch = still_missing[:max_song_lookups]
    futs = [_search_pool.submit(_lookup_one, str(t["id"])) for t in target_batch]
    resolved: dict[str, int] = {}
    for fut in futs:
        try:
            vid, sec = fut.result(timeout=5)
            if sec > 0:
                resolved[vid] = sec
                cache_set(_data_cache, f"ytm_dur:{vid}", sec, DATA_CACHE_TTL * 6)
        except Exception:
            continue

    for t in target_batch:
        d = resolved.get(str(t["id"]))
        if d and d > 0:
            t["duration"] = d

    return tracks


@app.route("/api/track/duration", methods=["POST"])
def api_track_duration():
    """Сохраняет реальную длительность трека, узнанную аудиоплеером при воспроизведении."""
    data = request.get_json(silent=True) or {}
    tid = str(data.get("track_id") or "").strip()
    try:
        dur = int(round(float(data.get("duration") or 0)))
    except Exception:
        dur = 0
    if not tid or dur <= 0 or dur > 43200:
        return jsonify({"ok": False}), 400
    cache_set(_data_cache, f"ytm_dur:{tid}", dur, DATA_CACHE_TTL * 6)
    try:
        with get_db() as conn:
            conn.execute(
                "UPDATE tracks SET duration = ? WHERE id = ? AND (duration IS NULL OR duration <= 0)",
                (dur, tid),
            )
    except Exception as exc:
        log.debug("api_track_duration db update skipped (%s): %s", tid, exc)
    return jsonify({"ok": True, "track_id": tid, "duration": dur})


def _fetch_yt_watch_likes_and_views(video_id: str) -> tuple[int, int]:
    """Быстро вытаскивает точное число просмотров и лайков YouTube со страницы watch (с кэшем)."""
    plays = 0
    likes = 0
    try:
        r = HTTP_SESSION.get(
            f"https://www.youtube.com/watch?v={urllib.parse.quote(video_id)}",
            headers={
                "User-Agent": _SC_UA_HEADERS["User-Agent"],
                "Accept-Language": "en-US,en;q=0.9",
                "Cookie": "SOCS=CAI",
            },
            timeout=(3, 5),
        )
        if r.status_code != 200 or not r.text:
            return 0, 0
        txt = r.text
        mv = re.search(r'"viewCount"\s*:\s*"(\d+)"', txt)
        if mv:
            plays = int(mv.group(1))
        for pat in (
            r'"likeCount"\s*:\s*(\d+)',
            r'"likeCount"\s*:\s*"(\d+)"',
            r'"factoid"\s*:\s*\{\s*"factoidRenderer"\s*:\s*\{\s*"value"\s*:\s*\{\s*"simpleText"\s*:\s*"([^"]+)"\s*\}\s*,\s*"label"\s*:\s*\{\s*"simpleText"\s*:\s*"Likes?"',
            r'like this video along with ([\d,\s]+) other',
            r'"accessibilityText"\s*:\s*"([\d,\s]+)\s+likes?"',
        ):
            ml = re.search(pat, txt, re.I)
            if ml:
                cand = _parse_compact_count(ml.group(1))
                if cand > 0:
                    likes = cand
                    break
    except Exception as exc:
        log.debug("YT watch likes scrape skipped (%s): %s", video_id, exc)
    return plays, likes


@app.route("/api/track/stats/<track_id>")
def api_track_stats(track_id: str):
    """Возвращает реальную статистику трека (прослушивания, лайки, репосты, год, жанр) с кэшем 15 мин."""
    tid = str(track_id or "").strip()
    source_url = request.args.get("url", "").strip()
    if not tid:
        return jsonify({"ok": False, "error": "Нет ID трека"}), 400

    cache_key = f"track_stats_v1:{tid}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    payload = {
        "ok": True,
        "track_id": tid,
        "source": "ym" if tid.startswith("ym_") else ("sc" if tid.startswith("sc_") else ("local" if tid.startswith("local_") else "ytm")),
        "plays": 0,
        "likes": 0,
        "reposts": 0,
        "comments": 0,
        "year": "",
        "genre": "",
        "bitrate": "",
        "note": "",
    }

    try:
        if tid.startswith("sc_"):
            raw_id = tid[3:]
            cid = _sc_get_fresh_client_id(force=False)
            for attempt in range(2):
                if attempt == 1:
                    cid = _sc_get_fresh_client_id(force=True)
                if not cid or not raw_id.isdigit():
                    break
                r = HTTP_SESSION.get(
                    f"https://api-v2.soundcloud.com/tracks/{raw_id}",
                    params={"client_id": cid},
                    headers=_SC_UA_HEADERS,
                    timeout=(4, 6),
                )
                if r.status_code in (401, 403):
                    continue
                if r.status_code == 200:
                    obj = r.json() or {}
                    if isinstance(obj, dict):
                        payload["plays"] = int(obj.get("playback_count") or 0)
                        payload["likes"] = int(obj.get("likes_count") or obj.get("favoritings_count") or 0)
                        payload["reposts"] = int(obj.get("reposts_count") or 0)
                        payload["comments"] = int(obj.get("comment_count") or 0)
                        payload["genre"] = str(obj.get("genre") or "").strip()
                        cr = str(obj.get("display_date") or obj.get("created_at") or "").strip()
                        if len(cr) >= 4 and cr[:4].isdigit():
                            payload["year"] = cr[:4]
                    break

            if not payload["plays"] and not payload["likes"] and source_url:
                try:
                    import yt_dlp
                    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 8}) as ydl:
                        info = ydl.extract_info(source_url, download=False) or {}
                    payload["plays"] = int(info.get("view_count") or 0)
                    payload["likes"] = int(info.get("like_count") or 0)
                    payload["reposts"] = int(info.get("repost_count") or 0)
                    payload["comments"] = int(info.get("comment_count") or 0)
                except Exception:
                    pass

        elif tid.startswith("ym_"):
            payload["bitrate"] = "320 кбит/с"
            raw_id = tid[3:].split(":")[0].strip()
            ym_c = get_ym_client()
            if ym_c is not None and raw_id:
                try:
                    objs = ym_c.tracks([raw_id]) or []
                    if objs:
                        tr = objs[0]
                        t_likes = getattr(tr, "likes_count", None)
                        if t_likes:
                            payload["likes"] = int(t_likes)
                        albs = getattr(tr, "albums", None) or []
                        if albs:
                            alb = albs[0]
                            if not payload["likes"] and getattr(alb, "likes_count", None):
                                payload["likes"] = int(alb.likes_count)
                                payload["note"] = "Лайки релиза в ЯМ · счётчик прослушиваний ЯМ скрыт"
                            yr = getattr(alb, "year", None)
                            if yr:
                                payload["year"] = str(yr)
                            gn = getattr(alb, "genre", None)
                            if gn:
                                payload["genre"] = str(gn)
                        if not payload["note"]:
                            payload["note"] = "Счётчик прослушиваний ЯМ скрыт API"
                except Exception as exc:
                    log.debug("YM track stats error (%s): %s", tid, exc)
            else:
                payload["note"] = "Счётчик прослушиваний ЯМ скрыт API"

        elif tid.startswith("free_"):
            payload["source"] = "free"
            payload["bitrate"] = "MP3 · Без VPN"
            payload["note"] = "Открытое зеркало MP3 без цензуры и VPN"

        elif tid.startswith("local_"):
            payload["note"] = "Локальный файл из офлайн-папки"

        else:
            # YouTube / YouTube Music
            yt_plays = 0
            yt_likes = 0
            try:
                song = get_ytm().get_song(tid) or {}
                vd = song.get("videoDetails") or {}
                if vd.get("viewCount"):
                    yt_plays = _parse_compact_count(vd.get("viewCount"))
                mf = (song.get("microformat") or {}).get("microformatDataRenderer") or {}
                pdate = str(mf.get("publishDate") or mf.get("uploadDate") or "").strip()
                if len(pdate) >= 4 and pdate[:4].isdigit():
                    payload["year"] = pdate[:4]
            except Exception as exc:
                log.debug("YTM get_song stats error (%s): %s", tid, exc)

            w_plays, w_likes = _fetch_yt_watch_likes_and_views(tid)
            payload["plays"] = max(yt_plays, w_plays)
            payload["likes"] = max(yt_likes, w_likes)
    except Exception as exc:
        log.debug("api_track_stats(%s) error: %s", tid, exc)

    cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL * 2)
    return jsonify(payload)


# ==============================================================================
# v8.2.22 — VPN-FREE DIRECT MP3 MIRRORS, UNCENSORED SEARCH & SIMILAR ARTISTS
# ==============================================================================

_free_url_lock = threading.Lock()
_free_stream_urls: dict[str, tuple[str, str]] = {}  # track_id -> (mp3_url, referer)

_FREE_MIRROR_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
}

_UNCENSORED_PENALTY_RE = re.compile(
    r"\b("
    r"clean|censored|radio\s*edit|edited|без\s*мата|цензур\w*|"
    r"minus|минус\w*|instrumental|инструментал\w*|karaoke|караоке|"
    r"sped\s*up|speed\s*up|slowed|reverb|nightcore|8d|"
    r"cover|кавер|acoustic|акустик\w*|remix|ремикс|bootleg|mashup|live|концерт|"
    r"ringtone|рингтон|фрагмент|отрывок|snippet|сниппет|tik\s*tok|тик\s*ток"
    r")\b",
    re.I,
)
_UNCENSORED_BOOST_RE = re.compile(
    r"\b(explicit|uncensored|без\s*цензур\w*|оригинал|original|полная\s*версия|full)\b",
    re.I,
)
_QUERY_CLEAN_NOISE_RE = re.compile(
    r"[\(\[]\s*(?:clean|censored|radio\s*edit|edited|explicit|uncensored|без\s*мата|без\s*цензуры|версия\s*без\s*мата)\s*[\)\]]",
    re.I,
)


def _register_free_stream_url(tid: str, mp3_url: str, referer: str = "") -> None:
    if not tid or not mp3_url:
        return
    with _free_url_lock:
        _free_stream_urls[tid] = (mp3_url, referer)
        if len(_free_stream_urls) > 600:
            for k in list(_free_stream_urls.keys())[:150]:
                _free_stream_urls.pop(k, None)


def _get_free_stream_url(tid: str, fallback_url: str = "") -> tuple[str, str]:
    with _free_url_lock:
        hit = _free_stream_urls.get(tid)
    if hit and hit[0]:
        return hit
    url = str(fallback_url or "").strip()
    if not url:
        try:
            with get_db() as conn:
                row = conn.execute("SELECT webpage_url FROM tracks WHERE id = ?", (tid,)).fetchone()
                if row and row["webpage_url"]:
                    url = str(row["webpage_url"]).strip()
        except Exception:
            pass
    if not url:
        return "", ""
    parsed = urllib.parse.urlparse(url)
    ref = f"{parsed.scheme}://{parsed.netloc}/" if parsed.scheme and parsed.netloc else ""
    return url, ref


def _search_hitmotop_tracks(query: str, limit: int = 16) -> list[dict]:
    """Поиск прямых MP3 на rus.hitmotop.com / mp3.hitmo.net (работает в РФ без VPN)."""
    tracks: list[dict] = []
    seen: set[str] = set()
    for host in ("https://rus.hitmotop.com", "https://mp3.hitmo.net"):
        try:
            r = HTTP_SESSION.get(
                f"{host}/search",
                params={"q": query},
                headers={**_FREE_MIRROR_HEADERS, "Referer": f"{host}/"},
                timeout=(3.5, 5.5),
            )
            if r.status_code != 200 or not r.text:
                continue
            body = r.text
            # Извлекаем блоки треков вместе с data-musmeta и длительностью
            item_blocks = re.findall(
                r'data-musmeta=([\'"])(\{.*?\})\1(.*?)(?=data-musmeta=|\Z)',
                body,
                flags=re.S,
            )
            for _qch, raw_json, tail in item_blocks:
                try:
                    meta = json.loads(_html.unescape(raw_json))
                except Exception:
                    continue
                if not isinstance(meta, dict):
                    continue
                mp3_url = str(meta.get("url") or "").strip()
                if not mp3_url:
                    continue
                if mp3_url.startswith("//"):
                    mp3_url = "https:" + mp3_url
                elif mp3_url.startswith("/"):
                    mp3_url = host + mp3_url
                if not mp3_url.startswith(("http://", "https://")):
                    continue
                title = _html.unescape(str(meta.get("title") or "").strip()) or "Без названия"
                artist = _html.unescape(str(meta.get("artist") or "").strip()) or "Неизвестный исполнитель"
                cover = str(meta.get("img") or "").strip()
                if cover.startswith("//"):
                    cover = "https:" + cover
                elif cover.startswith("/"):
                    cover = host + cover
                if cover.endswith("no-cover.png") or "/img/no-cover" in cover:
                    cover = ""

                dur = 0
                m_dur = re.search(r'track__fulltime[^>]*>\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*<', tail[:900])
                if m_dur:
                    dur = parse_duration_seconds(m_dur.group(1))

                tid = "free_" + hashlib.sha1(mp3_url.encode("utf-8")).hexdigest()[:14]
                if tid in seen:
                    continue
                seen.add(tid)
                _register_free_stream_url(tid, mp3_url, f"{host}/")
                tracks.append({
                    "id": tid,
                    "source": "free",
                    "title": title,
                    "artist": artist,
                    "album": "Без VPN · MP3",
                    "duration": dur,
                    "cover": cover,
                    "webpage_url": mp3_url,
                    "artist_id": "",
                    "album_id": "",
                    "uncensored_hint": True,
                })
                if len(tracks) >= limit:
                    break
            if tracks:
                return tracks
        except Exception as exc:
            log.debug("Hitmotop mirror (%s) skipped: %s", host, exc)
    return tracks


def _search_muzofond_tracks(query: str, limit: int = 14) -> list[dict]:
    """Поиск прямых MP3 на muzofond.fm / muzofond.org (работает в РФ без VPN)."""
    tracks: list[dict] = []
    seen: set[str] = set()
    q_enc = urllib.parse.quote(query.strip(), safe="")
    for host in ("https://muzofond.fm", "https://muzofond.org"):
        try:
            r = HTTP_SESSION.get(
                f"{host}/search/{q_enc}",
                headers={**_FREE_MIRROR_HEADERS, "Referer": f"{host}/"},
                timeout=(3.5, 5.5),
            )
            if r.status_code != 200 or not r.text:
                continue
            blocks = re.findall(r'<li[^>]+class="[^"]*item[^"]*"[^>]*>(.*?)</li>', r.text, flags=re.S | re.I)
            for blk in blocks:
                m_url = re.search(r'data-url="([^"]+)"', blk, flags=re.I)
                if not m_url:
                    continue
                mp3_url = _html.unescape(m_url.group(1).strip())
                if mp3_url.startswith("//"):
                    mp3_url = "https:" + mp3_url
                elif mp3_url.startswith("/"):
                    mp3_url = host + mp3_url
                if not mp3_url.startswith(("http://", "https://")):
                    continue
                m_art = re.search(r'class="[^"]*artist[^"]*"[^>]*>(.*?)</', blk, flags=re.S | re.I)
                m_trk = re.search(r'class="[^"]*track[^"]*"[^>]*>(.*?)</', blk, flags=re.S | re.I)
                m_dur = re.search(r'class="[^"]*duration[^"]*"[^>]*>\s*(\d{1,2}:\d{2})\s*<', blk, flags=re.S | re.I)
                artist = _html.unescape(re.sub(r"<[^>]+>", "", m_art.group(1)).strip()) if m_art else ""
                title = _html.unescape(re.sub(r"<[^>]+>", "", m_trk.group(1)).strip()) if m_trk else ""
                if not title and not artist:
                    continue
                dur = parse_duration_seconds(m_dur.group(1)) if m_dur else 0
                tid = "free_" + hashlib.sha1(mp3_url.encode("utf-8")).hexdigest()[:14]
                if tid in seen:
                    continue
                seen.add(tid)
                _register_free_stream_url(tid, mp3_url, f"{host}/")
                tracks.append({
                    "id": tid,
                    "source": "free",
                    "title": title or artist,
                    "artist": artist or "Неизвестный исполнитель",
                    "album": "Без VPN · MP3",
                    "duration": dur,
                    "cover": "",
                    "webpage_url": mp3_url,
                    "artist_id": "",
                    "album_id": "",
                    "uncensored_hint": True,
                })
                if len(tracks) >= limit:
                    break
            if tracks:
                return tracks
        except Exception as exc:
            log.debug("Muzofond mirror (%s) skipped: %s", host, exc)
    return tracks


def _search_mp3party_tracks(query: str, limit: int = 12) -> list[dict]:
    """Поиск прямых MP3 на mp3party.net (работает в РФ без VPN)."""
    tracks: list[dict] = []
    seen: set[str] = set()
    host = "https://mp3party.net"
    try:
        r = HTTP_SESSION.get(
            f"{host}/search",
            params={"q": query},
            headers={**_FREE_MIRROR_HEADERS, "Referer": f"{host}/"},
            timeout=(3.5, 5.5),
        )
        if r.status_code != 200 or not r.text:
            return []
        blocks = re.findall(r'<div[^>]+class="[^"]*track__item[^"]*"[^>]*>(.*?)</div>\s*</div>', r.text, flags=re.S | re.I)
        if not blocks:
            blocks = re.findall(r'data-js-url="([^"]+)"[^>]*data-js-artist="([^"]*)"[^>]*data-js-title="([^"]*)"', r.text, flags=re.I)
            for u, a, t in blocks:
                mp3_url = _html.unescape(u.strip())
                if mp3_url.startswith("/"):
                    mp3_url = host + mp3_url
                if not mp3_url.startswith(("http://", "https://")):
                    continue
                tid = "free_" + hashlib.sha1(mp3_url.encode("utf-8")).hexdigest()[:14]
                if tid in seen:
                    continue
                seen.add(tid)
                _register_free_stream_url(tid, mp3_url, f"{host}/")
                tracks.append({
                    "id": tid,
                    "source": "free",
                    "title": _html.unescape(t.strip()) or "Без названия",
                    "artist": _html.unescape(a.strip()) or "Неизвестный исполнитель",
                    "album": "Без VPN · MP3",
                    "duration": 0,
                    "cover": "",
                    "webpage_url": mp3_url,
                    "artist_id": "",
                    "album_id": "",
                    "uncensored_hint": True,
                })
                if len(tracks) >= limit:
                    break
            return tracks
        for blk in blocks:
            m_url = re.search(r'(?:data-js-url|data-url|href)="([^"]+\.mp3[^"]*)"', blk, flags=re.I)
            if not m_url:
                continue
            mp3_url = _html.unescape(m_url.group(1).strip())
            if mp3_url.startswith("/"):
                mp3_url = host + mp3_url
            m_a = re.search(r'data-js-artist="([^"]+)"', blk, flags=re.I)
            m_t = re.search(r'data-js-title="([^"]+)"', blk, flags=re.I)
            artist = _html.unescape(m_a.group(1).strip()) if m_a else "Неизвестный исполнитель"
            title = _html.unescape(m_t.group(1).strip()) if m_t else "Без названия"
            tid = "free_" + hashlib.sha1(mp3_url.encode("utf-8")).hexdigest()[:14]
            if tid in seen:
                continue
            seen.add(tid)
            _register_free_stream_url(tid, mp3_url, f"{host}/")
            tracks.append({
                "id": tid,
                "source": "free",
                "title": title,
                "artist": artist,
                "album": "Без VPN · MP3",
                "duration": 0,
                "cover": "",
                "webpage_url": mp3_url,
                "artist_id": "",
                "album_id": "",
                "uncensored_hint": True,
            })
            if len(tracks) >= limit:
                break
    except Exception as exc:
        log.debug("mp3party mirror skipped: %s", exc)
    return tracks


def _free_search_tracks(query: str, limit: int = 20) -> list[dict]:
    """Параллельный поиск по открытым MP3-зеркалам, работающим в РФ без VPN."""
    q = str(query or "").strip()
    if not q:
        return []
    futs = [
        _search_pool.submit(_search_hitmotop_tracks, q, limit),
        _search_pool.submit(_search_muzofond_tracks, q, min(14, limit)),
        _search_pool.submit(_search_mp3party_tracks, q, min(12, limit)),
    ]
    out: list[dict] = []
    seen_ids: set[str] = set()
    seen_fps: set[str] = set()
    for fut in futs:
        try:
            items = fut.result(timeout=6.5) or []
            for t in items:
                tid = str(t.get("id") or "")
                if not tid or tid in seen_ids:
                    continue
                fp = _wave_track_fingerprint(t.get("artist") or "", t.get("title") or "")
                if fp and fp in seen_fps:
                    continue
                seen_ids.add(tid)
                if fp:
                    seen_fps.add(fp)
                out.append(t)
        except Exception:
            continue
    return out[:limit]


def _build_uncensored_query_variants(query: str, artist: str = "", title: str = "") -> list[str]:
    """Строит варианты запроса для поиска незацензуренных треков (включая опечатки и строчки из песен)."""
    raw = _QUERY_CLEAN_NOISE_RE.sub("", str(query or "")).strip()
    raw = re.sub(r"[*•]+", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()

    variants: list[str] = []

    def _add(v: str) -> None:
        v = re.sub(r"\s+", " ", str(v or "")).strip(" -–—")
        if v and len(v) >= 2 and v.lower() not in {x.lower() for x in variants}:
            variants.append(v)

    if artist and title:
        clean_t = _QUERY_CLEAN_NOISE_RE.sub("", title).strip()
        clean_a = re.split(r",|&|feat\.?|ft\.?", artist, maxsplit=1, flags=re.I)[0].strip()
        _add(f"{clean_a} {clean_t}")
        _add(f"{clean_a} {clean_t} без цензуры")
        _add(f"{clean_a} {clean_t} explicit")
    if raw:
        _add(raw)
        low = raw.lower().replace("ё", "е")
        # Частые опечатки / поиск по строчке песни (пример: «В мой траве 25 тгк» -> «В этой траве 25 тгк», «Люби меня как Троеточие» -> «Троеточие Люби меня»)
        if "в мой траве" in low:
            _add(re.sub(r"в\s+мой\s+траве", "в этой траве", raw, flags=re.I))
            _add(re.sub(r"в\s+мой\s+траве", "в моей траве", raw, flags=re.I))
        if "25 тгк" in low or "25тгк" in low:
            _add("25 тгк")
            _add("в этой траве 25 тгк")
        if "троеточие" in low and "люби меня" in low:
            _add("Троеточие Люби меня")
            _add("Троеточие Люби меня как")
        # Укороченный вариант без лишних предлогов/слов для точного попадания на MP3-зеркалах
        words = [w for w in re.findall(r"[a-zа-яё0-9]+", low) if len(w) >= 2]
        if len(words) >= 4:
            _add(" ".join(words[:3]))
            _add(" ".join(words[-3:]))
        _add(f"{raw} без цензуры")

    return variants[:5]


def _score_uncensored_candidate(track: dict, query: str, artist_hint: str = "", title_hint: str = "") -> float:
    """Ранжирует кандидаты: выше оригиналы без цензуры и рабочие без VPN, ниже clean/минус/sped-up."""
    ttl = str(track.get("title") or "")
    art = str(track.get("artist") or "")
    combined = f"{art} {ttl}"
    score = _track_matches_query_relevance(track, query)
    if artist_hint or title_hint:
        score = max(score, _track_matches_query_relevance(track, f"{artist_hint} {title_hint}".strip()))

    src = str(track.get("source") or "")
    # Зеркала без VPN и ЯМ получают приоритет доступности в РФ
    if src == "free":
        score += 24.0
    elif src == "ym":
        score += 18.0
    elif src == "sc":
        score += 10.0

    if _UNCENSORED_BOOST_RE.search(combined) or track.get("explicit"):
        score += 26.0
    if _UNCENSORED_PENALTY_RE.search(combined):
        score -= 75.0

    dur = int(track.get("duration") or 0)
    if 65 <= dur <= 420:
        score += 8.0
    elif 0 < dur < 45:
        score -= 40.0  # Сниппеты / рингтоны вниз

    return score


def _search_uncensored_versions(
    query: str,
    artist: str = "",
    title: str = "",
    limit: int = 24,
) -> list[dict]:
    """Ищет полные версии трека без цензуры с приоритетом источников, работающих в РФ без VPN."""
    variants = _build_uncensored_query_variants(query, artist=artist, title=title)
    if not variants:
        return []

    primary_q = variants[0]
    pool: list[dict] = []
    futs = []

    # 1. Прямые MP3-зеркала (без VPN) по основным вариантам запроса
    for vq in variants[:3]:
        futs.append(("free", _search_pool.submit(_free_search_tracks, vq, 16)))

    # 2. Яндекс Музыка (работает без VPN) — проверяем наличие невырезанной / explicit-версии
    ym_c = get_ym_client()
    if ym_c is not None:
        def _ym_explicit_search(q_str: str) -> list[dict]:
            hits = search_ym_tracks(q_str, limit=12) or []
            # Пытаемся подтянуть флаг explicit из API ЯМ при поиске без цензуры
            try:
                raw_ids = [t["id"][3:].split(":")[0] for t in hits[:8] if str(t.get("id", "")).startswith("ym_")]
                if raw_ids:
                    objs = ym_c.tracks(raw_ids) or []
                    exp_map = {}
                    for obj in objs:
                        oid = str(getattr(obj, "id", "") or "")
                        cw = str(getattr(obj, "content_warning", "") or "").lower()
                        exp_map[oid] = (cw == "explicit")
                    for t in hits:
                        rid = t["id"][3:].split(":")[0] if str(t.get("id", "")).startswith("ym_") else ""
                        if rid in exp_map and exp_map[rid]:
                            t["explicit"] = True
            except Exception:
                pass
            return hits

        futs.append(("ym", _search_pool.submit(_ym_explicit_search, primary_q)))
        if len(variants) > 1 and variants[1].lower() != primary_q.lower():
            futs.append(("ym", _search_pool.submit(_ym_explicit_search, variants[1])))

    # 3. Если пользователь ищет по строчке песни — пробуем быстро опознать трек через LRCLIB (2.5с таймаут)
    if not artist and len(primary_q.split()) >= 3:
        def _lyric_resolve_and_free(q_str: str) -> list[dict]:
            try:
                r = HTTP_SESSION.get("https://lrclib.net/api/search", params={"q": q_str}, timeout=(2.0, 2.5))
                if r.status_code == 200:
                    arr = r.json()
                    if isinstance(arr, list) and arr:
                        top = arr[0]
                        t_name = str(top.get("trackName") or "").strip()
                        a_name = str(top.get("artistName") or "").strip()
                        if t_name and a_name:
                            return _free_search_tracks(f"{a_name} {t_name}", limit=10)
            except Exception:
                pass
            return []

        futs.append(("free_lyr", _search_pool.submit(_lyric_resolve_and_free, primary_q)))

    # 4. Быстрый резерв SC и YTM с коротким таймаутом (3.5с), чтобы БЕЗ VPN поиск никогда не тормозил!
    futs.append(("sc", _search_pool.submit(_sc_search_tracks_resilient, primary_q, 10)))
    futs.append(("ytm", _search_pool.submit(_ytm_search_safe, get_ytm(), f"{primary_q} original", "songs", 8)))

    for kind, fut in futs:
        t_out = 6.0 if kind in ("free", "ym") else 3.5
        try:
            items = fut.result(timeout=t_out) or []
            if kind == "ytm":
                for it in items:
                    t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                    if t:
                        pool.append(t)
            else:
                pool.extend(items)
        except Exception:
            continue

    # Дедупликация и ранжирование (с сохранением разных источников одного трека: БЕЗ ВПН + ЯМ + SC)
    dedup: list[dict] = []
    seen_ids: set[str] = set()
    seen_src_fp: set[tuple[str, str]] = set()
    for t in pool:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tid = str(t["id"])
        if tid in seen_ids:
            continue
        src = str(t.get("source") or "ytm")
        fp = _wave_track_fingerprint(t.get("artist") or "", t.get("title") or "")
        if fp and (src, fp) in seen_src_fp:
            continue
        seen_ids.add(tid)
        if fp:
            seen_src_fp.add((src, fp))
        dedup.append(t)

    scored = [
        (_score_uncensored_candidate(t, primary_q, artist_hint=artist, title_hint=title), idx, t)
        for idx, t in enumerate(dedup)
    ]
    scored.sort(key=lambda kv: (kv[0], -kv[1]), reverse=True)
    result = [x[2] for x in scored[:limit]]
    save_tracks_bulk(result)
    return result


@app.route("/api/track/uncensored")
def api_track_uncensored():
    """Ищет незацензуренную версию трека (работает без VPN через прямые MP3-зеркала + ЯМ + SC/YTM)."""
    q = request.args.get("q", "").strip()
    title = request.args.get("title", "").strip()
    artist = request.args.get("artist", "").strip()
    if not q:
        q = f"{artist} {title}".strip()
    if not q:
        return jsonify({"ok": False, "tracks": [], "error": "Укажи название трека"}), 400
    cache_key = f"uncensored_v1:{q.lower()}:{artist.lower()}:{title.lower()}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)
    tracks = _search_uncensored_versions(q, artist=artist, title=title, limit=24)
    payload = {"ok": True, "query": q, "tracks": tracks}
    if tracks:
        cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
    return jsonify(payload)


def _enrich_similar_artists(
    artist_name: str,
    artist_id: str,
    source: str,
    existing_similar: list[dict] | None = None,
    tracks: list[dict] | None = None,
    limit: int = 10,
) -> list[dict]:
    """Гарантирует блок «Похожие исполнители» у любого автора (ЯМ, YTM, SoundCloud), работает и без VPN."""
    clean_name = str(artist_name or "").strip()
    self_skel = _artist_skeleton(clean_name, strip_suffixes=True)
    candidates: list[dict] = []

    def _push_artist(a: dict | None) -> None:
        if not isinstance(a, dict) or not a.get("id") or not a.get("name"):
            return
        aid = str(a["id"])
        aname = str(a["name"]).strip()
        if aid == str(artist_id):
            return
        askel = _artist_skeleton(aname, strip_suffixes=True)
        if not askel or (self_skel and askel == self_skel):
            return
        candidates.append(a)

    for a in existing_similar or []:
        _push_artist(a)

    # 1. Кросс-обогащение из Яндекс Музыки (работает в РФ без VPN!)
    ym_c = get_ym_client()
    if len(candidates) < 8 and ym_c is not None and clean_name:
        try:
            ym_aid = str(artist_id)[3:] if str(artist_id).startswith("ym_") else ""
            if not ym_aid:
                ym_aid, _ = resolve_ym_artist_id_for_wave(ym_c, "", clean_name)
            if ym_aid:
                brief = ym_c.artists_brief_info(ym_aid)
                sim_list = getattr(brief, "similar_artists", None) or []
                for sa in sim_list[:14]:
                    sid = getattr(sa, "id", None)
                    sname = getattr(sa, "name", None)
                    if not sid or not sname:
                        continue
                    cov_uri = getattr(getattr(sa, "cover", None), "uri", None)
                    cov = f"https://{cov_uri.replace('%%', '400x400')}" if cov_uri else ""
                    cnts = getattr(sa, "counts", None)
                    tc = int(getattr(cnts, "tracks", 0) or 0) if cnts else 0
                    _push_artist({
                        "id": f"ym_{sid}",
                        "source": "ym",
                        "name": str(sname),
                        "cover": cov,
                        "subscribers": f"{tc} треков · ЯМ" if tc else "Похожий · ЯМ",
                    })

                # Если в brief_info мало похожих — добираем из Моей волны по этому артисту!
                if len(candidates) < 6:
                    wave_tracks = fetch_ym_station_batch(
                        ym_c,
                        station=f"artist:{ym_aid}",
                        limit=14,
                        max_per_artist=1,
                    ) or []
                    wave_aids: list[str] = []
                    for wt in wave_tracks:
                        waid = str(wt.get("artist_id") or "")
                        if waid.startswith("ym_") and waid[3:].isdigit() and waid[3:] != str(ym_aid):
                            if waid[3:] not in wave_aids:
                                wave_aids.append(waid[3:])
                    if wave_aids:
                        try:
                            a_objs = ym_c.artists(wave_aids[:8]) or []
                            for sa in a_objs:
                                sid = getattr(sa, "id", None)
                                sname = getattr(sa, "name", None)
                                if not sid or not sname:
                                    continue
                                cov_uri = getattr(getattr(sa, "cover", None), "uri", None)
                                cov = f"https://{cov_uri.replace('%%', '400x400')}" if cov_uri else ""
                                cnts = getattr(sa, "counts", None)
                                tc = int(getattr(cnts, "tracks", 0) or 0) if cnts else 0
                                _push_artist({
                                    "id": f"ym_{sid}",
                                    "source": "ym",
                                    "name": str(sname),
                                    "cover": cov,
                                    "subscribers": f"{tc} треков · ЯМ" if tc else "Похожий · ЯМ",
                                })
                        except Exception:
                            pass
        except Exception as exc:
            log.debug("YM similar artists enrich skipped (%s): %s", clean_name, exc)

    # 2. Соавторы (фиты) из треков самого артиста (очень точно для русского рэпа / андеграунда!)
    if len(candidates) < 8 and tracks:
        collab_names: list[str] = []
        seen_c: set[str] = set()
        for t in tracks[:24]:
            art_str = str(t.get("artist") or "")
            for part in re.split(r",|&|feat\.?|ft\.?|×|\bx\b", art_str, flags=re.I):
                p = part.strip()
                psk = _artist_skeleton(p, strip_suffixes=True)
                if p and psk and psk != self_skel and psk not in seen_c:
                    seen_c.add(psk)
                    collab_names.append(p)
                if len(collab_names) >= 6:
                    break
            if len(collab_names) >= 6:
                break

        if collab_names:
            def _resolve_collab(cname: str) -> dict | None:
                if ym_c is not None:
                    try:
                        hits = search_ym_artists(cname, limit=2) or []
                        if hits:
                            return hits[0]
                    except Exception:
                        pass
                try:
                    yh = _ytm_search_safe(get_ytm(), cname, "artists", 2)
                    if yh:
                        na = normalize_ytm_artist(yh[0])
                        if na:
                            na["source"] = "ytm"
                            return na
                except Exception:
                    pass
                return None

            futs = [_search_pool.submit(_resolve_collab, cn) for cn in collab_names[:5]]
            for fut in futs:
                try:
                    res_a = fut.result(timeout=3.5)
                    if res_a:
                        _push_artist(res_a)
                except Exception:
                    continue

    # 3. Если всё ещё меньше 5 (например, без токена ЯМ) — подбираем похожих в YTM / SC
    if len(candidates) < 5 and clean_name:
        try:
            yh = _ytm_search_safe(get_ytm(), clean_name, "artists", 8)
            for it in yh:
                na = normalize_ytm_artist(it)
                if na:
                    na["source"] = "ytm"
                    _push_artist(na)
        except Exception:
            pass

    ranked = _dedupe_and_rank_artists(candidates, "", limit * 2)
    final: list[dict] = []
    for a in ranked:
        if str(a.get("id")) == str(artist_id):
            continue
        askel = _artist_skeleton(str(a.get("name") or ""), strip_suffixes=True)
        if self_skel and askel == self_skel:
            continue
        final.append(a)
        if len(final) >= limit:
            break
    return final


@app.route("/api/search")
def api_search():
    q = request.args.get("q", "").strip()
    tab = request.args.get("tab", "all").strip().lower()
    empty_resp = {
        "tracks": [],
        "ym_tracks": [],
        "sc_tracks": [],
        "free_tracks": [],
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
    cache_key = f"search_v89:{tab}:{int(ym_active)}:{q.lower()}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    ytm = get_ytm()
    res = {k: [] for k in empty_resp}

    def _collect_track_artist_boost(tracks_list: list[dict]) -> tuple[dict[str, float], list[dict]]:
        """Находит artist_id из топ-треков выдачи, чтобы настоящий автор хитов (как VILLIAN в ДИНАСТИЯ) всегда был №1."""
        boost: dict[str, float] = {}
        extra_ym_ids: list[str] = []
        q_clean = _artist_skeleton(q, strip_suffixes=True)
        for pos, tr in enumerate((tracks_list or [])[:12]):
            if not isinstance(tr, dict):
                continue
            aid = str(tr.get("artist_id") or "").strip()
            if not aid:
                continue
            w = max(14.0, 68.0 - pos * 6.0)
            boost[aid] = boost.get(aid, 0.0) + w
            # Если артист из топ-треков ЯМ совпадает с запросом — запомним его ID на случай, если ЯМ не вернула его в коротком списке артистов
            if aid.startswith("ym_") and q_clean:
                art_str = str(tr.get("artist") or "")
                parts = [p.strip() for p in re.split(r",|&|feat\.?|ft\.?", art_str, flags=re.I) if p.strip()]
                if any(_artist_skeleton(p, strip_suffixes=True) == q_clean for p in parts):
                    raw_id = aid[3:]
                    if raw_id.isdigit() and raw_id not in extra_ym_ids:
                        extra_ym_ids.append(raw_id)
        extra_arts: list[dict] = []
        if extra_ym_ids and ym_active:
            try:
                ym_c = get_ym_client()
                if ym_c is not None:
                    objs = ym_c.artists(extra_ym_ids[:4]) or []
                    for obj in objs:
                        oid = getattr(obj, "id", None)
                        oname = getattr(obj, "name", None)
                        if not oid or not oname:
                            continue
                        cov_uri = getattr(getattr(obj, "cover", None), "uri", None)
                        cov = f"https://{cov_uri.replace('%%', '400x400')}" if cov_uri else ""
                        cnts = getattr(obj, "counts", None)
                        tc = int(getattr(cnts, "tracks", 0) or 0) if cnts else 0
                        ac = int(getattr(cnts, "direct_albums", 0) or 0) if cnts else 0
                        sub = f"{tc} треков · {ac} релизов" if tc else "Яндекс Музыка"
                        extra_arts.append({
                            "id": f"ym_{oid}",
                            "source": "ym",
                            "name": str(oname),
                            "cover": cov,
                            "subscribers": sub,
                        })
            except Exception as _exc:
                log.debug("Extra YM track-artist lookup error: %s", _exc)
        return boost, extra_arts

    def _merge_artists(
        ym_list: list[dict],
        ytm_list: list[dict],
        sc_list: list[dict],
        limit: int,
        tracks_hint: list[dict] | None = None,
    ) -> list[dict]:
        boost, extra_ym = _collect_track_artist_boost(tracks_hint or [])
        combined: list[dict] = []
        for src_list, default_src in ((extra_ym, "ym"), (ym_list, "ym"), (ytm_list, "ytm"), (sc_list, "sc")):
            for a in src_list or []:
                if isinstance(a, dict) and a.get("id") and a.get("name"):
                    item = dict(a)
                    item.setdefault("source", default_src)
                    combined.append(item)
        return _dedupe_and_rank_artists(combined, q, limit, boost_artist_ids=boost)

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
        if tab == "uncensored":
            res["free_tracks"] = _search_uncensored_versions(q, limit=24)
        elif tab == "ym":
            if not ym_active:
                res["error"] = get_ym_error() or "Добавьте токен Яндекс Музыки в настройках (⚙)"
                return jsonify(res)
            ym_data = search_ym_all(q, track_limit=28, artist_limit=10, album_limit=10)
            res["ym_tracks"] = ym_data["tracks"]
            res["artists"] = _merge_artists(ym_data["artists"], [], [], 8, tracks_hint=ym_data["tracks"])
            res["albums"] = ym_data["albums"]
        elif tab == "sc":
            f_sc_t = _search_pool.submit(_sc_search_tracks_resilient, q, 28)
            f_sc_a = _search_pool.submit(_sc_search_artists_resilient, q, 10)
            try:
                res["sc_tracks"] = _rank_and_filter_search_tracks(f_sc_t.result(timeout=18), q, strict=False)
            except Exception:
                res["sc_tracks"] = []
            try:
                res["artists"] = _dedupe_and_rank_artists(f_sc_a.result(timeout=14), q, 8)
            except Exception:
                res["artists"] = []
        elif tab == "tracks":
            f_songs = _search_pool.submit(_ytm_search_safe, ytm, q, "songs", 24)
            f_vids = _search_pool.submit(_ytm_search_safe, ytm, q, "videos", 10)
            seen = set()
            raw_ytm: list[dict] = []
            for it in f_songs.result(timeout=12) + f_vids.result(timeout=12):
                t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                if t and t["id"] not in seen:
                    seen.add(t["id"])
                    raw_ytm.append(t)
            res["tracks"] = _rank_and_filter_search_tracks(raw_ytm, q, strict=False)
        elif tab == "artists":
            f_ytm = _search_pool.submit(_ytm_search_safe, ytm, q, "artists", 14)
            f_sc = _search_pool.submit(_sc_search_artists_resilient, q, 8)
            f_ym_t = _search_pool.submit(search_ym_tracks, q, 8) if ym_active else None
            ym_arts = search_ym_artists(q, limit=12) if ym_active else []
            ym_hint_tracks = []
            if f_ym_t is not None:
                try:
                    ym_hint_tracks = f_ym_t.result(timeout=6) or []
                except Exception:
                    ym_hint_tracks = []
            sc_arts = []
            ytm_arts = []
            try:
                sc_arts = f_sc.result(timeout=10)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
            try:
                for it in f_ytm.result(timeout=10):
                    a = normalize_ytm_artist(it)
                    if a:
                        a["source"] = "ytm"
                        ytm_arts.append(a)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
            res["artists"] = _merge_artists(ym_arts, ytm_arts, sc_arts, 12, tracks_hint=ym_hint_tracks)
        elif tab == "albums":
            f_ytm = _search_pool.submit(_ytm_search_safe, ytm, q, "albums", 16)
            ym_albs = search_ym_albums(q, limit=14) if ym_active else []
            ytm_albs = []
            try:
                for it in f_ytm.result(timeout=10):
                    al = normalize_ytm_album(it)
                    if al:
                        al["source"] = "ytm"
                        ytm_albs.append(al)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
            res["albums"] = _merge_albums(ym_albs, ytm_albs, 20)
        else:
            futs = {
                "ytm_songs": _search_pool.submit(_ytm_search_safe, ytm, q, "songs", 14),
                "ytm_art": _search_pool.submit(_ytm_search_safe, ytm, q, "artists", 6),
                "ytm_alb": _search_pool.submit(_ytm_search_safe, ytm, q, "albums", 8),
                "sc_tracks": _search_pool.submit(_sc_search_tracks_resilient, q, 10),
                "sc_art": _search_pool.submit(_sc_search_artists_resilient, q, 4),
                "free_tracks": _search_pool.submit(_free_search_tracks, q, 10),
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
                except Exception as _exc:
                    log.debug("Игнорируемое исключение: %s", _exc)

            sc_arts = []
            try:
                res["sc_tracks"] = _rank_and_filter_search_tracks(futs["sc_tracks"].result(timeout=10), q, strict=False)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
            try:
                sc_arts = futs["sc_art"].result(timeout=8)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

            seen = set()
            try:
                raw_all_ytm: list[dict] = []
                for it in futs["ytm_songs"].result(timeout=10):
                    t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                    if t and t["id"] not in seen:
                        seen.add(t["id"])
                        raw_all_ytm.append(t)
                res["tracks"] = _rank_and_filter_search_tracks(raw_all_ytm, q, strict=False)[:10]
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

            ytm_arts = []
            try:
                for it in futs["ytm_art"].result(timeout=10):
                    a = normalize_ytm_artist(it)
                    if a:
                        a["source"] = "ytm"
                        ytm_arts.append(a)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

            ytm_albs = []
            try:
                for it in futs["ytm_alb"].result(timeout=10):
                    al = normalize_ytm_album(it)
                    if al:
                        al["source"] = "ytm"
                        ytm_albs.append(al)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

            try:
                res["free_tracks"] = _rank_and_filter_search_tracks(futs["free_tracks"].result(timeout=6), q, strict=False)[:8]
            except Exception as _exc:
                log.debug("Free mirror search skipped: %s", _exc)

            res["artists"] = _merge_artists(ym_arts, ytm_arts, sc_arts, 6, tracks_hint=res["ym_tracks"] + res["tracks"] + res["sc_tracks"])
            res["albums"] = _merge_albums(ym_albs, ytm_albs, 10)
    except Exception as e:
        res["error"] = f"Ошибка поиска: {e}"
        return jsonify(res)

    save_tracks_bulk(res["tracks"] + res["sc_tracks"] + res["free_tracks"])
    if res["tracks"] or res["ym_tracks"] or res["sc_tracks"] or res["free_tracks"] or res["artists"] or res["albums"]:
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
        sc_hits = _sc_search_artists_resilient(primary, limit=5)
        best_sc_payload = None
        for hit in sc_hits[:3]:
            hid = str(hit.get("id") or "")
            if not hid.startswith("sc_"):
                continue
            payload = _sc_fetch_artist_page_resilient(hid[3:], name_hint=hit.get("name") or primary)
            if payload.get("tracks"):
                return jsonify(payload)
            if best_sc_payload is None:
                best_sc_payload = payload
        sc_tracks = _rank_and_filter_search_tracks(_sc_search_tracks_resilient(primary, limit=28), primary, strict=True)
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
                    "similar_artists": _enrich_similar_artists(primary, "", "sc", tracks=sc_tracks),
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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    return jsonify({"error": f"Исполнитель «{primary}» не найден"}), 404


@app.route("/api/artist/<artist_id>")
def api_artist(artist_id: str):
    prefer_ym = request.args.get("prefer_ym") == "1"
    name_hint = request.args.get("name", "").strip()
    cache_key = f"artist_v89:{artist_id}:{int(prefer_ym)}"
    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    # 1. Прямой артист Яндекс Музыки (ym_<id>) -> 100% 320k треки, альбомы и похожие авторы!
    if artist_id.startswith("ym_"):
        try:
            payload = fetch_ym_artist_page(artist_id[3:])
            payload["similar_artists"] = _enrich_similar_artists(
                payload.get("name") or name_hint,
                payload.get("id") or artist_id,
                "ym",
                existing_similar=payload.get("similar_artists") or [],
                tracks=payload.get("tracks") or [],
            )
            cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
            return jsonify(payload)
        except Exception as e:
            return jsonify({"error": f"Не удалось загрузить артиста ЯМ: {e}"}), 502

    # 2. Прямой артист SoundCloud (sc_<id>) -> треки из SoundCloud + похожие авторы!
    if artist_id.startswith("sc_"):
        try:
            payload = _sc_fetch_artist_page_resilient(artist_id[3:], name_hint=name_hint)
            payload["similar_artists"] = _enrich_similar_artists(
                payload.get("name") or name_hint,
                payload.get("id") or artist_id,
                "sc",
                existing_similar=payload.get("similar_artists") or [],
                tracks=payload.get("tracks") or [],
            )
            if payload.get("tracks"):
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
                payload["similar_artists"] = _enrich_similar_artists(
                    payload.get("name") or name_hint,
                    payload.get("id") or f"ym_{ym_aid}",
                    "ym",
                    existing_similar=payload.get("similar_artists") or [],
                    tracks=payload.get("tracks") or [],
                )
                cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
                return jsonify(payload)
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

    try:
        data = get_ytm().get_artist(artist_id) or {}
        name = data.get("name") or name_hint or "Артист"
        cover = best_thumbnail(data.get("thumbnails"))
        description = data.get("description") or ""
        subscribers = str(data.get("subscribers") or "")

        tracks = []
        songs_block = data.get("songs") or {}
        for it in songs_block.get("results") or []:
            t = _attach_ytm_inline_views(normalize_ytm_track(it, fallback_cover=cover), it)
            if t:
                tracks.append(t)
        _fill_missing_ytm_durations(
            tracks,
            songs_browse_id=str(songs_block.get("browseId") or ""),
            max_song_lookups=12,
        )

        albums = []
        for sec_key in ("albums", "singles"):
            sec = data.get(sec_key) or {}
            for it in sec.get("results") or []:
                al = normalize_ytm_album(it)
                if al:
                    al["source"] = "ytm"
                    albums.append(al)

        ytm_related = []
        rel_block = data.get("related") or {}
        for it in rel_block.get("results") or []:
            ra = normalize_ytm_artist(it)
            if ra:
                ra["source"] = "ytm"
                ytm_related.append(ra)

        similar_artists = _enrich_similar_artists(
            name,
            artist_id,
            "ytm",
            existing_similar=ytm_related,
            tracks=tracks,
        )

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
            "similar_artists": similar_artists,
        }
        cache_set(_data_cache, cache_key, payload, DATA_CACHE_TTL)
        return jsonify(payload)
    except Exception as e:
        return jsonify({"error": f"Не удалось загрузить артиста: {e}"}), 502


@app.route("/api/album/<album_id>")
def api_album(album_id: str):
    cache_key = f"album_v88:{album_id}"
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
            t = _attach_ytm_inline_views(normalize_ytm_track(it, fallback_cover=cover, fallback_album=title), it)
            if t:
                if not t["artist"] or t["artist"] == "Неизвестный исполнитель":
                    t["artist"] = artist_name
                tracks.append(t)

        _fill_missing_ytm_durations(tracks, max_song_lookups=10)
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

    if not video_id:
        return jsonify({"tracks": [], "error": "Не удалось подобрать стартовый трек для Волны"})

    try:
        wp = ytm.get_watch_playlist(videoId=video_id, limit=max(limit * 3, 28), radio=True) or {}
        raw_tracks = wp.get("tracks") or []
        scored = []
        seen = set(excluded)
        for idx_r, it in enumerate(raw_tracks):
            t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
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
                    t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                    if t and t["id"] not in seen:
                        seen.add(t["id"])
                        scored.append((t, 5.0 + random.uniform(0, 2.0)))
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

        scored.sort(key=lambda x: x[1], reverse=True)
        tracks = enforce_artist_variety([t for t, _ in scored], max_per_artist=2, limit=limit)

        save_tracks_bulk(tracks)
        vibe = [a["name"] for a in profile["top_artists"][:3]]
        return jsonify({"tracks": tracks, "seed": video_id, "vibe_artists": vibe})
    except Exception as e:
        return jsonify({"tracks": [], "error": f"Ошибка Волны: {e}"}), 502


_LYR_SECTION_RE = re.compile(
    r"^\s*[\[\(]?\s*(?:"
    r"интро|intro|куплет|verse|припев|chorus|предприпев|преприпев|pre-?chorus|"
    r"постприпев|post-?chorus|бридж|bridge|аутро|outro|переход|интерлюдия|interlude|"
    r"соло|solo|скит|skit|хук|hook|дроп|drop|финал|концовка|проигрыш|инструментал|instrumental|"
    r"часть|part"
    r")(?:\s*[\d#№:.\-\w\sа-яё]{0,36})?\s*[\]\)]?\s*:?\s*$",
    re.I,
)
_LYR_VOWEL_RE = re.compile(r"[аеёиоуыэюяaeiouy]", re.I)
_LYR_SPEED_CLEAN_RE = re.compile(
    r"\s*[\(\[](?:sped\s*up|speed\s*up|slowed(?:\s*\+\s*reverb)?|reverb|remix|"
    r"nightcore|official\s*(?:music\s*)?(?:video|audio|lyric\s*video)|audio|lyrics?|"
    r"visualizer|hd|hq|4k|explicit|clean|prod\.[^\)\]]*|feat\.[^\)\]]*|ft\.[^\)\]]*)[\)\]]",
    re.I,
)


def _clean_web_lyrics_text(raw: str) -> str:
    txt = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")
    txt = re.sub(r"^\s*\d+\s+Contributors?[^\n]*Lyrics\s*", "", txt, flags=re.I)
    txt = re.sub(r"You might also like", "\n", txt, flags=re.I)
    txt = re.sub(r"\d*\s*Embed\s*$", "", txt, flags=re.I)
    txt = re.sub(r"See [^\n]{1,60} LiveGet tickets[^\n]*", "", txt, flags=re.I)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt.strip()


def _detect_speed_variant_factor(title: str) -> float:
    low = str(title or "").lower()
    if any(k in low for k in ("sped up", "speed up", "nightcore", "speedup")):
        return 1.22
    if "slowed" in low:
        return 0.84
    return 1.0


def _scale_lrc_for_speed_variant(
    lines: list[dict], lrc_dur: float, actual_dur: float, raw_title: str
) -> list[dict]:
    """Подгоняет тайминги оригинального LRC под Sped Up / Slowed версию трека."""
    if not lines:
        return lines
    factor = _detect_speed_variant_factor(raw_title)
    ratio = 1.0
    if lrc_dur > 20 and actual_dur > 20:
        r = actual_dur / lrc_dur
        if factor != 1.0 and 0.62 <= r <= 1.48:
            ratio = r
        elif abs(r - 1.0) > 0.08 and 0.72 <= r <= 1.38 and factor != 1.0:
            ratio = r
    elif factor != 1.0:
        ratio = 1.0 / factor

    if abs(ratio - 1.0) < 0.03:
        return lines
    return [
        {**ln, "time": round(max(0.0, float(ln["time"]) * ratio), 3)}
        for ln in lines
    ]


def _build_smart_auto_sync_lines(lyrics_text: str, duration: int | float, title: str = "") -> list[dict]:
    """Умный авто-такт 2.0: учитывает слоги, слова, пунктуацию, паузы между куплетами и секции [Куплет]/[Припев]."""
    cleaned = _clean_web_lyrics_text(lyrics_text)
    if not cleaned:
        return []
    raw_lines = cleaned.split("\n")

    items: list[dict] = []
    pending_gap = 0.0
    has_intro_tag = False
    has_outro_tag = False

    for raw_ln in raw_lines:
        ln = re.sub(r"\s+", " ", raw_ln).strip()
        if not ln:
            pending_gap = min(2.4, pending_gap + 1.15)
            continue
        is_sec = bool(_LYR_SECTION_RE.match(ln)) or (ln.startswith("[") and ln.endswith("]") and len(ln) <= 44)
        if is_sec:
            low = ln.lower()
            if not items and ("интро" in low or "intro" in low):
                has_intro_tag = True
            if "аутро" in low or "outro" in low:
                has_outro_tag = True
            if items:
                pending_gap = max(pending_gap, 1.35)
            items.append({
                "text": ln.strip("[]() ").strip() if len(ln) <= 44 else ln,
                "is_section": True,
                "gap_before": pending_gap,
                "weight": 0.45,
            })
            pending_gap = 0.0
            continue

        vowels = len(_LYR_VOWEL_RE.findall(ln))
        words = len(re.findall(r"[\wа-яё]+", ln, re.I))
        punct_pause = len(re.findall(r"[,;:—–\-!?…]|\.{2,}", ln)) * 0.45
        weight = max(1.6, vowels * 0.34 + words * 0.42 + punct_pause + 0.9)
        items.append({
            "text": ln,
            "is_section": False,
            "gap_before": pending_gap,
            "weight": weight,
        })
        pending_gap = 0.0

    vocal_items = [x for x in items if not x["is_section"]]
    if len(vocal_items) < 2:
        return []

    dur = float(duration or 0)
    if dur <= 15:
        est_w = sum(x["weight"] + x["gap_before"] for x in items)
        dur = max(60.0, min(320.0, est_w * 0.72 + 14.0))

    low_t = str(title or "").lower()
    if dur < 105:
        intro_s = 3.5 if has_intro_tag else max(4.0, dur * 0.06)
        outro_s = max(3.5, dur * 0.05)
    else:
        intro_s = max(4.5, dur * (0.055 if has_intro_tag else 0.085))
        outro_s = max(5.0, dur * (0.045 if has_outro_tag else 0.075))
    if any(k in low_t for k in ("sped up", "speed up", "nightcore")):
        intro_s *= 0.82
        outro_s *= 0.82
    elif "slowed" in low_t:
        intro_s *= 1.12

    intro_s = min(intro_s, dur * 0.16)
    usable = max(12.0, dur - intro_s - outro_s)

    total_units = sum(x["weight"] + x["gap_before"] * 1.15 for x in items)
    if total_units <= 0:
        return []

    out: list[dict] = []
    acc = 0.0
    for idx, it in enumerate(items):
        if idx > 0 and it["gap_before"] > 0:
            acc += it["gap_before"] * 1.15
        t_sec = intro_s + (acc / total_units) * usable
        entry = {
            "time": round(max(0.0, min(dur - 1.0, t_sec)), 2),
            "text": f"· {it['text']} ·" if it["is_section"] else it["text"],
        }
        if it["is_section"]:
            entry["section"] = True
        out.append(entry)
        acc += it["weight"]
    return out


def _clean_title_and_artist_for_web(title: str, artist: str) -> tuple[str, str]:
    clean_t = _LYR_SPEED_CLEAN_RE.sub("", str(title or "")).strip()
    clean_t = re.sub(r"\s*[-–—|]\s*(?:sped\s*up|speed\s*up|slowed|reverb|nightcore|official|lyrics?).*$", "", clean_t, flags=re.I).strip()
    clean_t = re.sub(r"\s+", " ", clean_t).strip(" -–—")
    clean_a = re.split(r",|&|feat\.?|ft\.?|x\s+", str(artist or ""), maxsplit=1, flags=re.I)[0].strip()
    return clean_t or str(title or "").strip(), clean_a


def _fetch_netease_synced_lyrics(
    clean_title: str,
    clean_artist: str,
    duration: int,
    parsed,
    allow_title_only: bool = False,
    raw_title: str = "",
) -> dict | None:
    """Ищет настоящий синхронизированный LRC в базе NetEase Cloud Music."""
    q = f"{clean_artist} {clean_title}".strip() if clean_artist else clean_title
    if not q:
        return None
    try:
        hdrs = {
            "User-Agent": HTTP_SESSION.headers.get("User-Agent", "Mozilla/5.0"),
            "Referer": "https://music.163.com/",
        }
        r = HTTP_SESSION.get(
            "https://music.163.com/api/search/get/web",
            params={"s": q, "type": 1, "limit": 6, "offset": 0},
            headers=hdrs,
            timeout=(3, 5),
        )
        if r.status_code != 200:
            return None
        songs = ((r.json() or {}).get("result") or {}).get("songs") or []
        best_id = None
        best_sc = -1.0
        best_dur = 0
        for s in songs[:6]:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            cand_t = str(s.get("name") or "")
            cand_a = ", ".join(str(ar.get("name") or "") for ar in (s.get("artists") or []) if isinstance(ar, dict))
            cand_d = int((s.get("duration") or 0) // 1000)
            ok, sc = score_lyrics_candidate(
                parsed,
                cand_title=cand_t,
                cand_artist=cand_a,
                cand_duration=cand_d,
                target_duration=duration,
                allow_title_only=allow_title_only,
            )
            if ok and sc > best_sc:
                best_sc = sc
                best_id = s["id"]
                best_dur = cand_d
        if not best_id:
            return None
        r2 = HTTP_SESSION.get(
            "https://music.163.com/api/song/lyric",
            params={"id": best_id, "lv": 1, "kv": 1, "tv": -1},
            headers=hdrs,
            timeout=(3, 5),
        )
        if r2.status_code != 200:
            return None
        lrc_raw = str(((r2.json() or {}).get("lrc") or {}).get("lyric") or "").strip()
        if not lrc_raw:
            return None
        lns = parse_lrc_lines(lrc_raw)
        if lns and len(lns) >= 4:
            lns = _scale_lrc_for_speed_variant(lns, float(best_dur), float(duration or 0), raw_title)
            return {
                "found": True,
                "synced": True,
                "estimated": False,
                "lines": lns,
                "lyrics": "\n".join(x["text"] for x in lns),
                "source": "NetEase · Sync LRC",
            }
    except Exception as exc:
        log.debug("NetEase lyrics search error: %s", exc)
    return None


def _extract_genius_lyrics_from_html(page_html: str) -> str:
    """Извлекает чистый текст песни из контейнеров data-lyrics-container страницы Genius."""
    if not page_html:
        return ""
    blocks = re.findall(
        r'<div[^>]+data-lyrics-container="true"[^>]*>(.*?)</div>(?=<div[^>]+data-lyrics-container|<div[^>]+class="Lyrics__Footer|</section|<div[^>]+class="SongPage)',
        page_html,
        flags=re.S | re.I,
    )
    if not blocks:
        # Запасной парсер через разбиение по маркеру data-lyrics-container="true"
        parts = re.split(r'<div[^>]+data-lyrics-container="true"[^>]*>', page_html, flags=re.I)
        for part in parts[1:8]:
            chunk = part.split("</div>", 1)[0]
            if chunk:
                blocks.append(chunk)
    if not blocks:
        return ""

    out_chunks: list[str] = []
    for blk in blocks:
        # Убираем служебные заголовки внутри Genius (LyricsHeader / Contributors)
        b = re.sub(r'<div[^>]+data-exclude-from-selection="true"[^>]*>.*?</div>', "", blk, flags=re.S | re.I)
        b = re.sub(r"<br\s*/?>", "\n", b, flags=re.I)
        b = re.sub(r"</p>|</div>|</li>", "\n", b, flags=re.I)
        b = re.sub(r"<[^>]+>", "", b)
        b = _html.unescape(b).strip()
        if b:
            out_chunks.append(b)
    return _clean_web_lyrics_text("\n\n".join(out_chunks))


def _fetch_genius_web_lyrics(
    clean_title: str, clean_artist: str, parsed, allow_title_only: bool = False
) -> dict | None:
    """Ищет текст песни на Genius (огромная база русского рэпа, андеграунда, SoundCloud и мировой музыки)."""
    q = f"{clean_artist} {clean_title}".strip() if clean_artist else clean_title
    if not q:
        return None
    hdrs = {
        "User-Agent": HTTP_SESSION.headers.get("User-Agent", "Mozilla/5.0"),
        "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
    }
    try:
        r = HTTP_SESSION.get(
            "https://genius.com/api/search/multi",
            params={"per_page": 5, "q": q},
            headers=hdrs,
            timeout=(4, 6),
        )
        if r.status_code != 200:
            return None
        sections = ((r.json() or {}).get("response") or {}).get("sections") or []
        hits = []
        for sec in sections:
            if isinstance(sec, dict) and sec.get("type") in ("song", "top_hit"):
                for h in sec.get("hits") or []:
                    if isinstance(h, dict) and h.get("type") == "song" and isinstance(h.get("result"), dict):
                        hits.append(h["result"])
        best_url = ""
        best_sc = -1.0
        for res in hits[:6]:
            cand_t = str(res.get("title") or res.get("title_with_featured") or "")
            cand_a = str(res.get("artist_names") or ((res.get("primary_artist") or {}).get("name") or ""))
            url = str(res.get("url") or "")
            if not url.startswith("https://genius.com/"):
                continue
            ok, sc = score_lyrics_candidate(
                parsed,
                cand_title=cand_t,
                cand_artist=cand_a,
                cand_duration=0,
                target_duration=0,
                allow_title_only=allow_title_only,
            )
            if ok and sc > best_sc:
                best_sc = sc
                best_url = url
        if not best_url:
            return None
        rp = HTTP_SESSION.get(best_url, headers=hdrs, timeout=(4, 7))
        if rp.status_code != 200:
            return None
        txt = _extract_genius_lyrics_from_html(rp.text)
        if len(txt) >= 40:
            return {
                "found": True,
                "synced": False,
                "estimated": False,
                "lines": [],
                "lyrics": txt,
                "source": "Genius",
            }
    except Exception as exc:
        log.debug("Genius web lyrics error (%s): %s", q, exc)
    return None


def _fetch_lyrist_web_lyrics(clean_title: str, clean_artist: str) -> dict | None:
    """Резервный интернет-поиск текста через публичный Lyrist API."""
    if not clean_title:
        return None
    try:
        if clean_artist:
            url = f"https://lyrist.vercel.app/api/{urllib.parse.quote(clean_title)}/{urllib.parse.quote(clean_artist)}"
        else:
            url = f"https://lyrist.vercel.app/api/{urllib.parse.quote(clean_title)}"
        r = HTTP_SESSION.get(url, timeout=(3, 5))
        if r.status_code == 200:
            txt = _clean_web_lyrics_text(str((r.json() or {}).get("lyrics") or ""))
            if len(txt) >= 40:
                return {
                    "found": True,
                    "synced": False,
                    "estimated": False,
                    "lines": [],
                    "lyrics": txt,
                    "source": "Интернет · Lyrist",
                }
    except Exception as exc:
        log.debug("Lyrist web lyrics error: %s", exc)
    return None


@app.route("/api/lyrics/<track_id>")
def api_lyrics(track_id: str):
    title = request.args.get("title", "").strip()
    artist = request.args.get("artist", "").strip()
    album = request.args.get("album", "").strip()
    duration = int(request.args.get("duration", 0) or 0)
    custom_q = request.args.get("custom_q", "").strip()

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

    # Если пользователь ввёл ручной запрос «Найти другой текст»
    if custom_q:
        parsed = parse_track_metadata_for_lyrics(custom_q, "")
        allow_title_only = not parsed.has_embedded_artist
        cache_key = f"lyrics_v83_custom:{custom_q.lower()}:{duration // 5}"
        is_exact_ym = False
        is_exact_ytm = False
    else:
        parsed = parse_track_metadata_for_lyrics(title, artist)
        allow_title_only = False
        cache_key = f"lyrics_v83:{track_id}:{parsed.primary_artist.lower()}:{parsed.clean_title.lower()}:{duration // 5}"
        is_exact_ym = track_id.startswith("ym_")
        is_exact_ytm = bool(track_id) and not track_id.startswith(("ym_", "sc_", "local_", "free_"))

    cached = cache_get(_data_cache, cache_key)
    if cached is not None:
        return jsonify(cached)

    plain_fallback = None
    ym_available = get_ym_client() is not None
    clean_t, clean_a = _clean_title_and_artist_for_web(parsed.clean_title or title, parsed.primary_artist or artist)

    # 1. Если это трек Яндекс Музыки — сначала официальный LRC по точному ID
    if is_exact_ym and ym_available:
        ym_lrc = fetch_ym_synced_lyrics(
            track_id, title, artist, duration=duration, parsed=parsed
        )
        if ym_lrc and ym_lrc.get("synced"):
            cache_set(_data_cache, cache_key, ym_lrc, DATA_CACHE_TTL * 4)
            return jsonify(ym_lrc)
        if ym_lrc and ym_lrc.get("found"):
            plain_fallback = ym_lrc

    # 2. Для не-ЯМ треков (SoundCloud / YTM) при подключённой ЯМ — ищем точное совпадение в ЯМ
    if not is_exact_ym and ym_available:
        ym_lrc = fetch_ym_synced_lyrics(
            "" if custom_q else track_id,
            clean_t,
            clean_a,
            duration=duration,
            parsed=parsed,
            allow_title_only=allow_title_only,
        )
        if ym_lrc and ym_lrc.get("synced"):
            cache_set(_data_cache, cache_key, ym_lrc, DATA_CACHE_TTL * 4)
            return jsonify(ym_lrc)
        if ym_lrc and ym_lrc.get("found") and plain_fallback is None:
            plain_fallback = ym_lrc

    # 3. LRCLIB со строгой проверкой совпадения названия И исполнителя
    lrc_data = fetch_lrclib_lyrics(
        clean_t,
        clean_a,
        album=album,
        duration=duration,
        parsed=parsed,
        allow_title_only=allow_title_only,
    )
    if lrc_data and lrc_data.get("synced"):
        lrc_data["estimated"] = False
        cache_set(_data_cache, cache_key, lrc_data, DATA_CACHE_TTL * 4)
        return jsonify(lrc_data)
    if lrc_data and lrc_data.get("found") and plain_fallback is None:
        plain_fallback = lrc_data

    # 4. YouTube Music Lyrics (с поддержкой нативных таймингов)
    ytm = get_ytm()
    ytm_video_id = track_id if is_exact_ytm else None
    if not ytm_video_id:
        ytm_q = f"{clean_a} {clean_t}".strip() or custom_q
        if ytm_q:
            try:
                hits = ytm.search(ytm_q, filter="songs", limit=5) or []
                best_vid = None
                best_sc = -1.0
                for it in hits:
                    t_norm = normalize_ytm_track(it)
                    if not t_norm:
                        continue
                    ok, sc = score_lyrics_candidate(
                        parsed,
                        cand_title=t_norm["title"],
                        cand_artist=t_norm["artist"],
                        cand_duration=t_norm["duration"],
                        target_duration=duration,
                        allow_title_only=allow_title_only,
                    )
                    if ok and sc > best_sc:
                        best_sc = sc
                        best_vid = t_norm["id"]
                ytm_video_id = best_vid
            except Exception as exc:
                log.debug("Ошибка поиска YTM для текста (%s): %s", ytm_q, exc)

    if ytm_video_id:
        try:
            wp = ytm.get_watch_playlist(videoId=ytm_video_id, limit=1) or {}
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение YTM lyrics: %s", _exc)

    # 5. Расширенный интернет-поиск синхронизированных LRC (LRCLIB relaxed с масштабированием Sped Up/Slowed + NetEase LRC)
    if clean_t:
        try:
            q_rel = f"{clean_a} {clean_t}".strip()
            r_rel = HTTP_SESSION.get("https://lrclib.net/api/search", params={"q": q_rel}, timeout=(4, 6))
            if r_rel.status_code == 200:
                arr = r_rel.json()
                if isinstance(arr, list):
                    best_syn = None
                    best_syn_sc = -1.0
                    for item in arr[:8]:
                        if not isinstance(item, dict):
                            continue
                        ok, sc = score_lyrics_candidate(
                            parsed,
                            cand_title=str(item.get("trackName") or item.get("name") or ""),
                            cand_artist=str(item.get("artistName") or ""),
                            cand_duration=int(item.get("duration") or 0),
                            target_duration=0 if _detect_speed_variant_factor(title) != 1.0 else duration,
                            allow_title_only=allow_title_only,
                        )
                        if not ok:
                            continue
                        syn = (item.get("syncedLyrics") or "").strip()
                        pln = (item.get("plainLyrics") or "").strip()
                        if syn and sc > best_syn_sc:
                            lns = parse_lrc_lines(syn)
                            if lns:
                                lns = _scale_lrc_for_speed_variant(
                                    lns, float(item.get("duration") or 0), float(duration or 0), title
                                )
                                best_syn_sc = sc
                                best_syn = {
                                    "found": True,
                                    "synced": True,
                                    "estimated": False,
                                    "lines": lns,
                                    "lyrics": pln or "\n".join(x["text"] for x in lns),
                                    "source": "LRCLIB · Sync",
                                }
                        if pln and plain_fallback is None:
                            plain_fallback = {
                                "found": True,
                                "synced": False,
                                "estimated": False,
                                "lines": [],
                                "lyrics": pln,
                                "source": "LRCLIB",
                            }
                    if best_syn:
                        cache_set(_data_cache, cache_key, best_syn, DATA_CACHE_TTL * 4)
                        return jsonify(best_syn)
        except Exception as _exc:
            log.debug("LRCLIB relaxed fallback error: %s", _exc)

        # Параллельный быстрый поиск: NetEase (sync LRC) + Genius (текст) одновременно!
        f_ne = _search_pool.submit(
            _fetch_netease_synced_lyrics,
            clean_t, clean_a, duration, parsed, allow_title_only, title,
        )
        f_gen = (
            _search_pool.submit(_fetch_genius_web_lyrics, clean_t, clean_a, parsed, allow_title_only)
            if plain_fallback is None
            else None
        )
        try:
            ne_res = f_ne.result(timeout=4.5)
            if ne_res and ne_res.get("synced"):
                cache_set(_data_cache, cache_key, ne_res, DATA_CACHE_TTL * 4)
                return jsonify(ne_res)
        except Exception:
            pass
        if f_gen is not None and plain_fallback is None:
            try:
                genius_res = f_gen.result(timeout=4.5)
                if genius_res:
                    plain_fallback = genius_res
            except Exception:
                pass

    if plain_fallback is None and clean_t:
        lyrist_res = _fetch_lyrist_web_lyrics(clean_t, clean_a)
        if lyrist_res:
            plain_fallback = lyrist_res

    if plain_fallback is None and clean_a and clean_t:
        try:
            ovh_url = f"https://api.lyrics.ovh/v1/{urllib.parse.quote(clean_a)}/{urllib.parse.quote(clean_t)}"
            r_ovh = HTTP_SESSION.get(ovh_url, timeout=(3, 5))
            if r_ovh.status_code == 200:
                ovh_txt = _clean_web_lyrics_text(str((r_ovh.json() or {}).get("lyrics") or ""))
                if len(ovh_txt) >= 30:
                    plain_fallback = {
                        "found": True,
                        "synced": False,
                        "estimated": False,
                        "lines": [],
                        "lyrics": ovh_txt,
                        "source": "Интернет · Lyrics.ovh",
                    }
        except Exception as _exc:
            log.debug("lyrics.ovh fallback error: %s", _exc)

    # 7. Умный Авто-такт 2.0 (по слогам, словам, паузам куплетов и секциям [Куплет]/[Припев])
    if plain_fallback and plain_fallback.get("lyrics"):
        est_lines = _build_smart_auto_sync_lines(plain_fallback["lyrics"], duration, title=title)
        if not est_lines:
            est_lines = build_estimated_sync_lines(plain_fallback["lyrics"], duration)
        if est_lines:
            plain_fallback["synced"] = True
            plain_fallback["estimated"] = True
            plain_fallback["lines"] = est_lines
            plain_fallback["source"] = f"{plain_fallback.get('source') or 'Текст'} · Авто-такт"
        cache_set(_data_cache, cache_key, plain_fallback, DATA_CACHE_TTL * 2)
        return jsonify(plain_fallback)

    empty = {
        "lyrics": "",
        "lines": [],
        "synced": False,
        "estimated": False,
        "source": "",
        "found": False,
        "parsed_query": f"{clean_a} - {clean_t}".strip(" -"),
    }
    cache_set(_data_cache, cache_key, empty, 90)
    return jsonify(empty)



def _pick_ym_download_info_by_quality(infos: list, quality: str) -> object:
    q = _normalize_audio_quality(quality)
    if q == "128":
        return min(
            infos,
            key=lambda d: (
                abs(int(getattr(d, "bitrate_in_kbps", 192) or 192) - 128),
                0 if str(getattr(d, "codec", "") or "").lower() == "mp3" else 1,
            ),
        )
    if q == "192":
        return min(
            infos,
            key=lambda d: (
                abs(int(getattr(d, "bitrate_in_kbps", 192) or 192) - 192),
                0 if str(getattr(d, "codec", "") or "").lower() == "mp3" else 1,
            ),
        )
    return max(
        infos,
        key=lambda d: (
            int(getattr(d, "bitrate_in_kbps", 0) or 0),
            1 if str(getattr(d, "codec", "") or "").lower() == "mp3" else 0,
        ),
    )


def _ytm_low_bitrate_stream(track_id: str, target_kbps: int) -> dict | None:
    """Извлекает экономичный аудиопоток YTM (<= 128/192 кбит/с) для стабильной работы на 4G+ и VPN."""
    try:
        import yt_dlp

        fmt = (
            "bestaudio[abr<=135][acodec!=none]/bestaudio[abr<=160][acodec!=none]/bestaudio"
            if target_kbps <= 128
            else "bestaudio[abr<=200][acodec!=none]/bestaudio"
        )
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": fmt,
            "skip_download": True,
            "socket_timeout": 8,
            "extractor_args": {"youtube": {"player_client": ["android", "ios", "web"]}},
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={track_id}", download=False) or {}
        url = str(info.get("url") or "").strip()
        if not url:
            return None
        ext = str(info.get("ext") or "m4a").lower()
        ctype = "audio/webm" if ext == "webm" else ("audio/ogg" if ext in ("opus", "ogg") else "audio/mp4")
        return {
            "url": url,
            "headers": dict(info.get("http_headers") or {"User-Agent": HTTP_SESSION.headers["User-Agent"]}),
            "ext": ext,
            "content_type": ctype,
            "is_hls": False,
            "bitrate": int(round(float(info.get("abr") or info.get("tbr") or target_kbps))),
        }
    except Exception as exc:
        log.debug("YTM low-bitrate (%s, %sk) fallback to default: %s", track_id, target_kbps, exc)
        return None


def _extract_stream_info_hq(
    track_id: str,
    force_refresh: bool = False,
    source_url: str = "",
    exclude_profiles: set[str] | None = None,
    quality: str = "auto",
) -> dict:
    """Извлекает поток с учётом выбранного качества (auto/128/192/320) и дедуплицирует параллельные вызовы."""
    tid = str(track_id or "").strip()
    q_norm = _normalize_audio_quality(quality)
    cache_k = tid if q_norm == "auto" else f"{tid}:q{q_norm}"

    if not force_refresh and not exclude_profiles:
        fast_hit = cache_get(_stream_cache, cache_k)
        if fast_hit is not None:
            return fast_hit

    ext_lock = get_hls_track_lock(f"extract:{cache_k}")
    with ext_lock:
        if not force_refresh and not exclude_profiles:
            fast_hit2 = cache_get(_stream_cache, cache_k)
            if fast_hit2 is not None:
                return fast_hit2

        if tid.startswith("free_"):
            mp3_url, ref = _get_free_stream_url(tid, fallback_url=source_url)
            if not mp3_url:
                raise RuntimeError("Прямая ссылка MP3 недоступна — найдите трек ещё раз")
            hdrs = {
                "User-Agent": _FREE_MIRROR_HEADERS["User-Agent"],
                "Accept": "audio/mpeg,audio/*;q=0.9,*/*;q=0.8",
            }
            if ref:
                hdrs["Referer"] = ref
            meta = {
                "url": mp3_url,
                "headers": hdrs,
                "ext": "mp3",
                "content_type": "audio/mpeg",
                "is_hls": False,
            }
            cache_set(_stream_cache, cache_k, meta, STREAM_CACHE_TTL)
            return meta

        if tid.startswith("ym_"):
            ym_c = get_ym_client()
            if ym_c is not None:
                try:
                    raw_id = tid[3:]
                    infos = ym_c.tracks_download_info(raw_id, get_direct_links=True) or []
                    if not infos and ":" in raw_id:
                        infos = ym_c.tracks_download_info(raw_id.split(":", 1)[0], get_direct_links=True) or []
                    if infos:
                        chosen = _pick_ym_download_info_by_quality(infos, q_norm)
                        direct = getattr(chosen, "direct_link", None) or (chosen.get_direct_link() if hasattr(chosen, "get_direct_link") else "")
                        if direct:
                            codec = str(getattr(chosen, "codec", "mp3") or "mp3").lower()
                            meta = {
                                "url": str(direct),
                                "headers": {"User-Agent": HTTP_SESSION.headers["User-Agent"]},
                                "ext": "m4a" if codec == "aac" else "mp3",
                                "content_type": "audio/mp4" if codec == "aac" else "audio/mpeg",
                                "is_hls": False,
                                "bitrate": int(getattr(chosen, "bitrate_in_kbps", 0) or 0),
                            }
                            cache_set(_stream_cache, cache_k, meta, STREAM_CACHE_TTL)
                            return meta
                except Exception as exc:
                    log.debug("YM direct stream fallback (%s): %s", tid, exc)

        if tid.startswith("sc_"):
            sc_meta = _sc_direct_api_v2_stream(tid, source_url=source_url, quality=q_norm)
            if sc_meta is not None:
                return sc_meta

        if q_norm == "128" and not tid.startswith(("ym_", "sc_", "free_")) and not exclude_profiles:
            low_meta = _ytm_low_bitrate_stream(tid, 128)
            if low_meta is not None:
                cache_set(_stream_cache, cache_k, low_meta, STREAM_CACHE_TTL)
                return low_meta

        kwargs = {"force_refresh": force_refresh, "source_url": source_url}
        if exclude_profiles is not None:
            kwargs["exclude_profiles"] = exclude_profiles
        res_meta = extract_stream_info(tid, **kwargs)
        if q_norm != "auto" and isinstance(res_meta, dict):
            cache_set(_stream_cache, cache_k, res_meta, STREAM_CACHE_TTL)
        return res_meta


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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)


@app.route("/api/prefetch/<track_id>", methods=["POST", "GET"])
def api_prefetch(track_id: str):
    source_url = request.args.get("url", "")
    meta_only = request.args.get("meta_only") == "1"
    quality = _normalize_audio_quality(request.args.get("q") or _load_ui_settings().get("audio_quality"))
    ckey = track_id if quality == "auto" else f"{track_id}:q{quality}"
    if hls_cache_get(ckey) is not None:
        return jsonify({"status": "cached"})
    if meta_only and cache_get(_stream_cache, ckey) is not None:
        return jsonify({"status": "meta_cached"})

    with _cache_lock:
        key = f"{ckey}:{int(meta_only)}"
        if key in _audio_prefetch_inflight:
            return jsonify({"status": "inflight"})
        _audio_prefetch_inflight.add(key)

    def _job():
        try:
            meta = _extract_stream_info_hq(track_id, force_refresh=False, source_url=source_url, quality=quality)
            if not meta_only:
                _prefetch_audio_bytes_sync(ckey, meta, source_url)
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
        finally:
            with _cache_lock:
                _audio_prefetch_inflight.discard(key)

    _prefetch_pool.submit(_job)
    return jsonify({"status": "queued"})


@app.route("/api/prefetch/batch", methods=["POST"])
def api_prefetch_batch():
    """Прогревает до 3 ближайших треков очереди: 1-й (full bytes), 2-й и 3-й (meta_only URL)."""
    data = request.get_json(silent=True) or {}
    items = data.get("tracks") or []
    quality = _normalize_audio_quality(data.get("quality") or _load_ui_settings().get("audio_quality"))
    queued = 0
    for item in items[:3]:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("id") or "").strip()
        if not tid or tid.startswith(("local_", "radio_")):
            continue
        src_url = str(item.get("url") or "").strip()
        meta_only = bool(item.get("meta_only", True))
        ckey = tid if quality == "auto" else f"{tid}:q{quality}"
        if hls_cache_get(ckey) is not None:
            continue
        if meta_only and cache_get(_stream_cache, ckey) is not None:
            continue
        key = f"{ckey}:{int(meta_only)}"
        with _cache_lock:
            if key in _audio_prefetch_inflight:
                continue
            _audio_prefetch_inflight.add(key)

        def _batch_job(t_id=tid, c_key=ckey, s_url=src_url, m_only=meta_only, k=key, q_val=quality):
            try:
                meta = _extract_stream_info_hq(t_id, force_refresh=False, source_url=s_url, quality=q_val)
                if not m_only:
                    _prefetch_audio_bytes_sync(c_key, meta, s_url)
            except Exception as _exc:
                log.debug("batch prefetch (%s): %s", t_id, _exc)
            finally:
                with _cache_lock:
                    _audio_prefetch_inflight.discard(k)

        _prefetch_pool.submit(_batch_job)
        queued += 1
    return jsonify({"ok": True, "queued": queued})


def _parse_range_bounds(range_header: str | None) -> tuple[int, int | None]:
    if not range_header:
        return 0, None
    m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip(), re.I)
    if not m:
        return 0, None
    s_str, e_str = m.group(1), m.group(2)
    start_b = int(s_str) if s_str else 0
    end_b = int(e_str) if e_str else None
    return start_b, end_b


@app.route("/api/stream/<track_id>")
def api_stream(track_id: str):
    force_refresh = request.args.get("refresh") == "1"
    source_url = request.args.get("url", "")
    quality = _normalize_audio_quality(request.args.get("q") or _load_ui_settings().get("audio_quality"))
    cache_key = track_id if quality == "auto" else f"{track_id}:q{quality}"
    range_header = request.headers.get("Range")
    src_tag = "ym" if track_id.startswith("ym_") else ("sc" if track_id.startswith("sc_") else ("free" if track_id.startswith("free_") else "ytm"))

    # Офлайн-приоритет: если трек скачан в отдельную папку offline_music — играем с диска без интернета!
    offline_hit = _get_offline_file_info(track_id)
    if offline_hit is not None:
        return _serve_file_with_range(offline_hit[0], offline_hit[1], range_header)

    if force_refresh:
        hls_cache_delete(cache_key)
        if cache_key != track_id:
            hls_cache_delete(track_id)
    else:
        cached_hls = hls_cache_get(cache_key)
        if cached_hls is not None:
            return serve_bytes_with_range(cached_hls[0], cached_hls[1], range_header)

    try:
        meta = _extract_stream_info_hq(track_id, force_refresh=force_refresh, source_url=source_url, quality=quality)
    except Exception as e:
        meta = _sc_ytdlp_stream_fallback(track_id, source_url, quality=quality) if track_id.startswith("sc_") else None
        if meta is None:
            _record_net_diag(track_id, src_tag, "extract", f"Ошибка получения ссылки: {e}", http_code=502)
            log.warning("[stream 502] extract %s: %s", track_id, e)
            return jsonify({"error": f"Не удалось получить поток: {e}"}), 502

    if meta.get("is_cached_bytes"):
        cached_dz = hls_cache_get(cache_key) or hls_cache_get(track_id)
        if cached_dz is not None:
            return serve_bytes_with_range(cached_dz[0], cached_dz[1], range_header)

    if meta.get("is_hls"):
        try:
            rng_hls = (range_header or "").strip().lower()
            is_hls_from_zero = (not rng_hls) or (rng_hls == "bytes=0-")

            meta, init_url, segments = fetch_hls_manifest_and_segments(
                track_id, meta, force_refresh, source_url
            )

            # Если пользователь мотает в середину ещё не закэшированного трека — собираем целиком для 206 Range
            if not is_hls_from_zero and len(segments) <= 85:
                lock = get_hls_track_lock(cache_key)
                with lock:
                    cached_hls = hls_cache_get(cache_key) if not force_refresh else None
                    if cached_hls is not None:
                        return serve_bytes_with_range(cached_hls[0], cached_hls[1], range_header)
                    audio_bytes, ctype = assemble_hls_audio(cache_key, meta, init_url, segments)
                    return serve_bytes_with_range(audio_bytes, ctype, range_header)

            all_urls = ([init_url] if init_url else []) + segments
            seg_headers = {"User-Agent": HTTP_SESSION.headers["User-Agent"]}
            first_bytes, first_ct = _download_hls_segment_fast(all_urls[0], seg_headers, track_id=track_id)
            ctype = guess_hls_audio_mime(meta.get("ext", ""), segments[0], first_ct)
            can_cache_hls = len(all_urls) <= 95

            def generate_hls_fast():
                tee_buf = bytearray(first_bytes) if can_cache_hls else None
                completed = False
                yield first_bytes
                rest_urls = all_urls[1:]
                if not rest_urls:
                    if tee_buf:
                        hls_cache_set(cache_key, bytes(tee_buf), ctype)
                    return

                window = 4
                pool = ThreadPoolExecutor(max_workers=window)
                try:
                    in_flight: deque = deque()
                    next_idx = 0
                    while next_idx < len(rest_urls) and len(in_flight) < window:
                        in_flight.append(pool.submit(_download_hls_segment_fast, rest_urls[next_idx], seg_headers, track_id))
                        next_idx += 1

                    while in_flight:
                        fut = in_flight.popleft()
                        if next_idx < len(rest_urls):
                            in_flight.append(pool.submit(_download_hls_segment_fast, rest_urls[next_idx], seg_headers, track_id))
                            next_idx += 1
                        seg_data, _seg_ct = fut.result(timeout=20)
                        if not seg_data:
                            continue
                        if tee_buf is not None:
                            if len(tee_buf) + len(seg_data) <= config.HLS_AUDIO_MAX_BYTES:
                                tee_buf.extend(seg_data)
                            else:
                                tee_buf = None
                        yield seg_data
                    completed = True
                except GeneratorExit:
                    pass
                except Exception as exc:
                    _record_net_diag(track_id, src_tag, "hls_stream", f"Обрыв HLS-потока: {exc}")
                    log.debug("HLS fast stream interrupted (%s): %s", track_id, exc)
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
                    if completed and tee_buf:
                        hls_cache_set(cache_key, bytes(tee_buf), ctype)
                        tee_buf.clear()
                    elif tee_buf is not None:
                        tee_buf.clear()

            return Response(
                stream_with_context(generate_hls_fast()),
                status=200,
                headers={"Content-Type": ctype, "Cache-Control": "no-store", "X-Rift-Quality": quality},
            )
        except Exception as e:
            _record_net_diag(track_id, src_tag, "hls", f"Ошибка HLS: {e}", http_code=502)
            log.warning("[stream 502] hls %s: %s", track_id, e)
            return jsonify({"error": f"Ошибка сборки HLS-аудио: {e}"}), 502

    def build_req_headers(stream_meta: dict, custom_range: str | None = None) -> dict:
        hdrs = dict(stream_meta.get("headers") or {})
        if "User-Agent" not in hdrs:
            hdrs["User-Agent"] = HTTP_SESSION.headers["User-Agent"]
        rng_use = custom_range if custom_range is not None else range_header
        if rng_use:
            hdrs["Range"] = rng_use
        return hdrs

    def open_upstream(stream_meta: dict, custom_range: str | None = None):
        return HTTP_SESSION.get(
            stream_meta["url"],
            headers=build_req_headers(stream_meta, custom_range),
            stream=True,
            timeout=(8, 18),
        )

    upstream = None
    is_ytm_track = not track_id.startswith(("ym_", "sc_", "free_"))
    tried_profiles: set[str] = set()
    max_attempts = 4 if is_ytm_track else 3

    try:
        for attempt in range(max_attempts):
            try:
                upstream = open_upstream(meta)
            except Exception as net_exc:
                if attempt + 1 < max_attempts:
                    _record_net_diag(track_id, src_tag, "connect", f"Повтор подключения ({attempt + 1}): {net_exc}")
                    time.sleep(0.35 * (attempt + 1))
                    continue
                raise

            if upstream.status_code < 400:
                if is_ytm_track and meta.get("yt_profile"):
                    set_preferred_yt_profile(str(meta["yt_profile"]))
                break

            code = upstream.status_code
            prof = str(meta.get("yt_profile") or "")
            upstream.close()
            upstream = None

            can_retry = code in (403, 410, 429, 500, 502, 503, 504) and attempt + 1 < max_attempts
            if not can_retry:
                _record_net_diag(track_id, src_tag, "upstream", f"Источник вернул HTTP {code}", http_code=code)
                log.warning(
                    "[stream 502] upstream %s (profile=%s): HTTP %s",
                    track_id,
                    prof or "direct",
                    code,
                )
                return jsonify({"error": f"Источник вернул HTTP {code}"}), 502

            _record_net_diag(track_id, src_tag, "retry", f"HTTP {code} — переподключение ({attempt + 1})", http_code=code)
            log.warning(
                "[stream retry] %s получил HTTP %s (profile=%s) — пробую другой клиент...",
                track_id,
                code,
                prof or "direct",
            )
            if prof:
                tried_profiles.add(prof)
            cache_delete(_stream_cache, cache_key)
            if cache_key != track_id:
                cache_delete(_stream_cache, track_id)
            meta = _extract_stream_info_hq(
                track_id,
                force_refresh=True,
                source_url=source_url,
                exclude_profiles=tried_profiles if is_ytm_track else None,
                quality=quality,
            )
    except Exception as e:
        if upstream is not None:
            upstream.close()
        _record_net_diag(track_id, src_tag, "network", f"Сбой сети/VPN: {e}", http_code=502)
        log.warning("[stream 502] network %s: %s", track_id, e)
        return jsonify({"error": f"Ошибка сети при стриминге: {e}"}), 502

    resp_headers = {
        "Content-Type": upstream.headers.get("Content-Type") or meta["content_type"],
        "Accept-Ranges": upstream.headers.get("Accept-Ranges") or "bytes",
        "Cache-Control": "no-store",
        "X-Rift-Quality": quality,
    }
    if meta.get("bitrate"):
        resp_headers["X-Rift-Bitrate"] = str(meta["bitrate"])
    if upstream.headers.get("Content-Length"):
        resp_headers["Content-Length"] = upstream.headers["Content-Length"]
    if upstream.headers.get("Content-Range"):
        resp_headers["Content-Range"] = upstream.headers["Content-Range"]

    status_code = 206 if upstream.status_code == 206 else 200
    ctype_final = resp_headers["Content-Type"]
    clen_val = int(resp_headers.get("Content-Length") or 0)
    rng_norm = (range_header or "").strip().lower()
    is_full_from_zero = (not rng_norm) or (rng_norm == "bytes=0-")
    can_tee_cache = (
        is_full_from_zero
        and (clen_val == 0 or clen_val <= AUDIO_PREFETCH_MAX_BYTES)
    )
    req_start_byte, req_end_byte = _parse_range_bounds(range_header)
    cr_hdr = resp_headers.get("Content-Range") or ""
    m_cr = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", cr_hdr, re.I)
    if m_cr:
        req_start_byte = int(m_cr.group(1))
        req_end_byte = int(m_cr.group(2))

    def generate():
        nonlocal upstream, meta
        tee_buf = bytearray() if can_tee_cache else None
        completed = False
        sent_bytes = 0
        resume_attempts = 0
        cur_up = upstream
        upstream = None
        first_chunk_sent = False

        try:
            while cur_up is not None:
                stream_broken = False
                break_reason = ""
                try:
                    if not first_chunk_sent:
                        it = cur_up.iter_content(chunk_size=16384)
                        first = next(it, None)
                        if first:
                            first_chunk_sent = True
                            sent_bytes += len(first)
                            if tee_buf is not None:
                                tee_buf.extend(first)
                            yield first
                    for chunk in cur_up.iter_content(chunk_size=65536):
                        if chunk:
                            first_chunk_sent = True
                            sent_bytes += len(chunk)
                            if tee_buf is not None:
                                if len(tee_buf) + len(chunk) <= AUDIO_PREFETCH_MAX_BYTES:
                                    tee_buf.extend(chunk)
                                else:
                                    tee_buf = None
                            yield chunk
                except GeneratorExit:
                    return
                except Exception as exc:
                    stream_broken = True
                    break_reason = str(exc)
                finally:
                    try:
                        cur_up.close()
                    except Exception:
                        pass
                    cur_up = None

                if not stream_broken and clen_val > 0 and sent_bytes < clen_val:
                    stream_broken = True
                    break_reason = f"Неполная передача ({sent_bytes}/{clen_val} Б)"

                if not stream_broken:
                    completed = True
                    break

                if resume_attempts >= 3:
                    _record_net_diag(track_id, src_tag, "stream_drop", f"Обрыв потока после 3 попыток: {break_reason}")
                    break

                resume_attempts += 1
                next_offset = req_start_byte + sent_bytes
                next_range = f"bytes={next_offset}-{req_end_byte}" if req_end_byte is not None else f"bytes={next_offset}-"
                _record_net_diag(
                    track_id,
                    src_tag,
                    "resume",
                    f"Докачка с {next_offset // 1024} КБ (попытка {resume_attempts}/3): {break_reason}",
                    recovered=True,
                )
                time.sleep(0.35 * resume_attempts)
                try:
                    reopen = open_upstream(meta, custom_range=next_range)
                    if reopen.status_code in (403, 410):
                        reopen.close()
                        cache_delete(_stream_cache, cache_key)
                        meta = _extract_stream_info_hq(
                            track_id, force_refresh=True, source_url=source_url, quality=quality
                        )
                        reopen = open_upstream(meta, custom_range=next_range)
                    if reopen.status_code == 206:
                        cur_up = reopen
                        continue
                    reopen.close()
                    break
                except Exception as re_exc:
                    _record_net_diag(track_id, src_tag, "resume_fail", f"Сбой докачки ({resume_attempts}/3): {re_exc}")
                    if resume_attempts >= 3:
                        break
        finally:
            if cur_up is not None:
                try:
                    cur_up.close()
                except Exception:
                    pass
            if completed and tee_buf:
                raw_audio = bytes(tee_buf)
                tee_buf.clear()
                hls_cache_set(cache_key, raw_audio, ctype_final)
                del raw_audio
            elif tee_buf is not None:
                tee_buf.clear()

    return Response(stream_with_context(generate()), status=status_code, headers=resp_headers)


from collections import OrderedDict as _ImgOrderedDict

_img_cache_lock = threading.Lock()
_img_mem_cache: _ImgOrderedDict[str, tuple[bytes, str, float]] = _ImgOrderedDict()
_IMG_CACHE_MAX_ITEMS = 72
_IMG_CACHE_MAX_BYTES = 5 * 1024 * 1024
_img_cache_bytes = 0
_YT_VID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _img_cache_get(key: str) -> tuple[bytes, str] | None:
    now = time.time()
    with _img_cache_lock:
        entry = _img_mem_cache.get(key)
        if not entry:
            return None
        data, ctype, exp = entry
        if now > exp:
            _img_mem_cache.pop(key, None)
            return None
        _img_mem_cache.move_to_end(key)
        return data, ctype


def _img_cache_set(key: str, data: bytes, ctype: str, ttl: float = 3600.0) -> None:
    global _img_cache_bytes
    if not data or len(data) > 2 * 1024 * 1024:
        return
    with _img_cache_lock:
        old = _img_mem_cache.pop(key, None)
        if old:
            _img_cache_bytes = max(0, _img_cache_bytes - len(old[0]))
        _img_mem_cache[key] = (data, ctype, time.time() + ttl)
        _img_cache_bytes += len(data)
        while len(_img_mem_cache) > _IMG_CACHE_MAX_ITEMS or _img_cache_bytes > _IMG_CACHE_MAX_BYTES:
            _, evicted = _img_mem_cache.popitem(last=False)
            _img_cache_bytes = max(0, _img_cache_bytes - len(evicted[0]))


def _build_image_fallback_urls(url: str, tid: str = "") -> list[str]:
    """Строит цепочку URL для обложек в максимальном HD-качестве с резервами для ЕС/Германии."""
    candidates: list[str] = []

    def _push(u: str) -> None:
        if u and u not in candidates:
            candidates.append(u)

    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()

    # Google UserContent / ggpht: сначала апскейлим мелкие 60x60 / 120x120 превью YTM до чётких 544x544!
    if host.endswith("googleusercontent.com") or host.endswith("ggpht.com"):
        base_no_size = re.sub(r"=[a-zA-Z0-9_-]+$", "", url)
        if base_no_size != url:
            _push(base_no_size + "=w544-h544-l90-rj")
            _push(base_no_size + "=s544")
            _push(url)
            _push(base_no_size + "=w400-h400-l90-rj")
            _push(base_no_size + "=s0")
        else:
            _push(url + "=s544")
            _push(url)
    elif host.endswith("sndcdn.com"):
        hd_sc = re.sub(r"-(?:large|t200x200|t300x300)\.", "-t500x500.", url, flags=re.I)
        _push(hd_sc)
        _push(url)
    elif host.endswith("yandex.net"):
        hd_ym = re.sub(r"/(?:50x50|100x100|200x200|%%)(?=$|\?)", "/400x400", url)
        _push(hd_ym)
        _push(url)
    else:
        _push(url)

        # Взаимозаменяемые хосты для аватаров артистов (yt3.ggpht.com <-> yt3.googleusercontent.com)
        if host == "yt3.ggpht.com":
            alt = url.replace("yt3.ggpht.com", "yt3.googleusercontent.com", 1)
            _push(alt)
            _push(re.sub(r"=[a-zA-Z0-9_-]+$", "", alt) + "=s480")
        elif host == "yt3.googleusercontent.com":
            alt = url.replace("yt3.googleusercontent.com", "yt3.ggpht.com", 1)
            _push(alt)
            _push(re.sub(r"=[a-zA-Z0-9_-]+$", "", alt) + "=s480")

    # YouTube video thumbnail fallback (если lh3.googleusercontent.com заблокирован или отдал 404/429)
    vid = ""
    if tid and _YT_VID_RE.match(tid):
        vid = tid
    else:
        m_vi = re.search(r"/vi/([A-Za-z0-9_-]{11})/", parsed.path)
        if m_vi:
            vid = m_vi.group(1)

    if vid:
        _push(f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg")
        _push(f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg")
        _push(f"https://img.youtube.com/vi/{vid}/hqdefault.jpg")

    return candidates


@app.route("/api/img_proxy")
def api_img_proxy():
    url = request.args.get("url", "").strip()
    tid = request.args.get("tid", "").strip()
    if url.startswith("//"):
        url = "https:" + url
    if not url:
        if tid and _YT_VID_RE.match(tid):
            url = f"https://i.ytimg.com/vi/{tid}/hqdefault.jpg"
        else:
            return Response(status=400)

    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    allowed = any(host == s or host.endswith("." + s) for s in ALLOWED_IMAGE_HOST_SUFFIXES)
    if parsed.scheme not in ("http", "https") or not allowed:
        return Response(status=403)

    cache_key = f"hd2:{url}|{tid}"
    cached = _img_cache_get(cache_key)
    if cached is not None:
        return Response(
            cached[0],
            status=200,
            headers={
                "Content-Type": cached[1],
                "Cache-Control": "public, max-age=86400",
                "Access-Control-Allow-Origin": "*",
            },
        )

    img_headers = {
        "User-Agent": HTTP_SESSION.headers.get("User-Agent", "Mozilla/5.0"),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "",
        "Cookie": "SOCS=CAI",
    }

    for cand_url in _build_image_fallback_urls(url, tid):
        try:
            r = HTTP_SESSION.get(cand_url, headers=img_headers, timeout=(4, 8), allow_redirects=True)
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if r.status_code == 200 and ctype.startswith("image/") and len(r.content) > 200:
                _img_cache_set(cache_key, r.content, ctype)
                return Response(
                    r.content,
                    status=200,
                    headers={
                        "Content-Type": ctype,
                        "Cache-Control": "public, max-age=86400",
                        "Access-Control-Allow-Origin": "*",
                    },
                )
        except Exception:
            continue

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
            WHERE t.source IN ('ym', 'ytm', 'sc', 'free')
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
            WHERE t.source IN ('ym', 'ytm', 'sc', 'free')
            GROUP BY t.id
            ORDER BY last_played DESC
            LIMIT 24
            """
        ).fetchall()

        dislike_rows = conn.execute("SELECT track_id FROM dislikes ORDER BY added_at DESC").fetchall()
        pt_rows = conn.execute("SELECT playlist_id, track_id FROM playlist_tracks").fetchall()
        try:
            off_rows = conn.execute("SELECT track_id, file_name FROM offline_downloads").fetchall()
        except Exception:
            off_rows = []
        try:
            alb_rows = conn.execute(
                "SELECT id, source, title, artist, year, cover, track_count, added_at FROM liked_albums ORDER BY added_at DESC"
            ).fetchall()
        except Exception:
            alb_rows = []
        try:
            cov_rows = conn.execute("SELECT entity_type, entity_id, cover_url FROM custom_covers").fetchall()
        except Exception:
            cov_rows = []

    pl_track_map: dict[int, list[str]] = {}
    for ptr in pt_rows:
        pl_track_map.setdefault(int(ptr["playlist_id"]), []).append(str(ptr["track_id"]))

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
                    "track_ids": pl_track_map.get(int(r["id"]), []),
                }
                for r in pl_rows
            ],
            "history": [row_to_track(r) for r in hist_rows],
            "offline_ids": [r["track_id"] for r in off_rows if r["file_name"] and os.path.exists(os.path.join(OFFLINE_DIR, r["file_name"]))],
            "liked_albums": [
                {
                    "id": str(r["id"]),
                    "source": str(r["source"] or "ytm"),
                    "title": str(r["title"] or "Альбом"),
                    "artist": str(r["artist"] or ""),
                    "year": str(r["year"] or ""),
                    "cover": str(r["cover"] or ""),
                    "track_count": int(r["track_count"] or 0),
                }
                for r in alb_rows
            ],
            "custom_covers": {f"{r['entity_type']}:{r['entity_id']}": str(r["cover_url"]) for r in cov_rows if r["cover_url"]},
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
    global _player_state_version
    with _state_cond:
        if _player_live_state.get("id") == tid:
            _player_live_state["liked"] = liked
            if liked:
                _player_live_state["disliked"] = False
            _player_state_version += 1
            _player_live_state["ver"] = _player_state_version
            _state_cond.notify_all()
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
        # Если это трек Яндекс Музыки — передаём дизлайк и в ЯМ в фоне
        if tid.startswith("ym_") and get_ym_client() is not None:
            def _ym_dis():
                try:
                    c = get_ym_client()
                    raw = tid[3:].split(":")[0]
                    if c and hasattr(c, "users_dislikes_tracks_add"):
                        c.users_dislikes_tracks_add([raw])
                except Exception as _exc:
                    log.debug("Игнорируемое исключение: %s", _exc)
            _prefetch_pool.submit(_ym_dis)

    global _player_state_version
    with _state_cond:
        if _player_live_state.get("id") == tid:
            _player_live_state["disliked"] = disliked
            if disliked:
                _player_live_state["liked"] = False
            _player_state_version += 1
            _player_live_state["ver"] = _player_state_version
            _state_cond.notify_all()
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
            WHERE pt.playlist_id = ? AND t.source IN ('ym', 'ytm', 'sc', 'free')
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
        "liked_albums": _get_liked_albums_list(),
        "playlists": playlists,
        "history": history,
    }
    return Response(
        json.dumps(export_data, ensure_ascii=False, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=rift-library.json"},
    )


def _normalize_external_playlist_json(payload: dict) -> dict:
    """Автоматически распознаёт и конвертирует сырые плейлисты из yt-dlp (YTM) и Яндекс Музыки."""
    if not isinstance(payload, dict):
        return {}
    # 1. Сырой дамп yt-dlp (YouTube Music / YouTube)
    if payload.get("_type") == "playlist" and isinstance(payload.get("entries"), list):
        pl_title = str(payload.get("title") or "YouTube Music").strip()
        tracks = []
        seen = set()
        for it in payload["entries"]:
            if not isinstance(it, dict):
                continue
            vid = str(it.get("id") or "").strip()
            if not vid or vid in seen:
                continue
            seen.add(vid)
            artist = str(it.get("channel") or it.get("uploader") or "Неизвестный исполнитель").strip()
            artist = re.sub(r"\s*-\s*Topic$", "", artist, flags=re.I).strip() or artist
            thumbs = it.get("thumbnails") or []
            cover = ""
            if thumbs:
                best = max(thumbs, key=lambda x: (x.get("width") or 0) * (x.get("height") or 0))
                cover = str(best.get("url") or "")
            tracks.append({
                "id": vid,
                "source": "ytm",
                "title": str(it.get("title") or "Без названия").strip(),
                "artist": artist,
                "album": pl_title,
                "duration": int(it.get("duration") or 0),
                "cover": cover,
                "webpage_url": str(it.get("url") or f"https://music.youtube.com/watch?v={vid}"),
                "artist_id": str(it.get("channel_id") or ""),
                "album_id": "",
            })
        return {"likes": [], "playlists": [{"name": pl_title, "description": "Импорт из YouTube Music", "tracks": tracks}], "history": []}

    # 2. Сырой экспорт Яндекс Музыки (playlist_url + tracks с id вида album_id/track_id)
    if ("playlist_url" in payload or "extracted_count" in payload) and isinstance(payload.get("tracks"), list):
        pl_title = str(payload.get("title") or "Яндекс Музыка").strip()
        tracks = []
        seen = set()
        for it in payload["tracks"]:
            if not isinstance(it, dict):
                continue
            raw_id = str(it.get("id") or "").strip()
            if "/" not in raw_id:
                continue
            alb_id, trk_id = [p.strip() for p in raw_id.split("/", 1)]
            if not trk_id.isdigit():
                continue
            rid = f"ym_{trk_id}:{alb_id}" if alb_id.isdigit() else f"ym_{trk_id}"
            if rid in seen:
                continue
            seen.add(rid)
            ttl = str(it.get("title") or "Без названия").strip()
            ver = str(it.get("version") or "").strip()
            if ver and ver.lower() not in ttl.lower():
                ttl = f"{ttl} ({ver})"
            arts = it.get("artists") or []
            artist = ", ".join(str(a).strip() for a in arts if str(a).strip()) or "Неизвестный исполнитель"
            dur_raw = it.get("duration")
            dur = 0
            if isinstance(dur_raw, (int, float)):
                dur = int(dur_raw)
            elif isinstance(dur_raw, str) and ":" in dur_raw:
                pts = dur_raw.strip().split(":")
                try:
                    dur = int(pts[0]) * 60 + int(pts[1]) if len(pts) == 2 else int(pts[0]) * 3600 + int(pts[1]) * 60 + int(pts[2])
                except ValueError:
                    dur = 0
            tracks.append({
                "id": rid,
                "source": "ym",
                "title": ttl,
                "artist": artist,
                "album": "",
                "duration": dur,
                "cover": "",
                "webpage_url": str(it.get("url") or f"https://music.yandex.ru/album/{alb_id}/track/{trk_id}"),
                "artist_id": "",
                "album_id": f"ym_{alb_id}" if alb_id.isdigit() else "",
            })
        return {"likes": [], "playlists": [{"name": pl_title, "description": "Импорт из Яндекс Музыки", "tracks": tracks}], "history": []}

    return payload


@app.route("/api/library/import", methods=["POST"])
def api_library_import():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Неверный формат JSON"}), 400
    payload = _normalize_external_playlist_json(payload)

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

        for idx, al in enumerate(payload.get("liked_albums") or []):
            if isinstance(al, dict) and al.get("id"):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO liked_albums (id, source, title, artist, year, cover, track_count, added_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(al["id"]),
                        str(al.get("source") or ("ym" if str(al["id"]).startswith("ym_") else "ytm")),
                        str(al.get("title") or "Альбом")[:140],
                        str(al.get("artist") or "")[:140],
                        str(al.get("year") or "")[:16],
                        str(al.get("cover") or ""),
                        int(al.get("track_count") or 0),
                        now - idx,
                    ),
                )

    return jsonify(
        {
            "ok": True,
            "imported_likes": imported_likes,
            "imported_playlists": imported_playlists,
        }
    )




# ==============================================================================
# ==============================================================================


def _import_playlist_from_ytm_url(url: str) -> tuple[str, list[dict]]:
    """Импортирует плейлист YouTube / YouTube Music по ссылке (ytmusicapi -> yt-dlp fallback)."""
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    list_id = (qs.get("list") or [""])[0].strip()
    title = ""
    tracks: list[dict] = []
    seen: set[str] = set()

    if list_id:
        try:
            pl = get_ytm().get_playlist(list_id, limit=250) or {}
            title = str(pl.get("title") or "").strip()
            for it in pl.get("tracks") or []:
                t = _attach_ytm_inline_views(normalize_ytm_track(it), it)
                if t and t["id"] not in seen:
                    seen.add(t["id"])
                    tracks.append(t)
        except Exception as exc:
            log.debug("ytmusicapi get_playlist(%s) fallback to yt-dlp: %s", list_id, exc)

    if not tracks:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "playlistend": 250,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
        if isinstance(info, dict):
            title = title or str(info.get("title") or "YouTube Music").strip()
            entries = info.get("entries") or ([info] if info.get("id") else [])
            for it in entries:
                if not isinstance(it, dict):
                    continue
                vid = str(it.get("id") or "").strip()
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                artist = str(it.get("channel") or it.get("uploader") or "Неизвестный исполнитель").strip()
                artist = re.sub(r"\s*-\s*Topic$", "", artist, flags=re.I).strip() or artist
                thumbs = it.get("thumbnails") or []
                cover = ""
                if thumbs:
                    best = max(thumbs, key=lambda x: (x.get("width") or 0) * (x.get("height") or 0))
                    cover = str(best.get("url") or "")
                tracks.append({
                    "id": vid,
                    "source": "ytm",
                    "title": str(it.get("title") or "Без названия").strip(),
                    "artist": artist,
                    "album": title or "YouTube Music",
                    "duration": int(it.get("duration") or 0),
                    "cover": cover,
                    "webpage_url": str(it.get("url") or f"https://music.youtube.com/watch?v={vid}"),
                    "artist_id": str(it.get("channel_id") or ""),
                    "album_id": "",
                })
    return (title or "YouTube Music"), tracks


def _import_playlist_from_sc_url(url: str) -> tuple[str, list[dict]]:
    """Импортирует плейлист/сет SoundCloud по ссылке (включая короткие on.soundcloud.com / snd.sc)."""
    resolved = resolve_sc_url(url, limit=200)
    tracks = list(resolved.get("tracks") or [])
    title = ""
    if resolved.get("artists"):
        title = str(resolved["artists"][0].get("name") or "").strip()
    if not title:
        slug = urllib.parse.urlparse(url).path.rstrip("/").split("/")[-1]
        slug = urllib.parse.unquote(slug).replace("-", " ").replace("_", " ").strip()
        title = slug.title() if slug and slug.lower() not in ("sets", "tracks", "likes") else "SoundCloud плейлист"
    return title, tracks


def _import_playlist_from_ym_url(url: str) -> tuple[str, list[dict]]:
    """Импортирует плейлист Яндекс Музыки по ссылке (users/<owner>/playlists/<kind> или /playlists/<uuid>)."""
    client = get_ym_client()
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.strip("/")

    owner = ""
    kind = ""
    uuid_str = ""

    m_user = re.search(r"users/([^/]+)/playlists/(\d+)", path, re.I)
    m_uuid = re.search(r"playlists/([A-Za-z0-9._-]+)", path, re.I)
    if m_user:
        owner, kind = m_user.group(1), m_user.group(2)
    elif m_uuid:
        uuid_str = m_uuid.group(1)

    title = ""
    tracks: list[dict] = []

    # 1. Через официальный клиент yandex-music (если подключён токен)
    if client is not None:
        pl = None
        try:
            if owner and kind:
                pl = client.users_playlists(kind, user_id=owner)
            elif uuid_str:
                if hasattr(client, "playlists_list"):
                    pls = client.playlists_list([uuid_str]) or []
                    pl = pls[0] if pls else None
                if pl is None:
                    r_api = HTTP_SESSION.get(
                        f"https://api.music.yandex.net/playlist/{urllib.parse.quote(uuid_str)}",
                        headers={"Authorization": f"OAuth {load_ym_token_raw()}"},
                        timeout=(6, 12),
                    )
                    if r_api.status_code == 200:
                        res_obj = (r_api.json() or {}).get("result") or {}
                        title = str(res_obj.get("title") or "").strip()
                        raw_t = res_obj.get("tracks") or []
                        ids = []
                        for item in raw_t[:250]:
                            tid = item.get("id") or (item.get("track") or {}).get("id")
                            aid = item.get("albumId")
                            if not aid and isinstance(item.get("track"), dict):
                                albs = item["track"].get("albums") or []
                                if albs:
                                    aid = albs[0].get("id")
                            if tid:
                                ids.append(f"{tid}:{aid}" if aid else str(tid))
                        if ids:
                            full = []
                            for i in range(0, len(ids), 100):
                                full.extend(client.tracks(ids[i : i + 100]) or [])
                            tracks = normalize_ym_tracks(full)
        except Exception as exc:
            log.debug("YM client playlist import error: %s", exc)

        if isinstance(pl, list):
            pl = pl[0] if pl else None
        if pl is not None and not tracks:
            title = str(getattr(pl, "title", "") or "").strip()
            short_tracks = getattr(pl, "tracks", None) or []
            all_ids = [
                f"{t.id}:{t.album_id}" if getattr(t, "album_id", None) else str(t.id)
                for t in short_tracks[:250]
            ]
            full = []
            for i in range(0, len(all_ids), 100):
                full.extend(client.tracks(all_ids[i : i + 100]) or [])
            tracks = normalize_ym_tracks(full)

    # 2. Публичный веб-хэндлер ЯМ (работает даже без токена для открытых плейлистов users/.../playlists/...)
    if not tracks and owner and kind:
        try:
            r_pub = HTTP_SESSION.get(
                "https://music.yandex.ru/handlers/playlist.jsx",
                params={"owner": owner, "kinds": kind},
                headers={"Referer": "https://music.yandex.ru/"},
                timeout=(6, 12),
            )
            if r_pub.status_code == 200:
                pdata = (r_pub.json() or {}).get("playlist") or {}
                title = title or str(pdata.get("title") or "").strip()
                seen = set()
                for it in (pdata.get("tracks") or [])[:250]:
                    if not isinstance(it, dict):
                        continue
                    tid = str(it.get("id") or "").strip()
                    if not tid:
                        continue
                    albs = it.get("albums") or []
                    aid = str(albs[0].get("id") or "") if albs and isinstance(albs[0], dict) else ""
                    rid = f"ym_{tid}:{aid}" if aid else f"ym_{tid}"
                    if rid in seen:
                        continue
                    seen.add(rid)
                    arts = ", ".join(str(a.get("name") or "") for a in (it.get("artists") or []) if isinstance(a, dict) and a.get("name")) or "Неизвестный исполнитель"
                    cov_uri = str(it.get("coverUri") or "").strip()
                    cover = f"https://{cov_uri.replace('%%', '400x400')}" if cov_uri else ""
                    tracks.append({
                        "id": rid,
                        "source": "ym",
                        "title": str(it.get("title") or "Без названия").strip(),
                        "artist": arts,
                        "album": str(albs[0].get("title") or "") if albs and isinstance(albs[0], dict) else "",
                        "duration": int((it.get("durationMs") or 0) // 1000),
                        "cover": cover,
                        "webpage_url": f"https://music.yandex.ru/album/{aid}/track/{tid}" if aid else f"https://music.yandex.ru/track/{tid}",
                        "artist_id": "",
                        "album_id": f"ym_{aid}" if aid else "",
                    })
        except Exception as exc:
            log.debug("YM public playlist handler error: %s", exc)

    if not tracks and client is None:
        raise RuntimeError("Для приватных или коротких ссылок Яндекс Музыки (/playlists/lk...) добавь токен ЯМ в настройках (⚙)")

    return (title or "Плейлист ЯМ"), tracks


@app.route("/api/playlists/import_url", methods=["POST"])
def api_playlist_import_url():
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    custom_name = str(data.get("name") or "").strip()
    if not url or not re.match(r"^https?://", url, re.I):
        return jsonify({"ok": False, "error": "Вставь полную ссылку, начинающуюся с https://"}), 400

    host = (urllib.parse.urlparse(url).hostname or "").lower()
    source_label = ""
    try:
        if any(h in host for h in ("music.yandex.", "yandex.ru", "yandex.com")):
            source_label = "Яндекс Музыка"
            pl_title, tracks = _import_playlist_from_ym_url(url)
        elif any(h in host for h in ("soundcloud.com", "snd.sc")):
            source_label = "SoundCloud"
            pl_title, tracks = _import_playlist_from_sc_url(url)
        elif any(h in host for h in ("youtube.com", "youtu.be")):
            source_label = "YouTube Music"
            pl_title, tracks = _import_playlist_from_ytm_url(url)
        else:
            return jsonify({"ok": False, "error": "Поддерживаются ссылки Яндекс Музыки, SoundCloud и YouTube / YouTube Music"}), 400
    except Exception as exc:
        log.warning("Ошибка импорта плейлиста по ссылке (%s): %s", url, exc)
        return jsonify({"ok": False, "error": str(exc)}), 502

    if not tracks:
        return jsonify({"ok": False, "error": f"Не удалось получить треки из ссылки ({source_label}). Проверь, что плейлист открыт по ссылке."}), 404

    final_name = (custom_name or pl_title or source_label)[:80]
    now = time.time()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO playlists (name, description, created_at) VALUES (?, ?, ?)",
            (final_name, f"Импорт по ссылке ({source_label})", now),
        )
        pid = cur.lastrowid
        for pos, t in enumerate(tracks):
            if isinstance(t, dict) and t.get("id"):
                upsert_track(conn, t)
                conn.execute(
                    "INSERT OR IGNORE INTO playlist_tracks (playlist_id, track_id, position, added_at) VALUES (?, ?, ?, ?)",
                    (pid, str(t["id"]), pos, now),
                )

    return jsonify({
        "ok": True,
        "playlist_id": pid,
        "name": final_name,
        "imported_tracks": len(tracks),
        "source": source_label,
    })


# CUSTOM THEMES & WI-FI ACCOUNT SYNC (6-CHAR CODE + PLAYLIST TRANSFER)
# ==============================================================================

_DEFAULT_CUSTOM_THEME = {
    "enabled": False,
    "name": "Моя тема",
    "accent": "#1ed760",
    "bg": "#0a0a0d",
    "sidebar": "#0d0d12",
    "card": "#14141a",
    "text": "#f5f7fa",
    "bg_image": "",
    "bg_opacity": 0.25,
}


def _load_custom_theme() -> dict:
    try:
        if os.path.exists(CUSTOM_THEME_FILE):
            with open(CUSTOM_THEME_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                out = dict(_DEFAULT_CUSTOM_THEME)
                out.update(data)
                return out
    except Exception:
        pass
    return dict(_DEFAULT_CUSTOM_THEME)


@app.route("/api/settings/theme/custom", methods=["GET", "POST"])
def api_custom_theme():
    if request.method == "GET":
        return jsonify(_load_custom_theme())
    data = request.get_json(silent=True) or {}
    cur = _load_custom_theme()
    for k in ("enabled", "name", "accent", "bg", "sidebar", "card", "text", "bg_image", "bg_opacity"):
        if k in data:
            cur[k] = data[k]
    cur["enabled"] = bool(cur.get("enabled"))
    cur["name"] = str(cur.get("name") or "Моя тема")[:40]
    try:
        cur["bg_opacity"] = max(0.0, min(0.85, float(cur.get("bg_opacity", 0.25))))
    except Exception:
        cur["bg_opacity"] = 0.25
    try:
        atomic_write_json(CUSTOM_THEME_FILE, cur)
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "theme": cur})


import secrets
import socket as _wifi_socket

_WIFI_UDP_PORT = 41820
_wifi_lock = threading.Lock()
_wifi_udp_started = False
_wifi_state = {
    "code": "",
    "code_expires": 0.0,
    "device_name": "",
    "account_name": "",
    "http_port": 8000,
    "paired_host": "",
    "paired_code": "",
    "paired_name": "",
}


def _wifi_get_local_ip() -> str:
    try:
        s = _wifi_socket.socket(_wifi_socket.AF_INET, _wifi_socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return "127.0.0.1"


def _wifi_load_account() -> dict:
    try:
        if os.path.exists(WIFI_ACCOUNT_FILE):
            with open(WIFI_ACCOUNT_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    default_name = "Телефон" if IS_ANDROID else (_wifi_socket.gethostname() or "Мой ПК")
    return {"account_name": default_name, "device_name": default_name}


def _wifi_generate_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def _wifi_ensure_code(force_new: bool = False) -> tuple[str, float]:
    now = time.time()
    with _wifi_lock:
        if force_new or not _wifi_state["code"] or now >= _wifi_state["code_expires"]:
            _wifi_state["code"] = _wifi_generate_code()
            _wifi_state["code_expires"] = now + 900.0  # 15 минут
        return _wifi_state["code"], _wifi_state["code_expires"]


def _wifi_start_udp_responder(http_port: int) -> None:
    global _wifi_udp_started
    with _wifi_lock:
        _wifi_state["http_port"] = int(http_port or 8000)
        if _wifi_udp_started:
            return
        _wifi_udp_started = True

    def _udp_loop():
        try:
            sock = _wifi_socket.socket(_wifi_socket.AF_INET, _wifi_socket.SOCK_DGRAM)
            sock.setsockopt(_wifi_socket.SOL_SOCKET, _wifi_socket.SO_REUSEADDR, 1)
            sock.bind(("", _WIFI_UDP_PORT))
            sock.settimeout(2.0)
        except Exception as exc:
            log.debug("Wi-Fi UDP responder bind skipped: %s", exc)
            return
        while True:
            try:
                data, addr = sock.recvfrom(512)
                msg = data.decode("utf-8", errors="ignore").strip()
                if msg.startswith("RIFT_PAIR:"):
                    req_code = msg.split(":", 1)[1].strip().upper()
                    with _wifi_lock:
                        active_code = _wifi_state["code"]
                        valid = bool(active_code) and time.time() < _wifi_state["code_expires"]
                        port = _wifi_state["http_port"]
                    if valid and req_code == active_code:
                        acc = _wifi_load_account()
                        reply = json.dumps({
                            "app": "Rift",
                            "ip": _wifi_get_local_ip(),
                            "port": port,
                            "name": acc.get("account_name") or "Rift",
                        }, ensure_ascii=False).encode("utf-8")
                        sock.sendto(reply, addr)
            except _wifi_socket.timeout:
                continue
            except Exception:
                continue

    threading.Thread(target=_udp_loop, name="rift-wifi-udp", daemon=True).start()


def _wifi_discover_peer_by_code(code: str, timeout: float = 2.5) -> dict | None:
    sock = _wifi_socket.socket(_wifi_socket.AF_INET, _wifi_socket.SOCK_DGRAM)
    try:
        sock.setsockopt(_wifi_socket.SOL_SOCKET, _wifi_socket.SO_BROADCAST, 1)
        sock.settimeout(0.5)
        payload = f"RIFT_PAIR:{code.upper()}".encode("utf-8")
        targets = ["255.255.255.255"]
        my_ip = _wifi_get_local_ip()
        parts = my_ip.split(".")
        if len(parts) == 4:
            targets.append(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
        deadline = time.time() + timeout
        while time.time() < deadline:
            for t_ip in targets:
                try:
                    sock.sendto(payload, (t_ip, _WIFI_UDP_PORT))
                except Exception:
                    pass
            try:
                raw, addr = sock.recvfrom(1024)
                info = json.loads(raw.decode("utf-8", errors="ignore"))
                if isinstance(info, dict) and info.get("app") == "Rift":
                    info["ip"] = info.get("ip") or addr[0]
                    return info
            except _wifi_socket.timeout:
                continue
            except Exception:
                continue
    finally:
        sock.close()
    return None


@app.route("/api/wifi/account", methods=["GET", "POST"])
def api_wifi_account():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        acc = _wifi_load_account()
        if "account_name" in data:
            acc["account_name"] = str(data["account_name"] or "").strip()[:40] or acc["account_name"]
        atomic_write_json(WIFI_ACCOUNT_FILE, acc)
        return jsonify({"ok": True, "account_name": acc["account_name"]})

    acc = _wifi_load_account()
    code, exp = _wifi_ensure_code(force_new=False)
    port = request.host.split(":")[-1] if ":" in request.host else "8000"
    try:
        port_int = int(port)
    except ValueError:
        port_int = 8000
    _wifi_start_udp_responder(port_int)
    return jsonify({
        "account_name": acc.get("account_name") or "Мой Rift",
        "ip": _wifi_get_local_ip(),
        "port": port_int,
        "code": code,
        "expires_in": max(0, int(exp - time.time())),
        "paired_host": _wifi_state.get("paired_host", ""),
        "paired_name": _wifi_state.get("paired_name", ""),
    })


@app.route("/api/wifi/pair/start", methods=["POST"])
def api_wifi_pair_start():
    code, exp = _wifi_ensure_code(force_new=True)
    port = request.host.split(":")[-1] if ":" in request.host else "8000"
    try:
        port_int = int(port)
    except ValueError:
        port_int = 8000
    _wifi_start_udp_responder(port_int)
    return jsonify({
        "ok": True,
        "code": code,
        "ip": _wifi_get_local_ip(),
        "port": port_int,
        "expires_in": max(0, int(exp - time.time())),
    })


@app.route("/api/wifi/handshake", methods=["POST"])
def api_wifi_handshake():
    data = request.get_json(silent=True) or {}
    req_code = str(data.get("code") or "").strip().upper()
    with _wifi_lock:
        valid = bool(_wifi_state["code"]) and time.time() < _wifi_state["code_expires"] and req_code == _wifi_state["code"]
    if not valid:
        return jsonify({"ok": False, "error": "Неверный или устаревший 6-значный код"}), 403

    acc = _wifi_load_account()
    with get_db() as conn:
        likes_cnt = conn.execute("SELECT COUNT(*) AS c FROM likes").fetchone()["c"]
        pls = []
        for p in conn.execute("SELECT id, name, description FROM playlists ORDER BY created_at DESC").fetchall():
            cnt = conn.execute("SELECT COUNT(*) AS c FROM playlist_tracks WHERE playlist_id = ?", (p["id"],)).fetchone()["c"]
            pls.append({"id": p["id"], "name": p["name"], "description": p["description"] or "", "count": cnt})
    return jsonify({
        "ok": True,
        "account_name": acc.get("account_name") or "Rift",
        "likes_count": likes_cnt,
        "playlists": pls,
    })


@app.route("/api/wifi/library")
def api_wifi_library():
    req_code = str(request.args.get("code") or "").strip().upper()
    with _wifi_lock:
        valid = bool(_wifi_state["code"]) and time.time() < _wifi_state["code_expires"] and req_code == _wifi_state["code"]
    if not valid:
        return jsonify({"error": "Неверный код доступа"}), 403

    want_likes = request.args.get("likes", "1") == "1"
    pl_ids_raw = request.args.get("playlists", "").strip()
    want_ids = {int(x) for x in pl_ids_raw.split(",") if x.strip().isdigit()} if pl_ids_raw else None

    with get_db() as conn:
        likes = []
        if want_likes:
            likes = [
                row_to_track(r)
                for r in conn.execute(
                    "SELECT t.* FROM likes l JOIN tracks t ON t.id = l.track_id ORDER BY l.added_at DESC"
                ).fetchall()
            ]
        playlists = []
        for p in conn.execute("SELECT * FROM playlists ORDER BY created_at DESC").fetchall():
            if want_ids is not None and p["id"] not in want_ids:
                continue
            pt = [
                row_to_track(r)
                for r in conn.execute(
                    "SELECT t.* FROM playlist_tracks pt JOIN tracks t ON t.id = pt.track_id WHERE pt.playlist_id = ? ORDER BY pt.position ASC",
                    (p["id"],),
                ).fetchall()
            ]
            playlists.append({"name": p["name"], "description": p["description"] or "", "tracks": pt})
    return jsonify({"app": "Rift", "version": 1, "likes": likes, "liked_albums": _get_liked_albums_list() if want_likes else [], "playlists": playlists, "history": []})


@app.route("/api/wifi/pair/connect", methods=["POST"])
def api_wifi_pair_connect():
    data = request.get_json(silent=True) or {}
    code = str(data.get("code") or "").strip().upper()
    manual_host = str(data.get("host") or "").strip()
    if len(code) != 6:
        return jsonify({"ok": False, "error": "Код должен состоять ровно из 6 символов"}), 400

    target_base = ""
    if manual_host:
        if not manual_host.startswith("http://") and not manual_host.startswith("https://"):
            manual_host = "http://" + manual_host
        if manual_host.count(":") == 1:
            manual_host += ":8000"
        target_base = manual_host.rstrip("/")
    else:
        peer = _wifi_discover_peer_by_code(code, timeout=2.6)
        if not peer:
            return jsonify({
                "ok": False,
                "error": "Устройство с таким кодом не найдено в Wi-Fi сети. Проверь, что оба устройства на одном Wi-Fi, или укажи IP вручную.",
            }), 404
        target_base = f"http://{peer['ip']}:{peer.get('port', 8000)}"

    try:
        r = HTTP_SESSION.post(f"{target_base}/api/wifi/handshake", json={"code": code}, timeout=(5, 8), proxies={"http": None, "https": None})
        resp = r.json()
        if r.status_code != 200 or not resp.get("ok"):
            return jsonify({"ok": False, "error": resp.get("error") or "Устройство отклонило код"}), 403
        with _wifi_lock:
            _wifi_state["paired_host"] = target_base
            _wifi_state["paired_code"] = code
            _wifi_state["paired_name"] = resp.get("account_name") or target_base
        return jsonify({
            "ok": True,
            "host": target_base,
            "account_name": resp.get("account_name") or "Rift",
            "likes_count": resp.get("likes_count", 0),
            "playlists": resp.get("playlists") or [],
        })
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Не удалось подключиться к {target_base}: {exc}"}), 502


@app.route("/api/wifi/transfer", methods=["POST"])
def api_wifi_transfer():
    data = request.get_json(silent=True) or {}
    host = str(data.get("host") or _wifi_state.get("paired_host") or "").strip().rstrip("/")
    code = str(data.get("code") or _wifi_state.get("paired_code") or "").strip().upper()
    include_likes = bool(data.get("likes", True))
    pl_ids = [str(x) for x in (data.get("playlist_ids") or []) if str(x).isdigit()]
    if not host or len(code) != 6:
        return jsonify({"ok": False, "error": "Сначала подключись к устройству по 6-значному коду"}), 400

    params = {"code": code, "likes": "1" if include_likes else "0"}
    if pl_ids:
        params["playlists"] = ",".join(pl_ids)
    try:
        r = HTTP_SESSION.get(f"{host}/api/wifi/library", params=params, timeout=(6, 25), proxies={"http": None, "https": None})
        if r.status_code != 200:
            return jsonify({"ok": False, "error": "Не удалось получить плейлисты с устройства"}), r.status_code
        payload = r.json()
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Ошибка передачи по Wi-Fi: {exc}"}), 502

    now = time.time()
    imported_likes = 0
    imported_playlists = 0
    with get_db() as conn:
        for idx, t in enumerate(payload.get("likes") or []):
            if isinstance(t, dict) and t.get("id"):
                upsert_track(conn, t)
                conn.execute("INSERT OR IGNORE INTO likes (track_id, added_at) VALUES (?, ?)", (str(t["id"]), now - idx))
                imported_likes += 1
        for idx, al in enumerate(payload.get("liked_albums") or []):
            if isinstance(al, dict) and al.get("id"):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO liked_albums (id, source, title, artist, year, cover, track_count, added_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(al["id"]),
                        str(al.get("source") or ("ym" if str(al["id"]).startswith("ym_") else "ytm")),
                        str(al.get("title") or "Альбом")[:140],
                        str(al.get("artist") or "")[:140],
                        str(al.get("year") or "")[:16],
                        str(al.get("cover") or ""),
                        int(al.get("track_count") or 0),
                        now - idx,
                    ),
                )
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
                        "INSERT OR IGNORE INTO playlist_tracks (playlist_id, track_id, position, added_at) VALUES (?, ?, ?, ?)",
                        (pid, str(t["id"]), pos, now),
                    )
    return jsonify({
        "ok": True,
        "imported_likes": imported_likes,
        "imported_playlists": imported_playlists,
    })



# ==============================================================================
# OFFLINE FOLDER MODE (SEPARATE FOLDER: offline_music/ + LOCAL COVERS + SCAN)
# ==============================================================================

_OFFLINE_AUDIO_EXTS = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".flac": "audio/flac",
    ".wav": "audio/wav",
}
_local_folder_lock = threading.Lock()
_local_folder_files: dict[str, tuple[str, str]] = {}


def _init_offline_db() -> None:
    try:
        os.makedirs(OFFLINE_DIR, exist_ok=True)
        os.makedirs(OFFLINE_COVERS_DIR, exist_ok=True)
    except OSError as exc:
        log.warning("Не удалось создать папку offline_music: %s", exc)
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS offline_downloads (
                track_id TEXT PRIMARY KEY,
                file_name TEXT NOT NULL,
                cover_file TEXT DEFAULT '',
                content_type TEXT DEFAULT 'audio/mpeg',
                size_bytes INTEGER DEFAULT 0,
                downloaded_at REAL NOT NULL
            )
            """
        )


def _sanitize_filename(text: str, max_len: int = 48) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" ._-")
    return cleaned or "track"


def _guess_ext_from_mime(ctype: str, fallback: str = "mp3") -> str:
    ct = (ctype or "").split(";")[0].strip().lower()
    mapping = {
        "audio/mpeg": "mp3",
        "audio/mp3": "mp3",
        "audio/mp4": "m4a",
        "audio/x-m4a": "m4a",
        "audio/aac": "m4a",
        "audio/webm": "webm",
        "audio/ogg": "ogg",
        "audio/opus": "opus",
        "audio/flac": "flac",
        "audio/wav": "wav",
        "audio/x-wav": "wav",
    }
    return mapping.get(ct, fallback or "mp3")


def _serve_file_with_range(file_path: str, content_type: str, range_header: str | None) -> Response:
    try:
        total = os.path.getsize(file_path)
    except OSError:
        return Response(status=404)

    start = 0
    end = max(0, total - 1)
    status = 200
    headers = {
        "Content-Type": content_type or "audio/mpeg",
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
    }

    if range_header:
        m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
        if m:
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
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{total}"

    length = (end - start + 1) if total > 0 else 0
    headers["Content-Length"] = str(length)

    def _stream_chunks():
        with open(file_path, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return Response(stream_with_context(_stream_chunks()), status=status, headers=headers)


def _get_offline_file_info(track_id: str) -> tuple[str, str] | None:
    tid = str(track_id or "").strip()
    if not tid:
        return None
    if tid.startswith("local_"):
        with _local_folder_lock:
            hit = _local_folder_files.get(tid)
        if hit and os.path.exists(hit[0]):
            return hit
        # Пересканируем папку на случай если локальный трек запросили после перезапуска
        _scan_offline_folder_tracks()
        with _local_folder_lock:
            hit = _local_folder_files.get(tid)
        if hit and os.path.exists(hit[0]):
            return hit
        return None

    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT file_name, content_type FROM offline_downloads WHERE track_id = ?",
                (tid,),
            ).fetchone()
        if row and row["file_name"]:
            full_path = os.path.join(OFFLINE_DIR, row["file_name"])
            if os.path.isfile(full_path) and os.path.getsize(full_path) > 0:
                return full_path, str(row["content_type"] or "audio/mpeg")
    except Exception as exc:
        log.debug("offline lookup error for %s: %s", tid, exc)
    return None


def _download_cover_offline(track_id: str, cover_url: str) -> str:
    raw = str(cover_url or "").strip()
    if not raw or raw.startswith("data:") or raw.startswith("/api/offline/cover/"):
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    os.makedirs(OFFLINE_COVERS_DIR, exist_ok=True)
    safe_key = hashlib.sha1(track_id.encode("utf-8")).hexdigest()[:16]
    img_headers = {
        "User-Agent": HTTP_SESSION.headers.get("User-Agent", "Mozilla/5.0"),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "",
        "Cookie": "SOCS=CAI",
    }
    for cand in _build_image_fallback_urls(raw, track_id):
        try:
            r = HTTP_SESSION.get(cand, headers=img_headers, timeout=(4, 7), allow_redirects=True)
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if r.status_code == 200 and ctype.startswith("image/") and len(r.content) > 200:
                ext = "png" if "png" in ctype else ("webp" if "webp" in ctype else "jpg")
                fname = f"{safe_key}.{ext}"
                fpath = os.path.join(OFFLINE_COVERS_DIR, fname)
                tmp = fpath + ".part"
                with open(tmp, "wb") as f:
                    f.write(r.content)
                os.replace(tmp, fpath)
                return fname
        except Exception:
            continue
    return ""


def _download_track_to_offline(track: dict) -> dict:
    tid = str(track.get("id") or "").strip()
    if not tid:
        raise ValueError("Не указан ID трека")
    if track.get("source") == "radio":
        raise ValueError("Прямой эфир радио нельзя скачать в офлайн")

    os.makedirs(OFFLINE_DIR, exist_ok=True)
    os.makedirs(OFFLINE_COVERS_DIR, exist_ok=True)

    lock = get_hls_track_lock(f"offline_dl:{tid}")
    with lock:
        with get_db() as conn:
            upsert_track(conn, track)
            existing = conn.execute(
                "SELECT file_name, cover_file, content_type, size_bytes FROM offline_downloads WHERE track_id = ?",
                (tid,),
            ).fetchone()
        if existing and existing["file_name"]:
            existing_path = os.path.join(OFFLINE_DIR, existing["file_name"])
            if os.path.isfile(existing_path) and os.path.getsize(existing_path) > 0:
                return {
                    "ok": True,
                    "already": True,
                    "track_id": tid,
                    "file_name": existing["file_name"],
                    "size_bytes": os.path.getsize(existing_path),
                    "cover": f"/api/offline/cover/{existing['cover_file']}" if existing["cover_file"] else (track.get("cover") or ""),
                }

        source_url = str(track.get("webpage_url") or "")
        safe_artist = _sanitize_filename(track.get("artist") or "Unknown", 36)
        safe_title = _sanitize_filename(track.get("title") or tid, 48)
        short_hash = hashlib.sha1(tid.encode("utf-8")).hexdigest()[:8]

        audio_bytes: bytes | None = None
        ctype = "audio/mpeg"
        ext = "mp3"

        # 1. Быстрый путь: трек уже целиком в оперативном/дисковом кэше Rift
        cached = hls_cache_get(tid)
        if cached is not None and cached[0]:
            audio_bytes, ctype = cached[0], cached[1]
            ext = _guess_ext_from_mime(ctype, "mp3")

        file_name = f"{safe_artist} - {safe_title} [{short_hash}].{ext}"
        final_path = os.path.join(OFFLINE_DIR, file_name)
        tmp_path = final_path + ".part"

        if audio_bytes is not None:
            with open(tmp_path, "wb") as f:
                f.write(audio_bytes)
            os.replace(tmp_path, final_path)
        else:
            meta = _extract_stream_info_hq(tid, force_refresh=False, source_url=source_url)
            if meta.get("is_cached_bytes"):
                c2 = hls_cache_get(tid)
                if c2 and c2[0]:
                    ctype = c2[1]
                    ext = _guess_ext_from_mime(ctype, meta.get("ext") or "mp3")
                    file_name = f"{safe_artist} - {safe_title} [{short_hash}].{ext}"
                    final_path = os.path.join(OFFLINE_DIR, file_name)
                    tmp_path = final_path + ".part"
                    with open(tmp_path, "wb") as f:
                        f.write(c2[0])
                    os.replace(tmp_path, final_path)
                else:
                    raise RuntimeError("Не удалось получить байты трека")
            elif meta.get("is_hls"):
                meta, init_url, segments = fetch_hls_manifest_and_segments(tid, meta, False, source_url)
                assembled, ctype = assemble_hls_audio(tid, meta, init_url, segments)
                ext = _guess_ext_from_mime(ctype, meta.get("ext") or "mp3")
                file_name = f"{safe_artist} - {safe_title} [{short_hash}].{ext}"
                final_path = os.path.join(OFFLINE_DIR, file_name)
                tmp_path = final_path + ".part"
                with open(tmp_path, "wb") as f:
                    f.write(assembled)
                os.replace(tmp_path, final_path)
            else:
                is_ytm = not tid.startswith(("ym_", "sc_", "free_"))
                tried_profiles: set[str] = set()
                max_attempts = 4 if is_ytm else 2
                downloaded_ok = False
                last_err = "Не удалось скачать поток"

                for attempt in range(max_attempts):
                    hdrs = dict(meta.get("headers") or {})
                    if "User-Agent" not in hdrs:
                        hdrs["User-Agent"] = HTTP_SESSION.headers["User-Agent"]
                    try:
                        with HTTP_SESSION.get(meta["url"], headers=hdrs, stream=True, timeout=(10, 45)) as r:
                            if r.status_code < 400:
                                ctype = r.headers.get("Content-Type") or meta.get("content_type") or "audio/mpeg"
                                ext = _guess_ext_from_mime(ctype, meta.get("ext") or "mp3")
                                file_name = f"{safe_artist} - {safe_title} [{short_hash}].{ext}"
                                final_path = os.path.join(OFFLINE_DIR, file_name)
                                tmp_path = final_path + ".part"
                                written = 0
                                with open(tmp_path, "wb") as out_f:
                                    for ch in r.iter_content(chunk_size=131072):
                                        if ch:
                                            out_f.write(ch)
                                            written += len(ch)
                                if written > 1024:
                                    os.replace(tmp_path, final_path)
                                    downloaded_ok = True
                                    break
                                last_err = "Пустой аудиофайл"
                            else:
                                code = r.status_code
                                prof = str(meta.get("yt_profile") or "")
                                last_err = f"Источник вернул HTTP {code}"
                                if code in (403, 410) and attempt + 1 < max_attempts:
                                    if prof:
                                        tried_profiles.add(prof)
                                    cache_delete(_stream_cache, tid)
                                    meta = extract_stream_info(
                                        tid,
                                        force_refresh=True,
                                        source_url=source_url,
                                        exclude_profiles=tried_profiles if is_ytm else None,
                                    )
                                    continue
                                break
                    except Exception as exc:
                        last_err = str(exc)
                        break

                if not downloaded_ok:
                    try:
                        if os.path.exists(tmp_path):
                            os.remove(tmp_path)
                    except OSError:
                        pass
                    raise RuntimeError(last_err)

        size_bytes = os.path.getsize(final_path)
        cover_file = _download_cover_offline(tid, str(track.get("cover") or ""))
        now = time.time()
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO offline_downloads (track_id, file_name, cover_file, content_type, size_bytes, downloaded_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(track_id) DO UPDATE SET
                    file_name = excluded.file_name,
                    cover_file = CASE WHEN excluded.cover_file != '' THEN excluded.cover_file ELSE offline_downloads.cover_file END,
                    content_type = excluded.content_type,
                    size_bytes = excluded.size_bytes,
                    downloaded_at = excluded.downloaded_at
                """,
                (tid, file_name, cover_file, ctype, size_bytes, now),
            )

        return {
            "ok": True,
            "already": False,
            "track_id": tid,
            "file_name": file_name,
            "size_bytes": size_bytes,
            "cover": f"/api/offline/cover/{cover_file}" if cover_file else (track.get("cover") or ""),
        }


def _scan_offline_folder_tracks() -> tuple[list[dict], int]:
    os.makedirs(OFFLINE_DIR, exist_ok=True)
    tracks: list[dict] = []
    known_files: set[str] = set()
    stale_ids: list[str] = []
    total_bytes = 0

    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT od.track_id, od.file_name, od.cover_file, od.content_type, od.size_bytes, od.downloaded_at,
                   t.source, t.title, t.artist, t.album, t.duration, t.cover, t.webpage_url, t.artist_id, t.album_id
            FROM offline_downloads od
            LEFT JOIN tracks t ON t.id = od.track_id
            ORDER BY od.downloaded_at DESC
            """
        ).fetchall()

        for r in rows:
            fname = str(r["file_name"] or "")
            fpath = os.path.join(OFFLINE_DIR, fname) if fname else ""
            if not fname or not os.path.isfile(fpath):
                stale_ids.append(str(r["track_id"]))
                continue
            known_files.add(fname)
            fsize = os.path.getsize(fpath)
            total_bytes += fsize
            cover_file = str(r["cover_file"] or "")
            if cover_file and os.path.isfile(os.path.join(OFFLINE_COVERS_DIR, cover_file)):
                cov_url = f"/api/offline/cover/{urllib.parse.quote(cover_file)}"
            else:
                cov_url = str(r["cover"] or "")
            tracks.append({
                "id": str(r["track_id"]),
                "source": str(r["source"] or "ytm"),
                "title": str(r["title"] or os.path.splitext(fname)[0]),
                "artist": str(r["artist"] or "Неизвестный исполнитель"),
                "album": str(r["album"] or ""),
                "duration": int(r["duration"] or 0),
                "cover": cov_url,
                "webpage_url": str(r["webpage_url"] or ""),
                "artist_id": str(r["artist_id"] or ""),
                "album_id": str(r["album_id"] or ""),
                "offline": True,
                "file_name": fname,
                "size_bytes": fsize,
                "downloaded_at": float(r["downloaded_at"] or 0.0),
            })

        if stale_ids:
            for sid in stale_ids:
                conn.execute("DELETE FROM offline_downloads WHERE track_id = ?", (sid,))

    # Также подхватываем локальные аудиофайлы, которые пользователь сам закинул в папку offline_music/
    scanned_local: dict[str, tuple[str, str]] = {}
    try:
        entries = sorted(os.listdir(OFFLINE_DIR))
    except OSError:
        entries = []

    for fn in entries:
        if fn in known_files or fn.startswith(".") or fn.endswith(".part"):
            continue
        full = os.path.join(OFFLINE_DIR, fn)
        if not os.path.isfile(full):
            continue
        ext = os.path.splitext(fn)[1].lower()
        if ext not in _OFFLINE_AUDIO_EXTS:
            continue
        lid = "local_" + hashlib.sha1(fn.encode("utf-8")).hexdigest()[:12]
        ctype = _OFFLINE_AUDIO_EXTS[ext]
        scanned_local[lid] = (full, ctype)
        fsize = os.path.getsize(full)
        total_bytes += fsize
        stem = os.path.splitext(fn)[0]
        if " - " in stem:
            art, ttl = stem.split(" - ", 1)
        else:
            art, ttl = "Локальный файл", stem
        tracks.append({
            "id": lid,
            "source": "local",
            "title": ttl.strip() or stem,
            "artist": art.strip() or "Локальный файл",
            "album": "Офлайн-папка",
            "duration": 0,
            "cover": "",
            "webpage_url": "",
            "artist_id": "",
            "album_id": "",
            "offline": True,
            "file_name": fn,
            "size_bytes": fsize,
            "downloaded_at": os.path.getmtime(full),
        })

    with _local_folder_lock:
        _local_folder_files.clear()
        _local_folder_files.update(scanned_local)

    return tracks, total_bytes


@app.route("/api/offline/list")
def api_offline_list():
    tracks, total_bytes = _scan_offline_folder_tracks()
    return jsonify({
        "ok": True,
        "tracks": tracks,
        "ids": [t["id"] for t in tracks],
        "count": len(tracks),
        "total_bytes": total_bytes,
        "folder": OFFLINE_DIR,
        "can_open_folder": bool(sys.platform == "win32" and not IS_ANDROID),
    })


@app.route("/api/offline/download", methods=["POST"])
def api_offline_download():
    data = request.get_json(silent=True) or {}
    track = data.get("track") or data
    try:
        res = _download_track_to_offline(track)
        return jsonify(res)
    except Exception as exc:
        log.warning("Ошибка скачивания трека в офлайн (%s): %s", track.get("id"), exc)
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.route("/api/offline/<track_id>", methods=["DELETE"])
def api_offline_delete(track_id: str):
    tid = str(track_id or "").strip()
    if not tid:
        return jsonify({"ok": False, "error": "Нет ID трека"}), 400

    if tid.startswith("local_"):
        hit = _get_offline_file_info(tid)
        if hit and os.path.isfile(hit[0]):
            try:
                os.remove(hit[0])
            except OSError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 500
        with _local_folder_lock:
            _local_folder_files.pop(tid, None)
        return jsonify({"ok": True, "deleted": True})

    with get_db() as conn:
        row = conn.execute(
            "SELECT file_name, cover_file FROM offline_downloads WHERE track_id = ?",
            (tid,),
        ).fetchone()
        conn.execute("DELETE FROM offline_downloads WHERE track_id = ?", (tid,))

    if row:
        for base_d, fn in ((OFFLINE_DIR, row["file_name"]), (OFFLINE_COVERS_DIR, row["cover_file"])):
            if fn:
                fp = os.path.join(base_d, fn)
                try:
                    if os.path.isfile(fp):
                        os.remove(fp)
                except OSError:
                    pass
    return jsonify({"ok": True, "deleted": True})


@app.route("/api/offline/clear", methods=["POST"])
def api_offline_clear():
    with get_db() as conn:
        rows = conn.execute("SELECT file_name, cover_file FROM offline_downloads").fetchall()
        conn.execute("DELETE FROM offline_downloads")
    removed = 0
    for r in rows:
        for base_d, fn in ((OFFLINE_DIR, r["file_name"]), (OFFLINE_COVERS_DIR, r["cover_file"])):
            if fn:
                fp = os.path.join(base_d, fn)
                try:
                    if os.path.isfile(fp):
                        os.remove(fp)
                        if base_d == OFFLINE_DIR:
                            removed += 1
                except OSError:
                    pass
    return jsonify({"ok": True, "removed": removed})


@app.route("/api/offline/open_folder", methods=["POST"])
def api_offline_open_folder():
    os.makedirs(OFFLINE_DIR, exist_ok=True)
    if sys.platform == "win32" and not IS_ANDROID:
        try:
            os.startfile(OFFLINE_DIR)
            return jsonify({"ok": True, "folder": OFFLINE_DIR})
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": False, "error": f"Папка офлайн-музыки: {OFFLINE_DIR}", "folder": OFFLINE_DIR}), 400


@app.route("/api/offline/cover/<path:filename>")
def api_offline_cover(filename: str):
    safe = os.path.basename(filename)
    if not safe or safe != filename:
        return Response(status=400)
    fpath = os.path.join(OFFLINE_COVERS_DIR, safe)
    if not os.path.isfile(fpath):
        return Response(status=404)
    ext = os.path.splitext(safe)[1].lower()
    ctype = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
    with open(fpath, "rb") as f:
        data = f.read()
    return Response(data, status=200, headers={"Content-Type": ctype, "Cache-Control": "public, max-age=604800"})


@app.route("/api/offline/file/<track_id>")
def api_offline_file_download(track_id: str):
    hit = _get_offline_file_info(track_id)
    if hit is None:
        return jsonify({"error": "Трек не скачан"}), 404
    fpath, ctype = hit
    fname = os.path.basename(fpath)
    resp = _serve_file_with_range(fpath, ctype, request.headers.get("Range"))
    resp.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{urllib.parse.quote(fname)}"
    return resp



# ==============================================================================
# LIKED ALBUMS & CUSTOM COVERS / WALLPAPER MEDIA (v8.2.7)
# ==============================================================================

_CUSTOM_COVER_TYPES = {"track", "playlist", "artist", "album", "wallpaper"}
_ALLOWED_IMG_EXTS = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _init_custom_media_and_albums_db() -> None:
    try:
        os.makedirs(CUSTOM_MEDIA_DIR, exist_ok=True)
    except OSError as exc:
        log.warning("Не удалось создать папку custom_media: %s", exc)
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS liked_albums (
                id TEXT PRIMARY KEY,
                source TEXT DEFAULT 'ytm',
                title TEXT NOT NULL,
                artist TEXT DEFAULT '',
                year TEXT DEFAULT '',
                cover TEXT DEFAULT '',
                track_count INTEGER DEFAULT 0,
                added_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS custom_covers (
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                cover_url TEXT NOT NULL,
                file_name TEXT DEFAULT '',
                updated_at REAL NOT NULL,
                PRIMARY KEY (entity_type, entity_id)
            )
            """
        )


def _get_liked_albums_list() -> list[dict]:
    try:
        with get_db() as conn:
            rows = conn.execute(
                "SELECT id, source, title, artist, year, cover, track_count FROM liked_albums ORDER BY added_at DESC"
            ).fetchall()
        return [
            {
                "id": str(r["id"]),
                "source": str(r["source"] or "ytm"),
                "title": str(r["title"] or "Альбом"),
                "artist": str(r["artist"] or ""),
                "year": str(r["year"] or ""),
                "cover": str(r["cover"] or ""),
                "track_count": int(r["track_count"] or 0),
            }
            for r in rows
        ]
    except Exception:
        return []


def _detect_image_ext(raw: bytes, orig_name: str = "") -> str:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    ext = os.path.splitext(orig_name or "")[1].lower()
    if ext in _ALLOWED_IMG_EXTS:
        return ext
    return ""


@app.route("/api/albums/like/toggle", methods=["POST"])
def api_toggle_like_album():
    data = request.get_json(silent=True) or {}
    alb = data.get("album") or data
    aid = str(alb.get("id") or "").strip()
    if not aid:
        return jsonify({"ok": False, "error": "Не указан id альбома"}), 400

    with get_db() as conn:
        existing = conn.execute("SELECT 1 FROM liked_albums WHERE id = ?", (aid,)).fetchone()
        if existing:
            conn.execute("DELETE FROM liked_albums WHERE id = ?", (aid,))
            liked = False
        else:
            src_val = str(alb.get("source") or ("ym" if aid.startswith("ym_") else "ytm"))
            conn.execute(
                """
                INSERT INTO liked_albums (id, source, title, artist, year, cover, track_count, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    src_val,
                    str(alb.get("title") or "Альбом")[:140],
                    str(alb.get("artist") or "")[:140],
                    str(alb.get("year") or "")[:16],
                    str(alb.get("cover") or ""),
                    int(alb.get("track_count") or 0),
                    time.time(),
                ),
            )
            liked = True
    return jsonify({"ok": True, "liked": liked, "album_id": aid})


@app.route("/api/covers/custom", methods=["GET", "POST", "DELETE"])
def api_custom_covers():
    if request.method == "GET":
        with get_db() as conn:
            rows = conn.execute("SELECT entity_type, entity_id, cover_url FROM custom_covers").fetchall()
        return jsonify({
            "ok": True,
            "covers": {f"{r['entity_type']}:{r['entity_id']}": str(r["cover_url"]) for r in rows if r["cover_url"]},
        })

    data = request.get_json(silent=True) or {}
    etype = str(data.get("entity_type") or "").strip().lower()
    eid = str(data.get("entity_id") or "").strip()
    if etype not in _CUSTOM_COVER_TYPES or not eid:
        return jsonify({"ok": False, "error": "Неверный тип или ID объекта"}), 400

    if request.method == "DELETE":
        with get_db() as conn:
            row = conn.execute(
                "SELECT file_name FROM custom_covers WHERE entity_type = ? AND entity_id = ?",
                (etype, eid),
            ).fetchone()
            conn.execute(
                "DELETE FROM custom_covers WHERE entity_type = ? AND entity_id = ?",
                (etype, eid),
            )
            still_used = False
            if row and row["file_name"]:
                still_used = bool(
                    conn.execute(
                        "SELECT 1 FROM custom_covers WHERE file_name = ? LIMIT 1",
                        (row["file_name"],),
                    ).fetchone()
                )
        if row and row["file_name"] and not still_used:
            fp = os.path.join(CUSTOM_MEDIA_DIR, os.path.basename(row["file_name"]))
            try:
                if os.path.isfile(fp):
                    os.remove(fp)
            except OSError:
                pass
        return jsonify({"ok": True, "deleted": True, "key": f"{etype}:{eid}"})

    cover_url = str(data.get("cover_url") or "").strip()
    if cover_url.startswith("//"):
        cover_url = "https:" + cover_url
    if not cover_url or not (
        cover_url.startswith(("http://", "https://", "/api/custom_media/", "/api/offline/cover/", "data:image/"))
    ):
        return jsonify({"ok": False, "error": "Укажи корректную ссылку на картинку или загрузи файл"}), 400

    file_name = ""
    if cover_url.startswith("/api/custom_media/"):
        file_name = os.path.basename(cover_url.split("?", 1)[0])

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO custom_covers (entity_type, entity_id, cover_url, file_name, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                cover_url = excluded.cover_url,
                file_name = excluded.file_name,
                updated_at = excluded.updated_at
            """,
            (etype, eid, cover_url, file_name, time.time()),
        )
    return jsonify({"ok": True, "key": f"{etype}:{eid}", "cover_url": cover_url})


@app.route("/api/covers/upload", methods=["POST"])
def api_custom_cover_upload():
    os.makedirs(CUSTOM_MEDIA_DIR, exist_ok=True)
    raw = b""
    orig_name = ""
    etype = ""
    eid = ""

    if "file" in request.files:
        fobj = request.files["file"]
        orig_name = str(fobj.filename or "")
        raw = fobj.read(10 * 1024 * 1024 + 1)
        etype = str(request.form.get("entity_type") or "").strip().lower()
        eid = str(request.form.get("entity_id") or "").strip()
    else:
        data = request.get_json(silent=True) or {}
        b64_str = str(data.get("image_data") or "").strip()
        orig_name = str(data.get("filename") or "")
        etype = str(data.get("entity_type") or "").strip().lower()
        eid = str(data.get("entity_id") or "").strip()
        if b64_str.startswith("data:image/") and "," in b64_str:
            b64_payload = b64_str.split(",", 1)[1]
            try:
                raw = base64.b64decode(b64_payload)
            except Exception:
                return jsonify({"ok": False, "error": "Повреждённые данные изображения"}), 400

    if not raw:
        return jsonify({"ok": False, "error": "Файл изображения не передан"}), 400
    if len(raw) > 10 * 1024 * 1024:
        return jsonify({"ok": False, "error": "Картинка слишком большая (максимум 10 МБ)"}), 413

    ext = _detect_image_ext(raw, orig_name)
    if not ext:
        return jsonify({"ok": False, "error": "Поддерживаются JPG, PNG, WebP и GIF"}), 400

    digest = hashlib.sha1(raw).hexdigest()[:18]
    fname = f"img_{digest}{ext}"
    fpath = os.path.join(CUSTOM_MEDIA_DIR, fname)
    tmp_path = fpath + ".part"
    with open(tmp_path, "wb") as out_f:
        out_f.write(raw)
    os.replace(tmp_path, fpath)

    public_url = f"/api/custom_media/{fname}"

    if etype == "wallpaper":
        cur = _load_custom_theme()
        cur["bg_image"] = public_url
        cur["enabled"] = True
        try:
            atomic_write_json(CUSTOM_THEME_FILE, cur)
        except Exception as exc:
            log.warning("Не удалось сохранить wallpaper в custom_theme.json: %s", exc)
    elif etype in _CUSTOM_COVER_TYPES and eid:
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO custom_covers (entity_type, entity_id, cover_url, file_name, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                    cover_url = excluded.cover_url,
                    file_name = excluded.file_name,
                    updated_at = excluded.updated_at
                """,
                (etype, eid, public_url, fname, time.time()),
            )

    return jsonify({"ok": True, "url": public_url, "file_name": fname})


@app.route("/api/custom_media/<path:filename>")
def api_custom_media_file(filename: str):
    safe = os.path.basename(filename)
    if not safe or safe != filename:
        return Response(status=400)
    fpath = os.path.join(CUSTOM_MEDIA_DIR, safe)
    if not os.path.isfile(fpath):
        return Response(status=404)
    ext = os.path.splitext(safe)[1].lower()
    ctype = _ALLOWED_IMG_EXTS.get(ext, "image/jpeg")
    with open(fpath, "rb") as f:
        data = f.read()
    return Response(
        data,
        status=200,
        headers={
            "Content-Type": ctype,
            "Cache-Control": "public, max-age=604800",
            "Access-Control-Allow-Origin": "*",
        },
    )


# WEB UI ROUTES (SEPARATE TEMPLATES & STATIC ASSETS)
# ==============================================================================


@app.route("/island")
def island_page():
    resp = Response(
        render_template("island.html", app_version=APP_VERSION),
        mimetype="text/html",
        headers={"Cache-Control": "no-store"},
    )
    return resp


@app.route("/")
def index():
    resp = Response(
        render_template("player.html", app_version=APP_VERSION),
        mimetype="text/html",
        headers={"Cache-Control": "no-store"},
    )
    return resp


init_db()
_init_offline_db()
_init_custom_media_and_albums_db()
_boot_ui = _load_ui_settings()
_player_live_state["theme"] = _boot_ui["theme"]
_player_live_state["preset"] = _boot_ui["preset"]


def trim_backend_memory(aggressive: bool = False) -> None:
    """Чистит просроченные записи кэшей и освобождает неиспользуемую ОЗУ Python."""
    now = time.time()
    try:
        with _cache_lock:
            for store in (_data_cache, _stream_cache):
                expired = [k for k, v in list(store.items()) if isinstance(v, tuple) and len(v) >= 2 and now > v[1]]
                for k in expired:
                    store.pop(k, None)
                # Если словарь разросся — подрезаем до 80 самых свежих записей
                if len(store) > 90:
                    by_exp = sorted(store.items(), key=lambda kv: kv[1][1] if isinstance(kv[1], tuple) and len(kv[1]) >= 2 else 0.0)
                    for k, _ in by_exp[: len(store) - 70]:
                        store.pop(k, None)
    except Exception:
        pass
    try:
        global _img_cache_bytes
        with _img_cache_lock:
            if aggressive:
                _img_mem_cache.clear()
                _img_cache_bytes = 0
            else:
                exp_imgs = [k for k, v in list(_img_mem_cache.items()) if now > v[2]]
                for k in exp_imgs:
                    ev = _img_mem_cache.pop(k, None)
                    if ev:
                        _img_cache_bytes = max(0, _img_cache_bytes - len(ev[0]))
    except Exception:
        pass
    gc.collect()


def run_server(host: str = "127.0.0.1", port: int = 8000) -> None:
    try:
        from waitress import serve

        log.info("Rift v%s (Waitress WSGI): http://%s:%s", APP_VERSION, host, port)
        serve(app, host=host, port=port, threads=16, channel_timeout=60, _quiet=True)
    except ImportError:
        log.info("Rift v%s (Flask dev server): http://%s:%s", APP_VERSION, host, port)
        app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)
    except Exception:
        log.exception("Критическая ошибка запуска локального HTTP-сервера Rift")
        raise


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    host = os.environ.get("HOST", "0.0.0.0")
    try:
        run_server(host=host, port=port)
    finally:
        shutdown_backend()
