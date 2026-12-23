use super::*;
use library::rows;
use rusqlite::{Connection as Db, params};
use std::io::{Seek, SeekFrom};
fn ext(path: &Path) -> String {
    path.extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase()
}
fn mime(path: &Path) -> &'static str {
    match ext(path).as_str() {
        "mp3" => "audio/mpeg",
        "m4a" | "mp4" => "audio/mp4",
        "opus" | "ogg" => "audio/ogg",
        "flac" => "audio/flac",
        "webm" => "audio/webm",
        "aac" => "audio/aac",
        "wav" => "audio/wav",
        "jpg" | "jpeg" => "image/jpeg",
        "png" => "image/png",
        "gif" => "image/gif",
        "webp" => "image/webp",
        _ => "application/octet-stream",
    }
}
fn digest(id: &str) -> String {
    format!("{:x}", md5::compute(id))
}
pub fn scan(db: &Db, dir: &Path) -> Result<V> {
    let folder = dir.join("offline_music");
    let known = rows(
        db,
        "SELECT t.*,o.file_name,o.cover_file FROM offline_downloads o JOIN tracks t ON t.id=o.track_id ORDER BY o.downloaded_at DESC",
        [],
    )?;
    let mut tracks = vec![];
    let mut total = 0;
    for entry in fs::read_dir(&folder)?.flatten() {
        let path = entry.path();
        if !entry.file_type()?.is_file() || !mime(&path).starts_with("audio/") {
            continue;
        }
        let file = entry.file_name().to_string_lossy().to_string();
        let stem = path.file_stem().unwrap_or_default().to_string_lossy();
        let (artist, title) = stem
            .split_once(" - ")
            .unwrap_or(("Локальная музыка", &stem));
        let mut t=known.iter().find(|t|s(t,"file_name")==file).cloned().unwrap_or_else(||json!({"id":format!("local_{}",digest(&file)),"source":"local","title":title,"artist":artist,"duration":0,"cover":"","file_name":file}));
        if !s(&t, "cover_file").is_empty() {
            t["cover"] = json!(format!("/api/offline/cover/{}", s(&t, "cover_file")))
        }
        let size = entry.metadata()?.len();
        total += size;
        t["size_bytes"] = json!(size);
        tracks.push(t);
    }
    let ids = tracks.iter().map(|t| &t["id"]).collect::<Vec<_>>();
    Ok(
        json!({"ok":true,"ids":ids,"count":ids.len(),"folder":folder,"can_open_folder":true,"total_bytes":total,"tracks":tracks}),
    )
}
fn local(a: &App, id: &str) -> Result<Option<PathBuf>> {
    let data = scan(&a.db.lock().unwrap(), &a.dir)?;
    Ok(arr(&data["tracks"])
        .iter()
        .find(|x| s(x, "id") == id)
        .map(|t| a.dir.join("offline_music").join(s(t, "file_name"))))
}
fn bounds(range: &str, len: u64) -> Option<(u64, u64)> {
    let (left, right) = range.strip_prefix("bytes=")?.split_once('-')?;
    let last = len.checked_sub(1)?;
    let start = if left.is_empty() {
        len.saturating_sub(right.parse().ok()?)
    } else {
        left.parse().ok()?
    };
    let end = if left.is_empty() || right.is_empty() {
        last
    } else {
        last.min(right.parse().ok()?)
    };
    (start <= end).then_some((start, end))
}
pub fn stream(a: &App, id: &str, q: &V, range: &str) -> Reply {
    let path = match local(a, id)? {
        Some(p) => p,
        None => fetch(a, id, q)?,
    };
    let mut f = fs::File::open(&path)?;
    let len = f.metadata()?.len();
    let (start, end) = if range.is_empty() {
        (0, len.saturating_sub(1))
    } else if let Some(b) = bounds(range, len) {
        b
    } else {
        return Ok(Response::empty(416)
            .with_header(h("Content-Range", &format!("bytes */{len}")))
            .boxed());
    };
    let n = (end + 1 - start).min(len);
    f.seek(SeekFrom::Start(start))?;
    let mut headers = vec![h("Accept-Ranges", "bytes"), h("Content-Type", mime(&path))];
    if !range.is_empty() {
        headers.push(h("Content-Range", &format!("bytes {start}-{end}/{len}")))
    }
    Ok(Response::new(
        StatusCode(if range.is_empty() { 200 } else { 206 }),
        headers,
        f.take(n),
        Some(n as usize),
        None,
    )
    .boxed())
}
pub fn ytdlp() -> Result<Command> {
    let exe = std::env::current_exe()?.with_file_name("yt-dlp.exe");
    ensure!(exe.exists(), "Положите yt-dlp.exe рядом с Rift.exe");
    let mut c = Command::new(exe);
    c.creation_flags(0x08000000).args([
        "--ignore-config",
        "--js-runtimes",
        "node",
        "--no-warnings",
        "--no-progress",
        "--socket-timeout",
        "8",
        "--retries",
        "1",
        "--extractor-retries",
        "1",
        "--encoding",
        "utf-8",
    ]);
    Ok(c)
}
pub fn allowed(raw: &str, domains: &[&str]) -> bool {
    Url::parse(raw).is_ok_and(|u| {
        u.scheme() == "https"
            && u.port().is_none()
            && u.host_str().is_some_and(|host| {
                domains
                    .iter()
                    .any(|d| *d == host || host.ends_with(&format!(".{d}")))
            })
    })
}
fn fetch(a: &App, id: &str, q: &V) -> Result<PathBuf> {
    ensure!(!id.is_empty() && id.len() < 256, "Некорректный трек");
    let quality = match s(q, "q") {
        "128" => "128",
        "192" => "192",
        "320" => "320",
        _ => "auto",
    };
    let key = digest(&format!("{id}@{quality}"));
    let lock = {
        let mut jobs = a.jobs.lock().unwrap();
        jobs.retain(|_, l| Arc::strong_count(l) > 1);
        jobs.entry(key.clone()).or_default().clone()
    };
    let _guard = lock.lock().unwrap();
    let dir = a.dir.join("audio_cache");
    let base = dir.join(&key);
    let hit = || {
        ["mp3", "webm", "m4a", "opus", "ogg", "aac", "mp4", "flac"]
            .iter()
            .map(|ext| base.with_extension(ext))
            .find(|p| p.is_file() && p.metadata().is_ok_and(|x| x.len() > 0))
    };
    if let Some(p) = hit() {
        return Ok(p);
    }
    if id.starts_with("free_") || id.starts_with("ym_") {
        let link = if let Some(ym) = id.strip_prefix("ym_") {
            online::ym_link(a, ym, quality)?
        } else {
            let u = s(q, "url");
            ensure!(
                allowed(u, &["hitmo.com", "hitmo.net", "hitmotop.com"]),
                "Нет ссылки MP3"
            );
            u.to_string()
        };
        let mut resp = a
            .client
            .get(link)
            .timeout(Duration::from_secs(90))
            .send()?
            .error_for_status()?;
        let tmp = base.with_extension("tmp");
        let n = std::io::copy(&mut resp, &mut fs::File::create(&tmp)?)?;
        ensure!(n > 0, "Нет данных");
        fs::rename(tmp, base.with_extension("mp3"))?;
    } else {
        let url = if id.starts_with("sc_") {
            let mut u = s(q, "url").to_string();
            if u.is_empty() {
                u = a.db.lock().unwrap().query_row(
                    "SELECT webpage_url FROM tracks WHERE id=?",
                    [id],
                    |r| r.get(0),
                )?;
            }
            ensure!(allowed(&u, &["soundcloud.com"]), "Нет ссылки SoundCloud");
            u
        } else {
            ensure!(
                id.len() == 11
                    && id
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_'),
                "Недопустимый ID YouTube Music"
            );
            format!("https://music.youtube.com/watch?v={id}")
        };
        let mut cmd = ytdlp()?;
        let fmt = if quality == "auto" {
            "bestaudio/best[acodec!=none]".into()
        } else {
            format!("bestaudio[abr<={quality}]/bestaudio")
        };
        let result = cmd
            .current_dir(&dir)
            .args([
                "--no-playlist",
                "--no-continue",
                "--max-filesize",
                "140M",
                "--fixup",
                "never",
                "-f",
                &fmt,
                "-o",
                &format!("{key}.%(ext)s"),
                "--",
                &url,
            ])
            .output()?;
        if !result.status.success() && String::from_utf8_lossy(&result.stderr).contains("Sign in") {
            bail!(
                "YouTube требует входа. На этом подключении анонимное воспроизведение недоступно"
            );
        }
        ensure!(
            result.status.success(),
            "Источник не отдал аудио. Проверьте сеть и доступность трека"
        );
    }
    let path = hit().context("Источник не предоставил совместимое аудио")?;
    let mut files = fs::read_dir(&dir)?
        .flatten()
        .filter(|e| {
            e.path() != path
                && mime(&e.path()).starts_with("audio/")
                && e.path().file_stem().is_some_and(|st| st.len() == 32)
        })
        .collect::<Vec<_>>();
    files.sort_by_key(|e| e.metadata().and_then(|m| m.modified()).ok());
    for f in files.iter().take(files.len().saturating_sub(14)) {
        let _ = fs::remove_file(f.path());
    }
    Ok(path)
}
pub fn prefetch(a: &Arc<App>, id: &str, b: &V, q: &V) {
    let t = if id == "batch" {
        b["tracks"][0].clone()
    } else {
        json!({"id":id,"url":q["url"],"meta_only":q["meta_only"]=="1"})
    };
    if t["meta_only"] == true || s(&t, "id").is_empty() || a.jobs.lock().unwrap().len() > 1 {
        return;
    }
    let a = a.clone();
    let quality = b["quality"].clone();
    thread::spawn(move || {
        let id = s(&t, "id");
        if let Ok(None) = local(&a, id) {
            let _ = fetch(&a, id, &json!({"q":quality,"url":t["url"]}));
        }
    });
}
pub fn offline(a: &App, m: &str, p: &[&str], b: &V) -> Result<V> {
    let folder = a.dir.join("offline_music");
    match p {
        ["offline", "list"] => scan(&a.db.lock().unwrap(), &a.dir),
        ["offline", "open_folder"] => {
            Command::new("explorer.exe").arg(folder).spawn()?;
            Ok(json!({"ok":true}))
        }
        ["offline", "download"] => {
            let t = &b["track"];
            let id = s(t, "id");
            if local(a, id)?.is_some() {
                return Ok(json!({"ok":true}));
            }
            let cfg = load(&a.dir.join("ui_settings.json"));
            let cached = fetch(
                a,
                id,
                &json!({"url":t["webpage_url"],"q":cfg["audio_quality"]}),
            )?;
            let file = format!("rift-{}.{}", digest(id), ext(&cached));
            let target = folder.join(&file);
            let mut db = a.db.lock().unwrap();
            let tx = db.transaction()?;
            library::upsert(&tx, t)?;
            let n = fs::copy(&cached, &target)?;
            tx.execute("INSERT OR REPLACE INTO offline_downloads(track_id,file_name,content_type,size_bytes,downloaded_at) VALUES(?,?,?,?,?)",params![id,file,mime(&target),n,now()])?;
            tx.commit()?;
            Ok(json!({"ok":true,"size_bytes":n}))
        }
        ["offline", id] if m == "DELETE" || *id == "clear" => {
            let db = a.db.lock().unwrap();
            for entry in rows(&db, "SELECT * FROM offline_downloads", [])? {
                let k = s(&entry, "track_id");
                if *id != "clear" && *id != k {
                    continue;
                }
                let name = s(&entry, "file_name");
                if name.starts_with(&format!("rift-{}.", digest(k)))
                    && !name.contains(['/', '\\', ':'])
                {
                    let path = folder.join(name);
                    if path.is_file() {
                        fs::remove_file(path)?
                    }
                }
                db.execute("DELETE FROM offline_downloads WHERE track_id=?", [k])?;
            }
            Ok(json!({"ok":true}))
        }
        _ => bail!("Неизвестный запрос офлайн"),
    }
}
pub fn picture(a: &App, name: &str, offline: bool) -> Reply {
    ensure!(
        !name.contains(['/', '\\', ':']) && !name.starts_with('.'),
        "Неверный путь"
    );
    let file = a
        .dir
        .join(if offline {
            "offline_music/covers"
        } else {
            "custom_media"
        })
        .join(name);
    ensure!(mime(&file).starts_with("image/"), "Нужна картинка");
    Ok(Response::from_file(fs::File::open(&file)?)
        .with_header(h("Content-Type", mime(&file)))
        .boxed())
}
pub fn image(a: &App, q: &V) -> Reply {
    let raw = s(q, "url");
    let url = if raw.is_empty() && s(q, "tid").len() == 11 {
        format!("https://i.ytimg.com/vi/{}/hqdefault.jpg", s(q, "tid"))
    } else {
        raw.to_string()
    };
    ensure!(
        allowed(
            &url,
            &[
                "ytimg.com",
                "googleusercontent.com",
                "ggpht.com",
                "yandex.net",
                "yandex.ru",
                "sndcdn.com",
                "scdn.co",
                "mzstatic.com",
                "last.fm",
                "lastfm.freetls.fastly.net"
            ]
        ),
        "Домен обложки не поддерживается"
    );
    let r = a.client.get(url).send()?.error_for_status()?;
    let ct = r
        .headers()
        .get("content-type")
        .context("Нет типа")?
        .to_str()?;
    ensure!(
        matches!(
            ct,
            "image/png" | "image/jpeg" | "image/webp" | "image/gif" | "image/avif"
        ),
        "Нужна картинка"
    );
    let hdr = h("Content-Type", ct);
    Ok(Response::new(StatusCode(200), vec![hdr], r.take(8_388_608), None, None).boxed())
}
pub fn upload(a: &App, data: &[u8]) -> Reply {
    let end = data.iter().position(|x| *x == 10).context("Multipart")?;
    ensure!((3..256).contains(&end), "Multipart");
    let sep = &data[..end - 1];
    let mut fields = json!({});
    let mut url = String::new();
    {
        let mut rest = data;
        while let Some(i) = rest.windows(sep.len()).position(|v| v == sep) {
            let bytes = rest[..i].strip_suffix(b"\r\n").unwrap_or(&rest[..i]);
            rest = &rest[i + sep.len()..];
            let Some(idx) = bytes.windows(4).position(|w| w == b"\r\n\r\n") else {
                continue;
            };
            let head = String::from_utf8_lossy(&bytes[..idx]);
            let value = &bytes[idx + 4..];
            let name = head
                .split("name=\"")
                .nth(1)
                .unwrap_or("")
                .split('"')
                .next()
                .unwrap_or("");
            if name == "file" {
                let ext = if value.starts_with(b"\xff\xd8\xff") {
                    "jpg"
                } else if value.starts_with(b"\x89PNG") {
                    "png"
                } else if value.starts_with(b"GIF8") {
                    "gif"
                } else if value.get(8..12) == Some(b"WEBP") {
                    "webp"
                } else {
                    bail!("Нужна картинка JPG, PNG, GIF или WebP")
                };
                let file = format!("{:x}.{ext}", md5::compute(value));
                fs::write(a.dir.join("custom_media").join(&file), value)?;
                url = format!("/api/custom_media/{file}");
            } else if matches!(name, "entity_type" | "entity_id") {
                fields[name] = json!(String::from_utf8_lossy(value))
            }
        }
    }
    ensure!(!url.is_empty(), "Нет файла");
    fields["cover_url"] = json!(url);
    if !s(&fields, "entity_id").is_empty() {
        a.api("POST", &["covers", "custom"], &fields, &V::Null)?;
    }
    Ok(js(json!({"ok":true,"url":url})))
}
