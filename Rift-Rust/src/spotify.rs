//! Windows browser handoff. The verifier and Spotify tokens never pass through
//! the local HTTP server. Consume a callback exactly once, with bounded lifetime.
use super::*;
use std::time::Instant;

pub struct Pending {
    started: Instant,
    nonce: String,
    result: Option<V>,
}

fn open(url: &str) -> Result<()> {
    use std::ptr::{null, null_mut};
    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    let wide: Vec<_> = url.encode_utf16().chain([0]).collect();
    let result = unsafe {
        ShellExecuteW(
            null_mut(),
            windows_sys::core::w!("open"),
            wide.as_ptr(),
            null(),
            null(),
            1,
        )
    };
    ensure!(
        result as isize > 32,
        "Не удалось открыть браузер по умолчанию"
    );
    Ok(())
}

// Only the public embed for the supplied playlist. Never forward user cookies,
// query parameters or media URLs to the renderer.
fn preview(id: &str) -> Result<V> {
    ensure!(
        id.len() == 22 && id.bytes().all(|c| c.is_ascii_alphanumeric()),
        "Проверьте ссылку Spotify"
    );
    let mut html = String::new();
    let response = Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(12))
        .build()?
        .get(format!("https://open.spotify.com/embed/playlist/{id}"))
        .send()
        .context("Не удалось подключиться к Spotify")?;
    ensure!(
        response.status().is_success(),
        "Плейлист недоступен. Проверьте ссылку и доступ к Spotify."
    );
    response.take(2_000_001).read_to_string(&mut html)?;
    ensure!(html.len() <= 2_000_000, "Слишком большой ответ Spotify");
    let re = regex::Regex::new(r#"(?s)<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>"#)?;
    let data: V = serde_json::from_str(
        &re.captures(&html)
            .context("Spotify не показал плейлист. Проверьте доступ по ссылке.")?[1],
    )?;
    let pl = &data["props"]["pageProps"]["state"]["data"]["entity"];
    ensure!(
        s(pl, "id") == id && !arr(&pl["trackList"]).is_empty(),
        "Нет открытых треков. Для закрытого плейлиста используйте вход или архив."
    );
    let items:Vec<_>=arr(&pl["trackList"]).iter().map(|t|{
        if s(t,"entityType")!="track" {return V::Null;}
        json!({"uri":s(t,"uri"),"name":s(t,"title"),"artist":s(t,"subtitle"),"duration_ms":num(t,"duration")})
    }).collect();
    Ok(json!({"name":s(pl,"name"),"items":items}))
}

pub fn api(a: &App, host: &str, action: &str, b: &V) -> Result<V> {
    if action == "preview" {
        return preview(s(b, "id"));
    }
    if action == "dashboard" || action == "privacy" {
        ensure!(a.view.is_some(), "Откройте настройки Spotify в браузере");
        open(if action == "dashboard" {
            "https://developer.spotify.com/dashboard"
        } else {
            "https://www.spotify.com/account/privacy/"
        })?;
        return Ok(json!({"ok":true}));
    }
    let nonce = s(b, "state");
    let valid = |t: &str| {
        t.len() == 43
            && t.bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_'))
    };
    ensure!(valid(nonce), "Недействительный запрос входа");
    let mut pending = a.spotify.lock().unwrap();
    if action == "authorize" {
        let id = s(b, "client_id");
        let challenge = s(b, "code_challenge");
        ensure!(
            id.len() == 32 && id.bytes().all(|c| c.is_ascii_hexdigit()) && valid(challenge),
            "Проверьте Client ID Spotify"
        );
        let mut url = Url::parse("https://accounts.spotify.com/authorize")?;
        url.query_pairs_mut().extend_pairs([
            ("response_type", "code"),
            ("client_id", id),
            ("state", nonce),
            ("redirect_uri", &format!("http://{host}/spotify/callback")),
            (
                "scope",
                if b["playlist_only"] == true {
                    "playlist-read-private"
                } else {
                    "playlist-read-private user-library-read"
                },
            ),
            ("code_challenge_method", "S256"),
            ("code_challenge", challenge),
        ]);
        *pending = Some(Pending {
            started: Instant::now(),
            nonce: nonce.into(),
            result: None,
        });
        drop(pending);
        // Headless mode allows a caller to open the authorization URL manually.
        if a.view.is_some() {
            open(url.as_str())?;
        }
        return Ok(json!({"ok":true,"url":url.as_str()}));
    }
    let p = pending
        .as_mut()
        .filter(|p| p.nonce == nonce && p.started.elapsed().as_secs() < 600)
        .context("Запрос входа истёк. Войдите ещё раз.")?;
    match action {
        "cancel" => {
            *pending = None;
            Ok(json!({"ok":true}))
        }
        "poll" => {
            if let Some(result) = p.result.take() {
                *pending = None;
                Ok(result)
            } else {
                Ok(json!({"waiting":true}))
            }
        }
        _ => bail!("Неизвестный запрос Spotify"),
    }
}

pub fn callback(a: &App, url: &Url) -> ResponseBox {
    let q = url.query_pairs().collect::<HashMap<_, _>>();
    let mut pending = a.spotify.lock().unwrap();
    let code = q.get("code").map(|v| v.as_ref()).unwrap_or("");
    let denied = q.contains_key("error");
    let state = q.get("state").map(|v| v.as_ref()).unwrap_or("");
    let (status, msg) = if let Some(p) = pending.as_mut().filter(|p| {
        p.nonce == state
            && p.started.elapsed().as_secs() < 600
            && p.result.is_none()
            && (denied || (1..=4096).contains(&code.len()))
    }) {
        p.result = Some(if denied {
            json!({"denied":true})
        } else {
            json!({"code":code})
        });
        (
            200,
            if denied {
                "Вход отменён. Вернитесь в Rift."
            } else {
                "Ответ Spotify получен. Вернитесь в Rift."
            },
        )
    } else {
        (400, "Ссылка устарела. Начните вход в Rift заново.")
    };
    let mut r = reply(
        format!(
            "<!doctype html><meta charset=utf-8><title>Rift</title><body style='background:#101216;color:white;font:18px system-ui;text-align:center;padding:15vh'><h1>Rift</h1>{msg}"
        ),
        "text/html; charset=utf-8",
    );
    r.add_header(h("Referrer-Policy", "no-referrer"));
    r.add_header(h("Cache-Control", "no-store"));
    r.add_header(h(
        "Content-Security-Policy",
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
    ));
    r.with_status_code(status)
}
