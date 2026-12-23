"""Слой данных Rift: SQLite (WAL + busy_timeout + checkpoint), кэш метаданных и аудиокэш."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import config
from logger import get_logger

log = get_logger("db")

_cache_lock = threading.Lock()
_stream_cache: dict[str, tuple[dict, float]] = {}
_data_cache: dict[str, tuple[object, float]] = {}
_hls_audio_cache: OrderedDict[str, tuple[bytes, str, float]] = OrderedDict()
_hls_track_locks: dict[str, threading.Lock] = {}
_audio_disk_lock = threading.Lock()
_audio_prefetch_inflight: set[str] = set()

class _ResilientPool:
    """Обёртка над ThreadPoolExecutor, которая сама пересоздаёт пул после shutdown (критично для Android/Chaquopy)."""

    def __init__(self, max_workers: int, thread_name_prefix: str):
        self._max_workers = max_workers
        self._prefix = thread_name_prefix
        self._lock = threading.Lock()
        self._pool: ThreadPoolExecutor | None = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix=thread_name_prefix
        )

    def _ensure_unlocked(self) -> ThreadPoolExecutor:
        if self._pool is None or getattr(self._pool, "_shutdown", False):
            self._pool = ThreadPoolExecutor(
                max_workers=self._max_workers, thread_name_prefix=self._prefix
            )
            log.info("Пересоздан рабочий пул %s (max_workers=%d)", self._prefix, self._max_workers)
        return self._pool

    def ensure_ready(self) -> None:
        with self._lock:
            self._ensure_unlocked()

    def submit(self, fn, *args, **kwargs):
        with self._lock:
            pool = self._ensure_unlocked()
            try:
                return pool.submit(fn, *args, **kwargs)
            except RuntimeError:
                self._pool = ThreadPoolExecutor(
                    max_workers=self._max_workers, thread_name_prefix=self._prefix
                )
                return self._pool.submit(fn, *args, **kwargs)

    def shutdown(self, wait: bool = False, cancel_futures: bool = True) -> None:
        with self._lock:
            p = self._pool
            self._pool = None
        if p is not None:
            p.shutdown(wait=wait, cancel_futures=cancel_futures)


_prefetch_pool = _ResilientPool(max_workers=3, thread_name_prefix="rift-prefetch")
_search_pool = _ResilientPool(max_workers=4, thread_name_prefix="rift-search")


class RequestConnection(sqlite3.Connection):
    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close()


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=15, factory=RequestConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def init_db() -> None:
    os.makedirs(os.path.dirname(os.path.abspath(config.DB_PATH)), exist_ok=True)
    with get_db() as conn:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA cache_size = -16000")
        except sqlite3.DatabaseError as exc:
            log.warning("Не удалось применить PRAGMA WAL/cache_size: %s", exc)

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
        # Удаляем только устаревшие вырезанные провайдеры (оставляя ym, ytm, sc)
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
        except sqlite3.DatabaseError as exc:
            log.warning("Ошибка очистки устаревших записей в БД: %s", exc)
    log.info("SQLite БД инициализирована: %s", config.DB_PATH)


def close_db_cleanly() -> None:
    """Сбрасывает и усекает WAL-журнал (PRAGMA wal_checkpoint(TRUNCATE)) при выходе."""
    if not os.path.exists(config.DB_PATH):
        return
    conn = None
    try:
        conn = get_db()
        row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        conn.commit()
        if row is not None:
            log.info(
                "SQLite WAL checkpoint выполнен (busy=%s, log=%s, checkpointed=%s)",
                row[0], row[1], row[2],
            )
        else:
            log.info("SQLite WAL checkpoint выполнен.")
    except Exception:
        log.exception("Ошибка при выполнении SQLite WAL checkpoint")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                log.debug("Ошибка закрытия соединения SQLite: %s", exc)


def shutdown_pools() -> None:
    """Останавливает фоновые пулы предзагрузки и поиска без блокировки."""
    for name, pool in (("prefetch", _prefetch_pool), ("search", _search_pool)):
        try:
            pool.shutdown(wait=False, cancel_futures=True)
            log.debug("Пул %s остановлен.", name)
        except Exception as exc:
            log.debug("Ошибка остановки пула %s: %s", name, exc)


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
        log.exception("Не удалось сохранить пакет треков (%d шт.) в SQLite", len(tracks))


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
# IN-MEMORY TTL CACHE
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
# AUDIO MEMORY + DISK CACHE (С ЖЁСТКИМ ЛИМИТОМ И АТОМАРНОЙ ЗАПИСЬЮ)
# ==============================================================================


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
        os.path.join(config.AUDIO_CACHE_DIR, f"{safe}.bin"),
        os.path.join(config.AUDIO_CACHE_DIR, f"{safe}.meta"),
    )


def _prune_disk_audio_cache() -> None:
    try:
        if not os.path.isdir(config.AUDIO_CACHE_DIR):
            return
        entries = []
        total = 0
        for name in os.listdir(config.AUDIO_CACHE_DIR):
            if name.endswith(".tmp"):
                # Удаляем осиротевшие временные файлы после аварийного выключения ПК
                p_tmp = os.path.join(config.AUDIO_CACHE_DIR, name)
                try:
                    if time.time() - os.path.getmtime(p_tmp) > 300:
                        os.remove(p_tmp)
                except OSError:
                    pass
                continue
            if not name.endswith(".bin"):
                continue
            p = os.path.join(config.AUDIO_CACHE_DIR, name)
            try:
                st = os.stat(p)
                if st.st_size <= 0:
                    os.remove(p)
                    continue
                entries.append((st.st_mtime, st.st_size, p))
                total += st.st_size
            except OSError as exc:
                log.debug("Пропуск файла аудиокэша %s: %s", p, exc)
                continue
        if total <= config.AUDIO_DISK_CACHE_MAX_BYTES:
            return
        entries.sort(key=lambda x: x[0])
        target = int(config.AUDIO_DISK_CACHE_MAX_BYTES * 0.8)
        removed = 0
        for _, sz, p in entries:
            if total <= target:
                break
            try:
                os.remove(p)
                mp = p[:-4] + ".meta"
                if os.path.exists(mp):
                    os.remove(mp)
                total -= sz
                removed += 1
            except OSError as exc:
                log.debug("Не удалось удалить старый кэш %s: %s", p, exc)
        if removed:
            log.info("Очистка аудиокэша: удалено %d файлов, осталось %.1f МБ", removed, total / (1024 * 1024))
    except Exception:
        log.exception("Ошибка при очистке дискового аудиокэша")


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
                    _hls_audio_cache[track_id] = (data, ctype, now + config.STREAM_CACHE_TTL)
                    _hls_audio_cache.move_to_end(track_id)
                    while len(_hls_audio_cache) > config.HLS_AUDIO_CACHE_MAX_ITEMS:
                        _hls_audio_cache.popitem(last=False)
                return data, ctype
        except OSError as exc:
            log.warning("Битый кэш трека %s (%s) — удаляю запись", track_id, exc)
            hls_cache_delete(track_id)
    return None


def hls_cache_set(track_id: str, data: bytes, ctype: str) -> None:
    if not data or len(data) > config.HLS_AUDIO_MAX_BYTES:
        return
    with _cache_lock:
        _hls_audio_cache[track_id] = (data, ctype, time.time() + config.STREAM_CACHE_TTL)
        _hls_audio_cache.move_to_end(track_id)
        while len(_hls_audio_cache) > config.HLS_AUDIO_CACHE_MAX_ITEMS:
            _hls_audio_cache.popitem(last=False)

    if len(data) <= config.AUDIO_PREFETCH_MAX_BYTES:
        def _save_disk():
            with _audio_disk_lock:
                try:
                    os.makedirs(config.AUDIO_CACHE_DIR, exist_ok=True)
                    bin_p, meta_p = _disk_cache_paths(track_id)
                    tmp_p = bin_p + ".tmp"
                    with open(tmp_p, "wb") as bf:
                        bf.write(data)
                    os.replace(tmp_p, bin_p)
                    config.atomic_write_text(meta_p, ctype or "audio/mpeg")
                    _prune_disk_audio_cache()
                except Exception as exc:
                    log.warning("Не удалось записать аудиокэш %s на диск: %s", track_id, exc)
        try:
            _prefetch_pool.submit(_save_disk)
        except RuntimeError:
            log.debug("Пул предзагрузки уже остановлен — запись кэша %s пропущена", track_id)


def hls_cache_delete(track_id: str) -> None:
    with _cache_lock:
        _hls_audio_cache.pop(track_id, None)
    bin_p, meta_p = _disk_cache_paths(track_id)
    for p in (bin_p, meta_p):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError as exc:
            log.debug("Не удалось удалить файл кэша %s: %s", p, exc)
