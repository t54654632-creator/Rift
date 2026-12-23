"""Провайдер Яндекс Музыки: OAuth, поиск, артисты, альбомы, чарты, Моя волна (320k), LRC-тексты."""

from __future__ import annotations

import os
import re
import threading
import urllib.parse

import config
from config import HTTP_SESSION, YM_TOKEN_FILE
from db import get_db, save_tracks_bulk
from logger import get_logger
from providers import (
    LRC_LINE_RE,
    enforce_artist_variety,
    normalize_artist_key,
    parse_lrc_lines,
)

try:
    from yandex_music import Client as YMClient
except ImportError:
    YMClient = None

log = get_logger("providers.yandex")

_ym_lock = threading.Lock()
_ym_instance = None
_ym_error: str | None = None


def get_ym_error() -> str | None:
    return _ym_error


def reset_ym_client() -> None:
    global _ym_instance, _ym_error
    with _ym_lock:
        _ym_instance = None
        _ym_error = None
    log.info("Клиент Яндекс Музыки сброшен для повторной авторизации.")


def save_ym_token(token_value: str) -> None:
    val = str(token_value or "").strip()
    content = "# Yandex Music OAuth token\n" + (val + "\n" if val else "")
    config.atomic_write_text(YM_TOKEN_FILE, content)
    reset_ym_client()
    log.info("Токен Яндекс Музыки сохранён атомарно (установлен=%s).", bool(val))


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
            log.info("Яндекс Музыка успешно авторизована.")
            return _ym_instance
        except Exception as e:
            _ym_error = f"Ошибка авторизации ЯМ: {e}"
            log.warning("Ошибка авторизации Яндекс Музыки: %s", e)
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
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

        if len(raw_tracks) < track_limit:
            try:
                s_tr = client.search(query, type_="track", page=0, nocorrect=False)
                if s_tr and getattr(s_tr, "tracks", None) and s_tr.tracks.results:
                    raw_tracks.extend(s_tr.tracks.results)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

        if len(raw_artists) < 3 and artist_limit > 0:
            try:
                s_ar = client.search(query, type_="artist", page=0, nocorrect=False)
                if s_ar and getattr(s_ar, "artists", None) and s_ar.artists.results:
                    raw_artists.extend(s_ar.artists.results)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

    if artist_obj is None:
        try:
            alist = client.artists([raw_id]) or []
            if alist:
                artist_obj = alist[0]
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

    # Добираем полную дискографию (до 50 треков), чтобы не ограничиваться только топ-10
    if len(raw_tracks) < 25 and hasattr(client, "artists_tracks"):
        try:
            atr = client.artists_tracks(raw_id, page=0, page_size=50)
            if atr and getattr(atr, "tracks", None):
                raw_tracks.extend(atr.tracks)
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

    if not raw_albums and hasattr(client, "artists_direct_albums"):
        try:
            aal = client.artists_direct_albums(raw_id, page=0, page_size=20)
            if aal and getattr(aal, "albums", None):
                raw_albums.extend(aal.albums)
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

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
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)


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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)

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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    try:
        s2 = client.search(primary, type_="track", page=0)
        tres = getattr(getattr(s2, "tracks", None), "results", None) or []
        for tr in tres:
            arts = getattr(tr, "artists", None) or []
            if arts and getattr(arts[0], "id", None):
                return str(arts[0].id), str(getattr(arts[0], "name", None) or primary)
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    return None, primary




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
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    return ""




def fetch_ym_synced_lyrics(
    track_id: str,
    title: str = "",
    artist: str = "",
    duration: int = 0,
    parsed=None,
    allow_title_only: bool = False,
) -> dict | None:
    """Получает официальные синхронизированные LRC-тексты из Яндекс Музыки со строгой проверкой совпадения."""
    client = get_ym_client()
    if client is None:
        return None

    from lyrics import parse_track_metadata_for_lyrics, score_lyrics_candidate

    ym_num_id = ""
    matched_title = ""
    matched_artist = ""

    if track_id.startswith("ym_") and not allow_title_only:
        ym_num_id = track_id[3:].split(":")[0].strip()
    elif title:
        pq = parsed or parse_track_metadata_for_lyrics(title, artist)
        queries: list[str] = []
        if pq.primary_artist and pq.clean_title:
            queries.append(f"{pq.primary_artist} {pq.clean_title}")
        if len(pq.artists) >= 2 and pq.clean_title:
            queries.append(f"{pq.artists[1]} {pq.clean_title}")
        if not queries and pq.clean_title:
            queries.append(pq.clean_title)

        best_hit = None
        best_score = -1.0
        seen_hits: set[str] = set()
        for q in dict.fromkeys(queries):
            try:
                hits = search_ym_tracks(q, limit=6)
            except Exception as exc:
                log.debug("Ошибка поиска текста в ЯМ (%s): %s", q, exc)
                continue
            for h in hits:
                hid = h.get("id") or ""
                if not hid or hid in seen_hits:
                    continue
                seen_hits.add(hid)
                ok, sc = score_lyrics_candidate(
                    pq,
                    cand_title=h.get("title") or "",
                    cand_artist=h.get("artist") or "",
                    cand_duration=int(h.get("duration") or 0),
                    target_duration=duration,
                    has_synced=True,
                    allow_title_only=allow_title_only,
                )
                if ok and sc > best_score:
                    best_score = sc
                    best_hit = h
            if best_hit and best_score >= 95.0:
                break

        if best_hit:
            ym_num_id = best_hit["id"][3:].split(":")[0].strip()
            matched_title = best_hit.get("title") or ""
            matched_artist = best_hit.get("artist") or ""
            log.debug(
                "ЯМ текст найден по совпадению: «%s — %s» (score=%.1f)",
                matched_artist,
                matched_title,
                best_score,
            )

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
                    "matched_title": matched_title,
                    "matched_artist": matched_artist,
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
                    "matched_title": matched_title,
                    "matched_artist": matched_artist,
                }
        except Exception:
            continue
    return None
