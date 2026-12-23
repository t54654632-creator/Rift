"""Провайдер YouTube Music + адаптивный маршрутизатор потоков (ЯМ / SoundCloud / YTM) с автообходом 403."""

from __future__ import annotations

import threading

import yt_dlp
from ytmusicapi import YTMusic

from config import IS_ANDROID, STREAM_CACHE_TTL
from db import _stream_cache, cache_get, cache_set, get_db
from logger import get_logger
from providers import best_thumbnail, parse_duration_seconds
from providers.soundcloud import extract_sc_stream_info
from providers.yandex import extract_ym_stream_info

log = get_logger("providers.youtube")

_ytm_lock = threading.Lock()
_ytm_instance: YTMusic | None = None

# Упорядоченные профили YouTube player_client:
# при HTTP 403 от googlevideo.com api_stream автоматически переключается на следующий профиль
# и запоминает первый рабочий для мгновенного старта следующих треков.
YT_CLIENT_PROFILES: list[tuple[str, dict]] = [
    ("default", {"skip": ["translated_subs"]}),
    ("android", {"player_client": ["android"], "skip": ["hls", "dash", "translated_subs"]}),
    ("tv_mweb", {"player_client": ["tv", "mweb"], "skip": ["translated_subs"]}),
    ("android_vr", {"player_client": ["android_vr"], "skip": ["hls", "dash", "translated_subs"]}),
    ("ios", {"player_client": ["ios"], "skip": ["translated_subs"]}),
]

_yt_profile_lock = threading.Lock()
_preferred_yt_profile: str = "default"


def get_ytm() -> YTMusic:
    global _ytm_instance
    with _ytm_lock:
        if _ytm_instance is None:
            _ytm_instance = YTMusic()
        return _ytm_instance


def set_preferred_yt_profile(profile_name: str) -> None:
    global _preferred_yt_profile
    valid = {name for name, _ in YT_CLIENT_PROFILES}
    if profile_name in valid:
        with _yt_profile_lock:
            if _preferred_yt_profile != profile_name:
                log.info("YTM: выбран рабочий профиль клиента '%s'", profile_name)
                _preferred_yt_profile = profile_name


def _ordered_yt_profiles(exclude_profiles: set[str] | None = None) -> list[tuple[str, dict]]:
    excluded = exclude_profiles or set()
    with _yt_profile_lock:
        pref = _preferred_yt_profile
    ordered = sorted(
        YT_CLIENT_PROFILES,
        key=lambda item: (0 if item[0] == pref else 1),
    )
    return [item for item in ordered if item[0] not in excluded]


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


def _build_yt_stream_meta(info: dict, profile_name: str) -> dict:
    if "entries" in info and info["entries"]:
        info = info["entries"][0]

    direct_url = info.get("url")
    http_headers = dict(info.get("http_headers") or {})
    ext = str(info.get("ext") or "m4a").lower()
    protocol = str(info.get("protocol") or "").lower()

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
            if "m3u8" not in str(f.get("protocol") or "").lower()
        ]
        chosen_pool = progressive or audio_formats or formats
        if not chosen_pool:
            raise RuntimeError("Аудиопоток недоступен")
        # Приоритет аудио-only потокам без видео (быстрее буферизуются), затем по битрейту
        chosen = max(
            chosen_pool,
            key=lambda f: (
                1 if f.get("vcodec") in (None, "none") else 0,
                float(f.get("abr") or f.get("tbr") or 0),
            ),
        )
        direct_url = chosen["url"]
        http_headers = dict(chosen.get("http_headers") or http_headers)
        ext = str(chosen.get("ext") or ext).lower()
        protocol = str(chosen.get("protocol") or protocol).lower()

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
    return {
        "url": direct_url,
        "headers": http_headers,
        "ext": ext,
        "content_type": mime_map.get(ext, "audio/mpeg") if is_hls else mime_map.get(ext, "audio/mp4"),
        "is_hls": is_hls,
        "duration": parse_duration_seconds(info.get("duration") or 0),
        "yt_profile": profile_name,
        "format_id": info.get("format_id"),
    }


def extract_stream_info(
    track_id: str,
    force_refresh: bool = False,
    source_url: str = "",
    exclude_profiles: set[str] | None = None,
) -> dict:
    if not force_refresh and not exclude_profiles:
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
    # Не форсируем строго один ext=m4a — YouTube часто отдаёт рабочим только webm/opus или m4a
    fmt = (
        "bestaudio[protocol^=http][protocol!=m3u8_native][protocol!=m3u8]/"
        "bestaudio/best[acodec!=none]/best"
    )

    profiles = _ordered_yt_profiles(exclude_profiles)
    if not profiles:
        profiles = list(YT_CLIENT_PROFILES)

    last_err: Exception | None = None
    for profile_name, yt_args in (profiles[:2] if IS_ANDROID else profiles):
        opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "no_check_formats": True,
            "geo_bypass": True,
            "source_address": "0.0.0.0",  # IPv4: YouTube часто отдаёт 403 по IPv6-подсетям
            "socket_timeout": 10,
            "retries": 1,
            "nocheckcertificate": True,
            "format": fmt,
            "extractor_args": {"youtube": dict(yt_args)},
        }
        if IS_ANDROID:
            # Follow the system route, including IPv6-only VPNs. Never bind to a physical interface.
            opts.pop("source_address", None)
            opts.update(socket_timeout=5, retries=0, extractor_retries=0,
                        format="bestaudio[protocol=https][ext=m4a]/bestaudio[protocol=https]/best[protocol=https][acodec!=none]/bestaudio")
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target_url, download=False)
            if not info:
                raise RuntimeError("Пустой ответ от yt-dlp")
            stream_meta = _build_yt_stream_meta(info, profile_name)
            cache_set(_stream_cache, track_id, stream_meta, STREAM_CACHE_TTL)
            return stream_meta
        except Exception as exc:
            last_err = exc
            log.debug("YTM профиль '%s' не смог извлечь %s: %s", profile_name, track_id, exc)
            continue

    raise RuntimeError(f"Не удалось извлечь поток YouTube Music ({last_err})")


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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    return None
