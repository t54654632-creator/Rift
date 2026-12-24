use super::*;
use crate::online::{search_yt, ym, ym_tracks};
use std::collections::HashSet;
type Keys = HashSet<String>;

fn artist(t: &V) -> String {
    s(t, "artist")
        .to_lowercase()
        .split([',', '&', '×'])
        .next()
        .unwrap_or("")
        .trim()
        .to_owned()
}
fn norm(text: &str) -> String {
    text.to_lowercase()
        .replace('ё', "е")
        .chars()
        .filter(|x| x.is_alphanumeric())
        .collect()
}
fn song(t: &V) -> String {
    let title = s(t, "title").to_lowercase();
    let cut = [
        " (feat.",
        " feat.",
        " (ft.",
        " [feat.",
        " (prod.",
        " (official",
        " (remaster",
    ]
    .into_iter()
    .filter_map(|x| title.find(x))
    .min()
    .unwrap_or(title.len());
    let bare = &title[..cut];
    format!("{}|{}", norm(&artist(t)), norm(bare))
}
fn key(id: &str) -> &str {
    if id.starts_with("ym_") {
        id.split(':').next().unwrap_or(id)
    } else {
        id
    }
}
fn matches_lang(t: &V, lang: &str) -> bool {
    let cyr = |x: &str| x.chars().any(|c| matches!(c, 'А'..='я' | 'ё' | 'Ё'));
    let russian = cyr(s(t, "title")) || cyr(s(t, "artist"));
    match lang {
        "russian" => russian,
        "not-russian" => !russian,
        _ => true,
    }
}
#[derive(Default)]
struct Profile {
    blocked: Keys,
    known: Keys,
    recent: Keys,
    liked: Keys,
    affinity: HashMap<String, i64>,
    library: Vec<V>,
    seeds: Vec<String>,
}
impl Profile {
    fn read(a: &App, q: &V) -> Result<Self> {
        let db = a.db.lock().unwrap();
        let mut p = Self::default();
        let excluded =
            s(q, "exclude")
                .split(',')
                .chain([s(q, "seed"), s(q, "track_id"), s(q, "queue")]);
        p.blocked.extend(excluded.map(|x| key(x).to_string()));
        let items=library::rows(&db,"WITH hist AS (SELECT track_id,COUNT(*) plays, MAX(played_at) last FROM history GROUP BY track_id),
 sig AS (SELECT track_id, SUM(CASE WHEN event_type IN ('complete','engaged','skip') THEN score ELSE 0 END) score,
 SUM(CASE WHEN event_type='skip' THEN 1 ELSE 0 END) skips FROM taste_signals WHERE created_at > ? GROUP BY track_id)
 SELECT t.*,l.track_id IS NOT NULL liked,d.track_id IS NOT NULL disliked,coalesce(h.plays,0) plays,coalesce(sig.score,0) score,coalesce(sig.skips,0) skips
 FROM tracks t LEFT JOIN likes l ON t.id=l.track_id LEFT JOIN dislikes d ON t.id=d.track_id LEFT JOIN hist h ON t.id=h.track_id LEFT JOIN sig ON t.id=sig.track_id
 WHERE l.track_id IS NOT NULL OR d.track_id IS NOT NULL OR h.track_id IS NOT NULL OR sig.track_id IS NOT NULL ORDER BY h.last DESC,l.added_at DESC",[now()-60.*86400.])?;
        let mut recent = 0;
        for mut t in items {
            let name = artist(&t);
            let id = key(s(&t, "id")).to_string();
            let fp = song(&t);
            let liked = num(&t, "liked") == 1;
            let plays = num(&t, "plays");
            let skip = num(&t, "skips") >= 2 && num(&t, "score") < 0 && !liked;
            let bad = num(&t, "disliked") == 1 || skip;
            if bad || p.blocked.contains(&id) {
                p.blocked.extend([fp.clone(), id.clone()]);
            }
            if liked {
                p.liked.insert(fp.clone());
            }
            if plays > 0 || liked {
                p.known.extend([fp.clone(), id.clone()]);
            }
            if plays > 0 && recent < 24 {
                recent += 1;
                p.recent.insert(fp.clone());
            }
            let score = if bad {
                -6
            } else {
                num(&t, "score").clamp(-8, 10) + plays.min(4) + if liked { 12 } else { 0 }
            };
            if !name.is_empty() {
                *p.affinity.entry(name).or_default() += score
            }
            if !bad && (liked || plays > 0 || score > 0) {
                t["preference"] = json!(score);
                p.library.push(t);
            }
        }
        let mut names = p
            .affinity
            .iter()
            .filter(|(_, n)| **n > 0)
            .collect::<Vec<_>>();
        names.sort_by(|(x, n), (y, m)| m.cmp(n).then_with(|| x.cmp(y)));
        p.seeds = names.iter().take(8).map(|(x, _)| (*x).clone()).collect();
        Ok(p)
    }
    fn select(
        &self,
        mut candidates: Vec<V>,
        q: &V,
        limit: usize,
        prev: &HashMap<String, i64>,
        prefer_ym: bool,
        station: bool,
    ) -> Vec<V> {
        let mode = s(q, "diversity");
        let lang = s(q, "language");
        let mut ranked = Vec::new();
        for (i, t) in candidates.drain(..).enumerate() {
            let id = key(s(&t, "id"));
            let fp = song(&t);
            let who = artist(&t);
            let liked = self.liked.contains(&fp);
            let known = self.known.contains(&fp) || self.known.contains(id);
            if id.is_empty()
                || s(&t, "title").is_empty()
                || self.blocked.contains(id)
                || self.blocked.contains(&fp)
                || (mode == "discover" && known)
                || (!station && mode == "favorite" && !liked)
                || !matches_lang(&t, lang)
            {
                continue;
            }
            let affinity = self.affinity.get(&who).copied().unwrap_or(0).clamp(-8, 15);
            let mut score = affinity + num(&t, "preference").clamp(-10, 14);
            if liked {
                score += if mode == "favorite" { 60 } else { 5 }
            }
            if station && !known {
                score += 25
            }
            if prefer_ym && s(&t, "source") == "ym" {
                score += 100
            }
            if self.recent.contains(&fp) {
                score -= 45
            }
            score -= prev.get(&fp).copied().unwrap_or_default();
            ranked.push((score, i, who, fp, t));
        }
        ranked.sort_by(|x, y| y.0.cmp(&x.0).then_with(|| x.1.cmp(&y.1)));
        let mut seen = Keys::new();
        let mut ids = Keys::new();
        let mut used = HashMap::<String, usize>::new();
        let mut round = Vec::new();
        for (score, i, who, fp, t) in ranked {
            if !ids.insert(key(s(&t, "id")).to_string()) || !seen.insert(fp) {
                continue;
            }
            let n = used.entry(who).or_default();
            // Prefer a new artist, then allow one more song. Already displayed titles go last.
            if *n < 2 {
                round.push((score < -500, *n, -score, i, t));
                *n += 1;
            }
        }
        round.sort_by_key(|x| (x.0, x.1, x.2, x.3));
        round.into_iter().take(limit).map(|x| x.4).collect()
    }
}
fn station_name(q: &V) -> String {
    for (field, kind) in [("track_id", "track"), ("artist_id", "artist")] {
        if let Some(id) = s(q, field)
            .strip_prefix("ym_")
            .and_then(|id| id.split(':').next())
            && !id.is_empty()
            && id.bytes().all(|c| c.is_ascii_digit())
        {
            return format!("{kind}:{id}");
        }
    }
    let st = s(q, "station");
    if st.contains(':')
        && st.len() < 100
        && st
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b":_-".contains(&c))
    {
        st.to_string()
    } else {
        "user:onyourwave".into()
    }
}
fn rotor(a: &App, q: &V, limit: usize) -> Result<Vec<V>> {
    let station = station_name(q);
    if q["apply"] == "1" {
        let settings = json!({"type":"rotor","moodEnergy":s(q,"mood_energy"),"language":s(q,"language"),"diversity":s(q,"diversity")});
        // A station may allow listening but reject changes to its settings.
        let _ = a
            .client
            .post(format!(
                "https://api.music.yandex.net/rotor/station/{station}/settings3"
            ))
            .header("Authorization", format!("OAuth {}", a.token()))
            .json(&settings)
            .send();
    }
    let mut queue = s(q, "queue").strip_prefix("ym_").unwrap_or("").to_string();
    let mut tracks = vec![];
    for _ in 0..3 {
        let mut params = vec![("settings2", "true")];
        if !queue.is_empty() {
            params.push(("queue", queue.as_str()))
        }
        let v = match ym(a, &format!("rotor/station/{station}/tracks"), &params) {
            Ok(v) => v,
            Err(_) if !tracks.is_empty() => break,
            Err(e) => return Err(e),
        };
        let batch = ym_tracks(&v["sequence"]);
        let Some(last) = batch.last() else { break };
        let next = s(last, "id").trim_start_matches("ym_").to_owned();
        tracks.extend(batch);
        if queue == next || tracks.len() >= limit * 2 {
            break;
        }
        queue = next;
    }
    Ok(tracks)
}
fn suggestions(a: &App, q: &V, profile: &Profile) -> Vec<V> {
    let mut queries = vec![];
    if let Some(seed) = [s(q, "artist"), s(q, "q"), s(q, "title")]
        .into_iter()
        .find(|x| !x.is_empty())
    {
        queries.push(seed.to_string())
    }
    for artist in &profile.seeds {
        if queries.len() >= 3 {
            break;
        }
        if !queries.contains(artist) {
            queries.push(artist.clone())
        }
    }
    let mood = match s(q, "mood_energy") {
        "calm" => "chill",
        "sad" => "sad",
        "active" => "energetic",
        "fun" => "dance",
        _ => "",
    };
    if queries.is_empty() || q["diversity"] == "popular" {
        queries = vec![if q["language"] == "russian" {
            "русские хиты".into()
        } else {
            "top global hits".into()
        }]
    }
    thread::scope(|scope| {
        let workers: Vec<_> = queries
            .into_iter()
            .map(|seed| {
                scope.spawn(move || search_yt(a, format!("{seed} {mood}").trim(), "tracks"))
            })
            .collect();
        workers
            .into_iter()
            .filter_map(|j| j.join().ok()?.ok())
            .flat_map(|mut v| v["tracks"].take().as_array().cloned().unwrap_or_default())
            .collect()
    })
}
pub fn feed(a: &App, q: &V, home: bool) -> Result<V> {
    let limit = s(q, "limit")
        .parse::<usize>()
        .unwrap_or(if home { 12 } else { 24 })
        .clamp(1, 60);
    let mut profile = Profile::read(a, q)?;
    let connected = !a.token().is_empty();
    let favorites = home && q["diversity"] == "favorite";
    let refresh = home && q["refresh"] == "1";
    let mut prev = HashMap::new();
    if refresh {
        for (index, page) in a.last_feed.lock().unwrap().iter().enumerate() {
            for song in page {
                prev.insert(song.clone(), 1000 * (index as i64 + 1));
            }
        }
    }
    let mut reason = "По вашим лайкам и истории";
    let mut pool = vec![];
    let mut station = false;
    if favorites {
        reason = "Из любимых треков Rift";
    } else if connected {
        match rotor(a, q, limit) {
            Ok(items) if !items.is_empty() => {
                pool = items;
                reason = "По вашей волне Яндекс Музыки";
                station = true
            }
            _ => reason = "Волна Яндекса недоступна · подборка из медиатеки",
        }
    } else if !home || !profile.seeds.is_empty() || q["diversity"] == "popular" {
        pool = suggestions(a, q, &profile);
        station = true;
    }
    if !station || home && q["diversity"] != "popular" && q["diversity"] != "discover" {
        pool.extend(
            std::mem::take(&mut profile.library)
                .into_iter()
                .filter(|x| {
                    !connected
                        || x["source"] != "ytm"
                        || favorites
                        || profile.liked.contains(&song(x))
                }),
        );
    }
    let tracks = profile.select(pool, q, limit, &prev, connected || favorites, station);
    if home && !tracks.is_empty() {
        let mut history = a.last_feed.lock().unwrap();
        if !refresh {
            history.clear();
        }
        history.push_back(tracks.iter().map(song).collect());
        if history.len() > 4 {
            history.pop_front();
        }
    }
    let source = tracks
        .first()
        .map(|x| s(x, "source"))
        .unwrap_or(if connected { "ym" } else { "ytm" });
    let error = if tracks.is_empty() {
        "Нет подходящих треков. Измените язык или настройку волны."
    } else {
        ""
    };
    Ok(json!({"tracks":tracks,"reason":reason,"source":source,"error":error}))
}
