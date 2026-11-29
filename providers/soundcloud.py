"""Провайдер SoundCloud без токена: __sc_hydration / JS client_id, track_authorization, yt-dlp fallback."""

from __future__ import annotations

import hashlib
import re
import threading
import time

import yt_dlp

from config import HTTP_SESSION
from db import get_db, save_tracks_bulk
from logger import get_logger
from providers import (
    best_thumbnail,
    enforce_artist_variety,
    parse_duration_seconds,
)

log = get_logger("providers.soundcloud")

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
                    log.info("Получен рабочий публичный SoundCloud client_id (len=%d).", len(cid))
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
        except Exception as _exc:
            log.debug("SoundCloud client_id network error (сбрасываю сокеты): %s", _exc)
            try:
                HTTP_SESSION.close()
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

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
        except Exception as exc:
            log.debug("SoundCloud api_get ошибка (attempt=%d): %s", attempt, exc)
            try:
                HTTP_SESSION.close()
            except Exception:
                pass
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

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


