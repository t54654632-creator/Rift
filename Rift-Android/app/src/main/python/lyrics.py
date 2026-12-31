"""Умный поиск и строгая верификация текстов песен (ЯМ + LRCLIB + YouTube Music).

Решает главные проблемы SoundCloud / YouTube:
1) Парсит встроенный формат «Исполнитель - Название» из заголовка (игнорируя ник перезаливщика).
2) Очищает мусорные теги (slowed, speed up, prod., official video, слив, snippet, lyrics).
3) Строго проверяет совпадение И названия, И исполнителя (с нормализацией ё/е, транслита и leetspeak
   вроде madk1d/madkid, lilcak3/lilcake), никогда не подставляя чужую песню с таким же названием.
"""

from __future__ import annotations

import difflib
import unicodedata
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
    s = unicodedata.normalize("NFKC", str(s or "")).casefold().replace("ё", "е")
    s = re.sub(r"[\W_]+", " ", s)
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
    raw_artist = re.sub(r"\s*[-–—]\s*(?:topic|тема)\s*$","",str(artist or "").strip(),flags=re.I)
    raw_title = unicodedata.normalize("NFKC", raw_title).replace("\u200b", "")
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
    work_title = re.sub(r"\s*[-—–|]\s*(?:official(?: music)? video|official audio|sped up|speed up|slowed|nightcore|remaster(?:ed)?|lyrics|текст песни|премьера|полная версия)\b.*$", "", work_title, flags=re.I)
    sep_match = _SEP_RE.search(work_title)
    if sep_match:
        left = work_title[: sep_match.start()].strip()
        right = work_title[sep_match.end() :].strip()
        if left and right:
            # Убеждаемся, что слева действительно похоже на исполнителя, а справа — на название
            if raw_artist and _norm_text(right)==_norm_text(raw_artist):
                left, right = right, left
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


_LRC_HEADERS = {"User-Agent": "Rift/8.2.27 (https://github.com/t54654632-creator/Rift)"}


def lrclib_options(title, artist, duration=0, album="", parsed=None, manual=False):
    """Return selectable versions. Never auto-pick a title-only fuzzy hit."""
    pq = parsed or parse_track_metadata_for_lyrics(title, artist)
    title = title.strip() if manual else pq.clean_title
    artist = artist.strip() if manual else pq.primary_artist
    if not title:
        return []
    searches = []
    if artist and album and duration and not manual and not pq.is_modified_speed:
        searches.append(("get", dict(track_name=title, artist_name=artist, album_name=album, duration=duration)))
    if artist:
        searches.append(("search", dict(track_name=title, artist_name=artist)))
    searches.append(("search", {"q": (artist+" "+title).strip()}))
    if artist:
        searches.append(("search", dict(track_name=title)))
    out, seen = [], set()
    for path, params in searches:
        try:
            resp = HTTP_SESSION.get("https://lrclib.net/api/"+path, params=params,
                                    headers=_LRC_HEADERS, timeout=(2, 3))
            if resp.status_code == 429:
                break
            if resp.status_code != 200:
                continue
            result = resp.json()
        except Exception as exc:
            log.debug("LRCLIB: %s", type(exc).__name__)
            continue
        for row in (result if isinstance(result, list) else [result])[:40]:
            if not isinstance(row, dict):
                continue
            name = str(row.get("trackName") or row.get("name") or "").strip()
            who = str(row.get("artistName") or "").strip()
            plain = str(row.get("plainLyrics") or "").strip()
            synced = str(row.get("syncedLyrics") or "").strip()
            try:
                sec = round(float(row.get("duration") or 0))
            except (TypeError, ValueError, OverflowError):
                continue
            key = row.get("id") or (name, who, sec, bool(synced))
            if not name or key in seen or not (plain or synced or row.get("instrumental")):
                continue
            seen.add(key)
            lines = parse_lrc_lines(synced)
            ok, score = score_lyrics_candidate(pq, name, who, sec, duration,
                has_synced=bool(lines), allow_title_only=manual and not artist)
            if not manual and not ok:
                continue
            if manual and not ok and artist and not compute_artist_similarity([artist], who) >= .5:
                continue
            if not lines and not plain and not row.get("instrumental"):
                continue
            out.append((score, dict(found=True, synced=bool(lines), lines=lines,
                lyrics=plain or "\n".join(x["text"] for x in lines),
                instrumental=bool(row.get("instrumental")), estimated=False,
                source="LRCLIB · Sync" if lines else "LRCLIB",
                matched_title=name, matched_artist=who, matched_duration=sec,
                matched_album=str(row.get("albumName") or ""))))
        if manual and out or any(v["synced"] and sc>=115 for sc,v in out):
            break
    out.sort(key=lambda pair: pair[0], reverse=True)
    return [v for _, v in out[:12]]


def fetch_lrclib_lyrics(title, artist, album="", duration=0, parsed=None, allow_title_only=False):
    hits = lrclib_options(title, artist, duration, album, parsed)
    return hits[0] if hits else None
