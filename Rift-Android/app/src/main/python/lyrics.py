"""Умный поиск и строгая верификация текстов песен (ЯМ + LRCLIB + YouTube Music).

Решает главные проблемы SoundCloud / YouTube:
1) Парсит встроенный формат «Исполнитель - Название» из заголовка (игнорируя ник перезаливщика).
2) Очищает мусорные теги (slowed, speed up, prod., official video, слив, snippet, lyrics).
3) Строго проверяет совпадение И названия, И исполнителя (с нормализацией ё/е, транслита и leetspeak
   вроде madk1d/madkid, lilcak3/lilcake), никогда не подставляя чужую песню с таким же названием.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from config import HTTP_SESSION
from logger import get_logger
from providers import LRC_LINE_RE, parse_lrc_lines

log = get_logger("lyrics")

_LEET_TRANS = str.maketrans({
    "0": "o",
    "1": "i",
    "3": "e",
    "4": "a",
    "5": "s",
    "7": "t",
    "$": "s",
    "@": "a",
})

_CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

_JUNK_PARENS_RE = re.compile(
    r"[\(\[\{][^)\]\}]*?"
    r"(?:official|lyric|lyrics|audio|video|mv|visualizer|clip|клип|текст|"
    r"prod\.?|beat|бит|slowed|reverb|speed\s*up|sped\s*up|nightcore|bass\s*boost|"
    r"full|полная|snippet|сниппет|leak|слив|unreleased|demo|демо|"
    r"hq|hd|4k|320\s*kbps|explicit|clean|radio\s*edit|version|версия|remix|ремикс|cover|кавер)"
    r"[^)\]\}]*[\)\]\}]",
    re.I,
)

_FEAT_PARENS_RE = re.compile(
    r"[\(\[\{]\s*(?:feat\.?|ft\.?|featuring|при\s+уч\.?)\s+([^)\]\}]*)[\)\]\}]",
    re.I,
)

_FEAT_INLINE_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring|при\s+уч\.?)\s+(.+)$",
    re.I,
)

_SPEED_TAG_RE = re.compile(
    r"\b(?:slowed|reverb|speed\s*up|sped\s*up|nightcore|pitched|remix|ремикс)\b",
    re.I,
)

_TRAILING_JUNK_RE = re.compile(
    r"\s+(?:official\s+(?:music\s+)?video|official\s+audio|lyric\s+video|lyrics|"
    r"slowed\s*\+?\s*reverb|speed\s*up|sped\s*up|слив|сниппет|snippet|full|prod\.?\s*\S+)$",
    re.I,
)

_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:,|&|\+|/|×|\bx\b|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bи\b|\band\b)\s*",
    re.I,
)

_SEP_RE = re.compile(r"\s+(?:-|—|–|\|)\s+")


@dataclass
class ParsedTrackQuery:
    clean_title: str
    primary_artist: str
    artists: list[str]
    uploader_fallback: str
    has_embedded_artist: bool
    is_modified_speed: bool
    raw_title: str
    raw_artist: str


def _norm_text(s: str) -> str:
    s = str(s or "").lower().replace("ё", "е")
    s = re.sub(r"[^a-zа-я0-9\s]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _norm_fuzzy(s: str) -> str:
    """Нормализация с учётом leetspeak (madk1d->madkid, lilcak3->lilcake) и транслита кириллицы."""
    base = _norm_text(s).translate(_LEET_TRANS)
    out = []
    for ch in base:
        out.append(_CYR_TO_LAT.get(ch, ch))
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _split_artists(raw: str) -> list[str]:
    if not raw:
        return []
    parts = [p.strip(" -–—|") for p in _ARTIST_SPLIT_RE.split(raw) if p and p.strip(" -–—|")]
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        k = _norm_text(p)
        if k and k not in seen and k not in ("soundcloud", "youtube", "youtube music", "various artists", "unknown"):
            seen.add(k)
            out.append(p)
    return out


def clean_track_title_for_lrc(title: str) -> str:
    t = str(title or "").strip()
    t = _JUNK_PARENS_RE.sub(" ", t)
    t = _FEAT_PARENS_RE.sub(" ", t)
    t = _TRAILING_JUNK_RE.sub("", t)
    return re.sub(r"\s+", " ", t).strip(" -–—|")


def parse_track_metadata_for_lyrics(title: str, artist: str) -> ParsedTrackQuery:
    """Разбирает грязный заголовок (особенно с SoundCloud/YouTube) на чистые название и список артистов."""
    raw_title = str(title or "").strip()
    raw_artist = str(artist or "").strip()
    is_speed = bool(_SPEED_TAG_RE.search(raw_title))

    # 1. Вытаскиваем фиты из скобок в заголовке до очистки
    extra_artists: list[str] = []
    for m in _FEAT_PARENS_RE.finditer(raw_title):
        extra_artists.extend(_split_artists(m.group(1)))

    # 2. Убираем мусорные скобки и суффиксы
    work_title = _JUNK_PARENS_RE.sub(" ", raw_title)
    work_title = _FEAT_PARENS_RE.sub(" ", work_title)
    work_title = _TRAILING_JUNK_RE.sub("", work_title)
    work_title = re.sub(r"\s+", " ", work_title).strip()

    # 3. Проверяем встроенный формат «Артист - Название» (например: "LILCAK3, madk1d - КАТЮХА")
    embedded_artists: list[str] = []
    has_embedded = False
    sep_match = _SEP_RE.search(work_title)
    if sep_match:
        left = work_title[: sep_match.start()].strip()
        right = work_title[sep_match.end() :].strip()
        if left and right:
            # Убеждаемся, что слева действительно похоже на исполнителя, а справа — на название
            embedded_artists = _split_artists(left)
            if embedded_artists:
                has_embedded = True
                work_title = right

    # 4. Проверяем inline feat. в конце названия ("Катюха feat. madk1d")
    m_in = _FEAT_INLINE_RE.search(work_title)
    if m_in:
        extra_artists.extend(_split_artists(m_in.group(1)))
        work_title = work_title[: m_in.start()].strip()

    clean_title = re.sub(r"\s+", " ", work_title).strip(" -–—|\"'«»") or clean_track_title_for_lrc(raw_title)

    # 5. Собираем итоговый список реальных артистов
    # Если в заголовке был "Artist - Title" (типичный SoundCloud-перезалив вроде uploader="лиза люкова"),
    # приоритет строго у артистов из заголовка, а uploader остаётся только как запасной вариант!
    raw_artist_list = _split_artists(raw_artist)
    artists: list[str] = []
    seen_k: set[str] = set()

    def _add_art(lst: list[str]) -> None:
        for a in lst:
            k = _norm_text(a)
            if k and k not in seen_k:
                seen_k.add(k)
                artists.append(a)

    if has_embedded:
        _add_art(embedded_artists)
        _add_art(extra_artists)
        uploader_fallback = raw_artist_list[0] if raw_artist_list else ""
    else:
        _add_art(raw_artist_list)
        _add_art(extra_artists)
        uploader_fallback = ""

    primary_artist = artists[0] if artists else uploader_fallback
    return ParsedTrackQuery(
        clean_title=clean_title,
        primary_artist=primary_artist,
        artists=artists,
        uploader_fallback=uploader_fallback,
        has_embedded_artist=has_embedded,
        is_modified_speed=is_speed,
        raw_title=raw_title,
        raw_artist=raw_artist,
    )


def _str_similarity(a: str, b: str) -> float:
    na, nb = _norm_text(a), _norm_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    fa, fb = _norm_fuzzy(a), _norm_fuzzy(b)
    if fa and fa == fb:
        return 0.98

    # Токенное пересечение
    ta = set(na.split())
    tb = set(nb.split())
    tfa = set(fa.split())
    tfb = set(fb.split())
    jac_raw = len(ta & tb) / max(1, len(ta | tb))
    jac_fuz = len(tfa & tfb) / max(1, len(tfa | tfb))

    # Проверка полного вхождения только если строка не слишком короткая
    contain = 0.0
    if len(na) >= 3 and len(nb) >= 3:
        if na in nb or nb in na or (fa and fb and (fa in fb or fb in fa)):
            shorter = min(len(na), len(nb))
            longer = max(len(na), len(nb))
            contain = 0.65 + 0.30 * (shorter / longer)

    seq_raw = difflib.SequenceMatcher(None, na, nb).ratio()
    seq_fuz = difflib.SequenceMatcher(None, fa, fb).ratio() if (fa and fb) else 0.0
    return max(jac_raw, jac_fuz, contain, seq_raw, seq_fuz)


def compute_artist_similarity(query_artists: list[str], cand_artist: str, uploader_fallback: str = "") -> float:
    """Сравнивает список артистов трека со строкой исполнителей кандидата (учитывая фиты и leetspeak)."""
    cand_parts = _split_artists(cand_artist) or ([cand_artist] if cand_artist else [])
    if not cand_parts:
        return 0.0

    best = 0.0
    for qa in query_artists:
        # Сравнение со всей строкой артиста и с каждым соавтором отдельно
        best = max(best, _str_similarity(qa, cand_artist))
        for ca in cand_parts:
            best = max(best, _str_similarity(qa, ca))

    # Если основных артистов нет — пробуем uploader_fallback с небольшим понижением веса
    if best < 0.55 and uploader_fallback:
        fb_best = _str_similarity(uploader_fallback, cand_artist)
        for ca in cand_parts:
            fb_best = max(fb_best, _str_similarity(uploader_fallback, ca))
        best = max(best, fb_best * 0.92)

    return best


def score_lyrics_candidate(
    parsed: ParsedTrackQuery,
    cand_title: str,
    cand_artist: str,
    cand_duration: int = 0,
    target_duration: int = 0,
    has_synced: bool = False,
    allow_title_only: bool = False,
) -> tuple[bool, float]:
    """Строго оценивает кандидата на текст песни.

    Возвращает (is_valid_match, score).
    Отбрасывает чужие песни с таким же названием, если артист не совпадает!
    """
    c_title_clean = clean_track_title_for_lrc(cand_title) or cand_title
    title_sim = max(
        _str_similarity(parsed.clean_title, c_title_clean),
        _str_similarity(parsed.clean_title, cand_title),
    )
    if title_sim < 0.58:
        return False, 0.0

    has_expected_artist = bool(parsed.artists or parsed.uploader_fallback)
    artist_sim = compute_artist_similarity(
        parsed.artists, cand_artist, parsed.uploader_fallback
    )

    if has_expected_artist and not allow_title_only:
        # Строгий порог по артисту: отсекаем чужих артистов с таким же названием песни!
        if artist_sim < 0.55:
            return False, 0.0

    score = title_sim * 60.0 + artist_sim * 55.0

    # Проверка длительности (смягчается для slowed/speed up ремиксов)
    if target_duration and cand_duration and target_duration >= 20 and cand_duration >= 20:
        diff = abs(int(cand_duration) - int(target_duration))
        if not parsed.is_modified_speed:
            if diff <= 4:
                score += 18.0
            elif diff <= 12:
                score += 9.0
            elif diff > 45:
                # Сильное расхождение длительности — вероятнее всего другой трек/версия
                if title_sim < 0.92 or artist_sim < 0.85:
                    return False, 0.0
                score -= 22.0
            elif diff > 25:
                score -= 10.0
        else:
            # Для slowed/sped-up разница 15-40% нормальна
            if diff <= 45:
                score += 5.0

    # Приоритет синхронизированному LRC даём ТОЛЬКО среди прошедших проверку кандидатов!
    if has_synced:
        score += 14.0

    return True, round(score, 2)


def build_estimated_sync_lines(plain_text: str, duration: int) -> list[dict]:
    """Авто-такт для обычного текста: учитывает вступление (11–22с) и паузы между куплетами."""
    if not plain_text or not plain_text.strip():
        return []
    raw_lines = [ln.strip() for ln in plain_text.splitlines()]
    entries: list[tuple[str, float]] = []
    prev_blank = False
    for ln in raw_lines:
        if not ln:
            if entries and not prev_blank:
                entries[-1] = (entries[-1][0], entries[-1][1] + 28.0)
            prev_blank = True
            continue
        prev_blank = False
        weight = 16.0 + float(len(ln)) * 0.85
        entries.append((ln, weight))

    if not entries:
        return []

    dur = float(duration if duration and duration >= 25 else max(110, len(entries) * 4.2))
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


def fetch_lrclib_lyrics(
    title: str,
    artist: str,
    album: str = "",
    duration: int = 0,
    parsed: ParsedTrackQuery | None = None,
    allow_title_only: bool = False,
) -> dict | None:
    """Ищет текст в LRCLIB с парсингом «Артист - Название» и строгой проверкой релевантности."""
    pq = parsed or parse_track_metadata_for_lyrics(title, artist)
    if not pq.clean_title:
        return None

    headers = {"User-Agent": "RiftMusicPlayer/8.0 (https://github.com/t54654632-creator/Rift)"}
    seen_ids: set[int] = set()
    candidates: list[dict] = []

    def _collect(items) -> None:
        if isinstance(items, dict):
            items = [items]
        for rec in items or []:
            if not isinstance(rec, dict):
                continue
            rid = rec.get("id")
            if rid is not None:
                if rid in seen_ids:
                    continue
                seen_ids.add(rid)
            if rec.get("syncedLyrics") or rec.get("plainLyrics") or rec.get("instrumental"):
                candidates.append(rec)

    # 1. Точный запрос /api/get по каждому реальному артисту (не по перезаливщику!)
    artists_to_try = list(pq.artists[:2])
    if len(pq.artists) >= 2:
        artists_to_try.insert(0, ", ".join(pq.artists[:2]))
    if not artists_to_try and pq.uploader_fallback:
        artists_to_try.append(pq.uploader_fallback)

    clean_album = album if album not in ("SoundCloud", "YouTube Music", "Bilibili", "Radio Browser") else ""
    for art_try in artists_to_try[:2]:
        try:
            params: dict[str, object] = {
                "track_name": pq.clean_title,
                "artist_name": art_try,
            }
            if clean_album:
                params["album_name"] = clean_album
            if duration and 1 <= duration <= 3600 and not pq.is_modified_speed:
                params["duration"] = int(duration)
            r = HTTP_SESSION.get("https://lrclib.net/api/get", params=params, headers=headers, timeout=6)
            if r.status_code == 200:
                _collect(r.json())
        except Exception as exc:
            log.debug("LRCLIB /api/get (%s - %s): %s", art_try, pq.clean_title, exc)

    # 2. Структурированный поиск /api/search?track_name=...&artist_name=...
    for art_try in artists_to_try[:2]:
        try:
            r = HTTP_SESSION.get(
                "https://lrclib.net/api/search",
                params={"track_name": pq.clean_title, "artist_name": art_try},
                headers=headers,
                timeout=6,
            )
            if r.status_code == 200:
                _collect(r.json())
        except Exception as exc:
            log.debug("LRCLIB structured search: %s", exc)

    # 3. Общий поиск /api/search?q=... (сначала с основным артистом, потом по чистому названию)
    search_queries: list[str] = []
    if pq.primary_artist:
        search_queries.append(f"{pq.primary_artist} {pq.clean_title}")
    if len(pq.artists) >= 2:
        search_queries.append(f"{pq.artists[1]} {pq.clean_title}")
    if not candidates:
        search_queries.append(pq.clean_title)

    for q in dict.fromkeys(search_queries):
        try:
            r = HTTP_SESSION.get("https://lrclib.net/api/search", params={"q": q}, headers=headers, timeout=6)
            if r.status_code == 200:
                _collect(r.json())
        except Exception as exc:
            log.debug("LRCLIB q=%s: %s", q, exc)

    if not candidates:
        return None

    # 4. Строгий отбор и ранжирование всех кандидатов
    scored: list[tuple[float, dict]] = []
    for cand in candidates:
        synced = cand.get("syncedLyrics") or ""
        ok, sc = score_lyrics_candidate(
            pq,
            cand_title=str(cand.get("trackName") or ""),
            cand_artist=str(cand.get("artistName") or ""),
            cand_duration=int(cand.get("duration") or 0),
            target_duration=duration,
            has_synced=bool(synced),
            allow_title_only=allow_title_only,
        )
        if ok:
            scored.append((sc, cand))

    if not scored:
        log.info(
            "LRCLIB: отклонены все %d кандидатов для «%s — %s» (не совпали название/исполнитель)",
            len(candidates),
            pq.primary_artist,
            pq.clean_title,
        )
        return None

    scored.sort(key=lambda pair: pair[0], reverse=True)
    best_score, best = scored[0]
    synced = best.get("syncedLyrics") or ""
    plain = best.get("plainLyrics") or ""
    lines = parse_lrc_lines(synced)
    log.debug(
        "LRCLIB выбран: «%s — %s» (score=%.1f, synced=%s)",
        best.get("artistName"),
        best.get("trackName"),
        best_score,
        bool(lines),
    )
    return {
        "found": True,
        "synced": bool(lines),
        "estimated": False,
        "lines": lines,
        "lyrics": plain or re.sub(LRC_LINE_RE, "", synced).strip(),
        "instrumental": bool(best.get("instrumental")),
        "source": "LRCLIB · Sync" if lines else "LRCLIB",
        "matched_title": str(best.get("trackName") or ""),
        "matched_artist": str(best.get("artistName") or ""),
    }
