"""Общие утилиты для музыкальных провайдеров Rift (Яндекс Музыка, SoundCloud, YouTube Music)."""

from __future__ import annotations

import re

LRC_LINE_RE = re.compile(r"\[(\d{1,2}):([0-5]\d)(?:[.:,](\d{1,3}))?\]")


def normalize_artist_key(artist: str) -> str:
    primary = re.split(
        r",|&|feat\.|ft\.|×| x |\|", str(artist or ""), maxsplit=1, flags=re.I
    )[0]
    cleaned = re.sub(r"[^a-zа-яё0-9\s]+", "", primary.lower()).strip()
    return cleaned[:64]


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


def enforce_artist_variety(
    tracks: list[dict], max_per_artist: int = 2, limit: int = 12
) -> list[dict]:
    """Гарантирует разнообразие: не больше max_per_artist треков одного исполнителя в выдаче."""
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


def parse_lrc_lines(synced_text: str) -> list[dict]:
    if not synced_text:
        return []
    parsed = []
    offset = re.search(r"\[offset:\s*([+-]?\d{1,8})\s*\]", synced_text, re.I)
    advance = int(offset.group(1))/1000 if offset else 0
    for raw_line in synced_text.splitlines():
        matches = list(LRC_LINE_RE.finditer(raw_line))
        if not matches:
            continue
        lyric_part = LRC_LINE_RE.sub("", raw_line).strip()
        lyric_part = re.sub(r"<\d{1,3}:[0-5]\d[.:,]\d{1,3}>", "", lyric_part).strip()
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac = m.group(3) or "0"
            ms = int(frac.ljust(3, "0")[:3])
            t_sec = round(max(0, mins * 60 + secs + ms / 1000.0 - advance), 3)
            parsed.append({"time": t_sec, "text": lyric_part or "♪"})
    parsed.sort(key=lambda x: x["time"])
    return parsed
