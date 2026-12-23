use super::*;
use regex::Regex;
fn unique(v: &mut Vec<V>) {
    let mut ids = std::collections::HashSet::new();
    v.retain(|t| !s(t, "id").is_empty() && ids.insert(s(t, "id").to_owned()));
}
fn dur(st: &str) -> i64 {
    if !st.contains(':') {
        return 0;
    }
    st.split(':')
        .try_fold(0i64, |acc, n| {
            acc.checked_mul(60)?.checked_add(n.parse().ok()?)
        })
        .unwrap_or_default()
}
fn walk<'a>(v: &'a V, key: &str, out: &mut Vec<&'a V>) {
    if let Some(obj) = v.as_object() {
        for (k, o) in obj {
            if k == key {
                out.push(o)
            } else {
                walk(o, key, out)
            }
        }
    } else {
        for item in arr(v) {
            walk(item, key, out)
        }
    }
}
fn find<'a>(v: &'a V, key: &str) -> &'a V {
    let mut out = vec![];
    walk(v, key, &mut out);
    out.first().copied().unwrap_or(&V::Null)
}
fn text(v: &V) -> &str {
    s(&v["runs"][0], "text")
}
fn thumb(v: &V) -> String {
    s(
        find(v, "thumbnails")
            .as_array()
            .and_then(|v| v.last())
            .unwrap_or(&V::Null),
        "url",
    )
    .into()
}
fn yt_list(v: &V) -> V {
    let mut tracks = vec![];
    let mut artists = vec![];
    let mut albums = vec![];
    let mut items = vec![];
    walk(v, "musicResponsiveListItemRenderer", &mut items);
    walk(v, "musicTwoRowItemRenderer", &mut items);
    for x in items {
        let mut runs = vec![];
        walk(&x["flexColumns"], "runs", &mut runs);
        walk(&x["fixedColumns"], "runs", &mut runs);
        if runs.is_empty() {
            walk(&x["title"], "runs", &mut runs);
            walk(&x["subtitle"], "runs", &mut runs)
        }
        let Some(first) = runs.first() else { continue };
        let name = s(&first[0], "text");
        let vid = x["playlistItemData"]["videoId"]
            .as_str()
            .or_else(|| x["navigationEndpoint"]["watchEndpoint"]["videoId"].as_str())
            .or_else(|| first[0]["navigationEndpoint"]["watchEndpoint"]["videoId"].as_str())
            .unwrap_or("");
        let mut artist = "";
        let mut aid = "";
        let mut album = "";
        let mut alid = "";
        let mut duration = 0;
        let mut cover = thumb(&x["thumbnail"]);
        if cover.is_empty() {
            cover = thumb(&x["thumbnailRenderer"])
        }
        for part in runs.iter().skip(1).flat_map(|x| arr(x)) {
            let label = s(part, "text");
            let bid = s(&part["navigationEndpoint"]["browseEndpoint"], "browseId");
            if bid.starts_with("UC") && aid.is_empty() {
                aid = bid;
                artist = label;
            }
            if bid.starts_with("MPRE") {
                album = label;
                alid = bid;
            }
            duration = duration.max(dur(label));
        }
        if artist.is_empty() {
            artist = runs.get(1).map(|p| s(&p[0], "text")).unwrap_or("")
        }
        let browse = s(&x["navigationEndpoint"]["browseEndpoint"], "browseId");
        if browse.starts_with("UC") {
            artists.push(json!({"id":browse,"source":"ytm","name":name,"cover":cover}));
        }
        if browse.starts_with("MPRE") {
            albums.push(
                json!({"id":browse,"source":"ytm","title":name,"artist":artist,"cover":cover}),
            );
        }
        if vid.len() != 11 {
            continue;
        }
        if cover.is_empty() {
            cover = format!("https://i.ytimg.com/vi/{vid}/hqdefault.jpg")
        }
        tracks.push(json!({"source":"ytm","id":vid,"title":name,"artist":artist,"album":album,"artist_id":aid,"album_id":alid,"cover":cover,"duration":duration,"webpage_url":format!("https://music.youtube.com/watch?v={vid}")}));
        if !aid.is_empty() {
            artists.push(json!({"id":aid,"source":"ytm","name":artist,"cover":cover}))
        }
        if !alid.is_empty() {
            albums
                .push(json!({"id":alid,"source":"ytm","title":album,"artist":artist,"cover":cover}))
        }
    }
    unique(&mut tracks);
    unique(&mut artists);
    unique(&mut albums);
    let head = find(v, "musicResponsiveHeaderRenderer");
    let mut title = text(&head["title"]);
    if title.is_empty() {
        title = text(&find(v, "musicImmersiveHeaderRenderer")["title"])
    }
    let cover = thumb(&head["thumbnail"]);
    for t in &mut tracks {
        if s(t, "artist").is_empty() {
            t["artist"] = json!(text(&head["straplineTextOne"]))
        }
        if !cover.is_empty() {
            t["cover"] = json!(cover)
        }
    }
    json!({"tracks":tracks,"artists":artists,"albums":albums,"title":title,"name":title,"artist":text(&head["straplineTextOne"]),"cover":cover,"source":"ytm"})
}
fn yt(a: &App, op: &str, mut body: V) -> Result<V> {
    let date: String =
        a.db.lock()
            .unwrap()
            .query_row("SELECT strftime('%Y%m%d','now')", [], |r| r.get(0))?;
    body["context"] = json!({"client":{"clientName":"WEB_REMIX","clientVersion":format!("1.{date}.01.00"),"hl":"ru","gl":"US"}});
    let request = || {
        a.client
            .post(format!(
                "https://music.youtube.com/youtubei/v1/{op}?prettyPrint=false"
            ))
            .header("Origin", "https://music.youtube.com")
            .json(&body)
    };
    let response = match request().send() {
        Err(err) if err.is_connect() || err.is_timeout() => request().send()?,
        result => result?,
    };
    let r: V = response.error_for_status()?.json()?;
    Ok(yt_list(&r))
}
fn search_yt(a: &App, query: &str, tab: &str) -> Result<V> {
    let params = match tab {
        "artists" => "EgWKAQIgAWoKEAkQBRAKEAMQBA%3D%3D",
        "albums" => "EgWKAQIYAWoKEAkQBRAKEAMQBA%3D%3D",
        _ => "EgWKAQIIAWoKEAkQBRAKEAMQBA%3D%3D",
    };
    yt(a, "search", json!({"query":query,"params":params}))
}
fn extract(target: &str, limit: usize, sc: bool) -> Result<V> {
    let out = media::ytdlp()?
        .args([
            "--flat-playlist",
            "--playlist-end",
            &limit.to_string(),
            "-J",
            "--",
            target,
        ])
        .output()?;
    ensure!(out.status.success(), "Нет ответа от музыкального сервиса");
    let v: V = serde_json::from_slice(&out.stdout)?;
    let mut tracks = vec![];
    for item in v["entries"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_else(|| std::slice::from_ref(&v))
    {
        let id = val(&item["id"]);
        if id.is_empty() {
            continue;
        }
        let mut url = s(item, "webpage_url");
        if url.is_empty() {
            url = s(item, "url")
        }
        let mut artist = s(item, "uploader");
        if artist.is_empty() {
            artist = s(item, "channel")
        }
        let mut cover = thumb(item);
        if cover.is_empty() {
            cover = s(item, "thumbnail").into()
        }
        let mut name = s(item, "title");
        if name.is_empty() {
            name = url.split('/').next_back().unwrap_or("")
        }
        tracks.push(json!({"source":if sc{"sc"}else{"ytm"},"id":if sc{format!("sc_{id}")}else{id},"artist":artist,"title":name,"webpage_url":url,"cover":cover,"duration":num(item,"duration"),"plays":num(item,"view_count"),"likes":num(item,"like_count"),"artist_id":item["channel_id"]}));
    }
    Ok(
        json!({"tracks":tracks,"name":s(&v,"title"),"title":s(&v,"title"),"plays":v["view_count"],"likes":v["like_count"],"bitrate":v["abr"]}),
    )
}
fn sc(a: &App, query: &str) -> Result<V> {
    if media::allowed(query, &["soundcloud.com"]) {
        return extract(query, 32, true);
    }
    let encoded: String = url::form_urlencoded::byte_serialize(query.as_bytes()).collect();
    if let Ok(page) = a
        .client
        .get(format!("https://soundcloud.com/search/sounds?q={encoded}"))
        .timeout(Duration::from_secs(5))
        .send()
        .and_then(|x| x.text())
        && let Some(suffix) = page.split("window.__sc_hydration = ").nth(1)
        && let Ok(v) = serde_json::Deserializer::from_str(suffix)
            .into_iter::<V>()
            .next()
            .unwrap_or(Ok(V::Null))
    {
        let mut items = vec![];
        walk(&v, "collection", &mut items);
        let mut tracks = vec![];
        let mut artists = vec![];
        for item in items
            .iter()
            .flat_map(|o| arr(o))
            .filter(|x| x["kind"] == "track")
        {
            let user = &item["user"];
            let id = format!("sc_{}", val(&item["id"]));
            let aid = format!("sc_{}", val(&user["id"]));
            let image = s(item, "artwork_url").replace("-large.", "-t500x500.");
            tracks.push(json!({"id":id,"artist_id":aid,"artist":user["username"],"source":"sc","title":item["title"],"duration":num(item,"duration")/1000,"cover":image,"webpage_url":item["permalink_url"],"plays":item["playback_count"],"likes":item["likes_count"]}));
            artists.push(
                json!({"id":aid,"source":"sc","name":user["username"],"cover":user["avatar_url"]}),
            );
        }
        if !tracks.is_empty() {
            unique(&mut artists);
            return Ok(json!({"tracks":tracks,"artists":artists}));
        }
    }
    extract(&format!("scsearch15:{query}"), 15, true)
}
fn ym(a: &App, path: &str, pairs: &[(&str, &str)]) -> Result<V> {
    let token = a.token();
    ensure!(!token.is_empty(), "Подключите Яндекс Музыку в настройках");
    let v: V = a
        .client
        .get(format!("https://api.music.yandex.net/{path}"))
        .header("Authorization", format!("OAuth {token}"))
        .query(pairs)
        .send()?
        .error_for_status()?
        .json()?;
    Ok(v["result"].clone())
}
fn cover(v: &V) -> String {
    let u = v["coverUri"]
        .as_str()
        .or(v["cover"]["uri"].as_str())
        .or(v["ogImage"].as_str())
        .unwrap_or("");
    if u.is_empty() {
        return String::new();
    }
    format!("https://{}", u.replace("%%", "400x400"))
}
fn ym_tracks(v: &V) -> Vec<V> {
    arr(v).iter().filter_map(|x|{
 let t=x.get("track").unwrap_or(x);let id=val(&t["id"]);if id.is_empty(){return None}
 let album=&t["albums"][0];let aid=val(&album["id"]);
 let artists=arr(&t["artists"]).iter().map(|a|s(a,"name")).collect::<Vec<_>>().join(", ");
 Some(json!({"source":"ym","id":if aid.is_empty(){format!("ym_{id}")}else{format!("ym_{id}:{aid}")},"artist":artists,"title":t["title"],"album":album["title"],"artist_id":format!("ym_{}",val(&t["artists"][0]["id"])),"album_id":format!("ym_{aid}"),"duration":num(t,"durationMs")/1000,"cover":cover(t),"webpage_url":format!("https://music.yandex.ru/track/{id}")}))
 }).collect()
}
fn ym_search(a: &App, query: &str) -> Result<V> {
    let v = ym(
        a,
        "search",
        &[("text", query), ("type", "all"), ("page", "0")],
    )?;
    let artists=arr(&v["artists"]["results"]).iter().map(|x|json!({"source":"ym","id":format!("ym_{}",val(&x["id"])),"name":x["name"],"cover":cover(x)})).collect::<Vec<_>>();
    let albums=arr(&v["albums"]["results"]).iter().map(|x|json!({"source":"ym","id":format!("ym_{}",val(&x["id"])),"title":x["title"],"artist":x["artists"][0]["name"],"cover":cover(x),"year":x["year"]})).collect::<Vec<_>>();
    Ok(json!({"tracks":ym_tracks(&v["tracks"]["results"]),"artists":artists,"albums":albums}))
}
pub fn ym_link(a: &App, id: &str, q: &str) -> Result<String> {
    ensure!(
        id.chars().all(|c| c.is_ascii_digit() || c == ':'),
        "Неверный ID"
    );
    let list = ym(a, &format!("tracks/{id}/download-info"), &[])?;
    let cap = q.parse::<i64>().unwrap_or(320);
    let item = arr(&list)
        .iter()
        .filter(|x| x["codec"] == "mp3")
        .max_by_key(|x| {
            let br = num(x, "bitrateInKbps");
            if br <= cap { br } else { -br }
        })
        .context("Нет доступного MP3")?;
    let raw = a
        .client
        .get(s(item, "downloadInfoUrl"))
        .send()?
        .error_for_status()?
        .text()?;
    let tag = |key: &str| -> Result<&str> {
        raw.split(&format!("<{key}>"))
            .nth(1)
            .and_then(|x| x.split('<').next())
            .context("Неверный ответ ЯМ")
    };
    let path = tag("path")?;
    let hash = md5::compute(format!(
        "XGRlBW9FXlekgbPrRHuSiA{}{}",
        path.trim_start_matches('/'),
        tag("s")?
    ));
    Ok(format!(
        "https://{}/get-mp3/{hash:x}/{}{path}",
        tag("host")?,
        tag("ts")?
    ))
}
fn ym_api(a: &App, p: &[&str], b: &V, q: &V) -> Result<V> {
    let user = || -> Result<String> { Ok(val(&ym(a, "account/status", &[])?["account"]["uid"])) };
    match p {
        ["ym", "playlists"] => {
            let uid = user()?;
            let pl = ym(a, &format!("users/{uid}/playlists/list"), &[])?;
            Ok(
                json!({"playlists":arr(&pl).iter().map(|x|json!({"kind":x["kind"],"uid":uid,"title":x["title"],"track_count":x["trackCount"],"cover":cover(x)})).collect::<Vec<_>>()}),
            )
        }
        ["ym", "likes"] => {
            let uid = user()?;
            let v = ym(a, &format!("users/{uid}/likes/tracks"), &[])?;
            let list = arr(&v["library"]["tracks"]);
            let offset = s(q, "page")
                .parse::<usize>()
                .unwrap_or(0)
                .saturating_mul(50);
            let ids = list
                .iter()
                .skip(offset)
                .take(50)
                .map(|t| val(&t["id"]))
                .collect::<Vec<_>>()
                .join(",");
            let t = ym(a, "tracks", &[("track-ids", &ids)])?;
            Ok(
                json!({"tracks":ym_tracks(&t),"total":list.len(),"has_more":offset.saturating_add(50)<list.len()}),
            )
        }
        ["ym", "playlist", kind, "tracks"] => {
            let uid = user()?;
            let path = format!("users/{uid}/playlists/{kind}");
            let pl = ym(a, &path, &[])?;
            let track = s(&b["track"], "id")
                .strip_prefix("ym_")
                .context("Нужен трек ЯМ")?;
            let (tid, album) = track.split_once(':').context("Нет альбома ЯМ")?;
            let diff = json!([{"op":"insert","at":0,"tracks":[{"id":tid,"albumId":album}]}]);
            a.client
                .post(format!("https://api.music.yandex.net/{path}/change"))
                .header("Authorization", format!("OAuth {}", a.token()))
                .form(&[
                    ("diff", diff.to_string()),
                    ("revision", val(&pl["revision"])),
                ])
                .send()?
                .error_for_status()?;
            Ok(json!({"ok":true}))
        }
        ["ym", "playlist", _] | ["ym", "playlist_ext", _, _] => {
            let uid = if p.len() == 4 {
                p[2].to_string()
            } else {
                user()?
            };
            let kind = p.last().unwrap();
            let pl = ym(a, &format!("users/{uid}/playlists/{kind}"), &[])?;
            Ok(
                json!({"title":pl["title"],"description":pl["description"],"cover":cover(&pl),"total":pl["trackCount"],"tracks":ym_tracks(&pl["tracks"])}),
            )
        }
        ["ym", "wave"] | ["ym", "station", _] => {
            let st = p.get(2).copied().unwrap_or_else(|| s(q, "station"));
            let st = if st.is_empty() { "user:onyourwave" } else { st };
            let v = ym(
                a,
                &format!("rotor/station/{st}/tracks"),
                &[("settings2", "true")],
            )?;
            Ok(json!({"tracks":ym_tracks(&v["sequence"]),"source":"ym"}))
        }
        _ => {
            let v = ym(a, "landing3/chart/world", &[])?;
            let tracks = ym_tracks(&v["chart"]["tracks"]);
            Ok(json!({"chart":tracks,"tracks":tracks,"title":v["chart"]["title"]}))
        }
    }
}
fn free(a: &App, query: &str) -> Result<V> {
    let re = Regex::new(r#"(?s)data-musmeta=['"](\{.*?\})['"]"#)?;
    for domain in ["rus.hitmotop.com", "mp3.hitmo.net"] {
        let base = Url::parse(&format!("https://{domain}/"))?;
        let Ok(page) = a
            .client
            .get(base.join("search")?)
            .query(&[("q", query)])
            .timeout(Duration::from_secs(5))
            .send()
            .and_then(|r| r.text())
        else {
            continue;
        };
        let mut tracks = vec![];
        for cap in re.captures_iter(&page).take(25) {
            let Ok(t) =
                serde_json::from_str::<V>(&cap[1].replace("&quot;", "\"").replace("&amp;", "&"))
            else {
                continue;
            };
            let u = base.join(s(&t, "url"))?.to_string();
            if !media::allowed(&u, &["hitmotop.com", "hitmo.net", "hitmo.com"]) {
                continue;
            }
            tracks.push(json!({"id":format!("free_{:x}",md5::compute(&u)),"title":t["title"],"artist":t["artist"],"source":"free","duration":num(&t,"duration"),"cover":base.join(s(&t,"img"))?.as_str(),"webpage_url":u}))
        }
        if !tracks.is_empty() {
            return Ok(V::Array(tracks));
        }
    }
    Ok(json!([]))
}
fn search(a: &App, query: &str, tab: &str) -> Result<V> {
    ensure!(!query.trim().is_empty(), "Введите запрос");
    let mut out = json!({});
    if tab == "uncensored" {
        out["free_tracks"] = free(a, query)?;
        return Ok(out);
    }
    if media::allowed(query, &["youtube.com", "youtu.be"]) {
        return extract(query, 1, false);
    }
    if media::allowed(query, &["soundcloud.com"]) {
        out["sc_tracks"] = sc(a, query)?["tracks"].take();
        return Ok(out);
    }
    thread::scope(|scope| -> Result<()> {
        let group = matches!(tab, "all" | "artists" | "albums" | "");
        let y = (group || tab == "tracks").then(|| scope.spawn(|| search_yt(a, query, tab)));
        let m = (tab == "ym" || group && !a.token().is_empty())
            .then(|| scope.spawn(|| ym_search(a, query)));
        let c = (tab == "sc" || tab == "all").then(|| scope.spawn(|| sc(a, query)));
        let mut artists = vec![];
        let mut albums = vec![];
        for (key, job) in [("tracks", y), ("ym_tracks", m), ("sc_tracks", c)] {
            let Some(job) = job else { continue };
            match job
                .join()
                .unwrap_or_else(|_| Err(anyhow::anyhow!("Ошибка поиска")))
            {
                Ok(mut data) => {
                    out[key] = data["tracks"].take();
                    artists.extend_from_slice(arr(&data["artists"]));
                    albums.extend_from_slice(arr(&data["albums"]));
                }
                Err(err) if !group => return Err(err),
                _ => {}
            }
        }
        out["artists"] = V::Array(artists);
        out["albums"] = V::Array(albums);
        Ok(())
    })?;
    Ok(out)
}
fn detail(a: &App, kind: &str, id: &str, q: &V) -> Result<V> {
    if id == "resolve" {
        let tab = match s(q, "prefer") {
            "ym" => "ym",
            "sc" => "sc",
            _ => "artists",
        };
        let d = search(a, s(q, "name"), tab)?;
        let aid = s(&d["artists"][0], "id");
        ensure!(!aid.is_empty() && aid != "resolve", "Артист не найден");
        return detail(a, "artist", aid, q);
    }
    let mut out = if let Some(n) = id.strip_prefix("ym_") {
        if kind == "album" {
            let v = ym(a, &format!("albums/{n}/with-tracks"), &[])?;
            let list = arr(&v["volumes"])
                .iter()
                .flat_map(ym_tracks)
                .collect::<Vec<_>>();
            json!({"title":v["title"],"tracks":list,"artist":v["artists"][0]["name"],"cover":cover(&v),"year":v["year"],"source":"ym"})
        } else {
            let info = ym(a, &format!("artists/{n}/brief-info"), &[])?;
            let v = ym(a, &format!("artists/{n}/tracks"), &[("page-size", "50")])?;
            json!({"source":"ym","name":info["artist"]["name"],"cover":cover(&info["artist"]),"tracks":ym_tracks(&v["tracks"])})
        }
    } else if id.starts_with("sc_") {
        let mut v = sc(a, s(q, "name"))?;
        v["source"] = json!("sc");
        v
    } else {
        yt(a, "browse", json!({"browseId":id}))?
    };
    out["id"] = json!(id);
    if s(&out, "name").is_empty() {
        out["name"] = q["name"].clone()
    }
    if s(&out, "cover").is_empty() {
        out["cover"] = out["tracks"][0]["cover"].clone()
    }
    Ok(out)
}
fn mix(a: &App, q: &V, taste: bool) -> Result<V> {
    let mut query = [s(q, "artist"), s(q, "q"), s(q, "title")]
        .into_iter()
        .find(|x| !x.is_empty())
        .unwrap_or("")
        .to_string();
    let (seeds, mut fallback, dislike) = {
        let db = a.db.lock().unwrap();
        (
            library::rows(
                &db,
                "SELECT artist_display AS artist FROM taste_signals GROUP BY artist_norm HAVING SUM(score)>0 ORDER BY SUM(score) DESC LIMIT 8",
                [],
            )?,
            library::rows(
                &db,
                "SELECT * FROM tracks WHERE id IN (SELECT track_id FROM likes UNION SELECT track_id FROM history) ORDER BY random() LIMIT 30",
                [],
            )?,
            library::rows(&db, "SELECT track_id FROM dislikes", [])?,
        )
    };
    if query.is_empty() {
        let idx = (now() as usize) % seeds.len().max(1);
        if let Some(t) = seeds.get(idx).or(fallback.first()) {
            query = s(t, "artist").into()
        }
    }
    if query.is_empty() && taste {
        return Ok(json!({"tracks":[]}));
    }
    if query.is_empty() {
        query = "top global hits".into()
    }
    let mut tracks = vec![];
    if !a.token().is_empty()
        && let Ok(v) = ym_search(a, &query)
    {
        tracks.extend_from_slice(arr(&v["tracks"]))
    }
    if let Ok(v) = search_yt(a, &query, "tracks") {
        tracks.extend_from_slice(arr(&v["tracks"]))
    }
    if !tracks.is_empty() {
        let n = now() as usize % tracks.len();
        tracks.rotate_left(n)
    }
    tracks.append(&mut fallback);
    unique(&mut tracks);
    let mut excluded = s(q, "exclude")
        .split(',')
        .collect::<std::collections::HashSet<_>>();
    excluded.extend(dislike.iter().map(|x| s(x, "track_id")));
    excluded.insert(s(q, "track_id"));
    excluded.insert(s(q, "seed"));
    tracks.retain(|t| !excluded.contains(s(t, "id")));
    tracks.truncate(s(q, "limit").parse::<usize>().unwrap_or(24).min(60));
    Ok(json!({"tracks":tracks,"source":"ytm","seeds":seeds}))
}
fn lyrics(a: &App, q: &V) -> Result<V> {
    let custom = s(q, "custom_q");
    let url = "https://lrclib.net/api";
    let mut v = V::Null;
    if custom.is_empty() {
        v = a
            .client
            .get(format!("{url}/get"))
            .query(&[
                ("artist_name", s(q, "artist")),
                ("track_name", s(q, "title")),
            ])
            .send()?
            .json()?;
    }
    if v["plainLyrics"].is_null() {
        let list: V = a
            .client
            .get(format!("{url}/search"))
            .query(&[("q", if custom.is_empty() { s(q, "q") } else { custom })])
            .send()?
            .json()?;
        v = list[0].clone();
    }
    let mut lines = vec![];
    let re = Regex::new(r"\[(\d+):(\d+(?:\.\d+)?)\]")?;
    for line in s(&v, "syncedLyrics").lines() {
        for cap in re.captures_iter(line) {
            let time = cap[1].parse::<f64>()? * 60. + cap[2].parse::<f64>()?;
            lines.push(json!({"time":time,"text":re.replace_all(line,"").trim()}))
        }
    }
    lines.sort_by(|a, b| {
        a["time"]
            .as_f64()
            .partial_cmp(&b["time"].as_f64())
            .unwrap_or(std::cmp::Ordering::Equal)
    });
    Ok(
        json!({"lyrics":v["plainLyrics"],"synced":!lines.is_empty(),"lines":lines,"source":"LRCLIB"}),
    )
}
pub fn api(a: &App, p: &[&str], b: &V, q: &V) -> Result<V> {
    match p {
        ["search"] => search(a, s(q, "q"), s(q, "tab")),
        ["home"] => {
            let mut v = search_yt(a, "top global hits", "tracks")?;
            v["trending"] = v["tracks"].take();
            Ok(v)
        }
        ["ym", ..] => ym_api(a, p, b, q),
        ["album" | "artist", id] => detail(a, p[0], id, q),
        ["wave", ..] | ["taste", "for_you"] => mix(a, q, p[0] == "taste"),
        ["lyrics", _] => lyrics(a, q),
        ["track", "stats", id] => {
            let mut v = if let Some(ym_id) = id.strip_prefix("ym_") {
                let x = ym(a, &format!("tracks/{ym_id}"), &[])?;
                json!({"likes":x[0]["likesCount"],"genre":x[0]["albums"][0]["genre"],"year":x[0]["albums"][0]["year"],"bitrate":320})
            } else if id.starts_with("sc_") && media::allowed(s(q, "url"), &["soundcloud.com"]) {
                extract(s(q, "url"), 1, true)?
            } else {
                json!({})
            };
            v["ok"] = json!(true);
            Ok(v)
        }
        ["playlists", "import_url"] => {
            let u = s(b, "url");
            let sc = media::allowed(u, &["soundcloud.com"]);
            let mut data = if media::allowed(u, &["music.yandex.ru", "music.yandex.com"]) {
                let url = Url::parse(u)?;
                let parts = url.path_segments().context("Путь")?.collect::<Vec<_>>();
                ensure!(
                    parts.len() >= 4 && parts[0] == "users" && parts[2] == "playlists",
                    "Нужна ссылка на плейлист"
                );
                ym_api(a, &["ym", "playlist_ext", parts[1], parts[3]], b, q)?
            } else {
                ensure!(
                    sc || media::allowed(u, &["youtube.com", "youtu.be"]),
                    "Неизвестный сервис"
                );
                extract(u, 500, sc)?
            };
            ensure!(!arr(&data["tracks"]).is_empty(), "Пустой плейлист");
            let title = json!(
                [s(b, "name"), s(&data, "title"), "Импорт"]
                    .into_iter()
                    .find(|x| !x.is_empty())
                    .unwrap()
            );
            data["name"] = title;
            let pl = a.api("POST", &["playlists"], &data, q)?;
            Ok(
                json!({"ok":true,"playlist_id":pl["id"],"imported_tracks":pl["track_count"],"name":pl["name"],"source":data["tracks"][0]["source"]}),
            )
        }
        _ => bail!("Неизвестный сервис"),
    }
}
