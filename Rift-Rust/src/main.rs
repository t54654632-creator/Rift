#![windows_subsystem = "windows"]
use anyhow::{Context, Result, bail, ensure};
use reqwest::blocking::Client;
use serde_json::{Value as V, json};
use std::{
    collections::HashMap,
    fs,
    io::Read,
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::Command,
    sync::{Arc, Condvar, Mutex},
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tao::event_loop::EventLoopProxy;
use tiny_http::{Header, Request, Response, ResponseBox, Server, StatusCode};
use url::Url;
mod connect;
mod desktop;
mod island;
mod library;
mod lite;
mod media;
mod online;
mod recommend;
mod spotify;
type Reply = Result<ResponseBox>;
fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64()
}
fn s<'a>(v: &'a V, k: &str) -> &'a str {
    v[k].as_str().unwrap_or("")
}
fn val(v: &V) -> String {
    if v.is_number() {
        v.to_string()
    } else {
        v.as_str().unwrap_or("").into()
    }
}
fn num(v: &V, k: &str) -> i64 {
    v[k].as_f64().unwrap_or_default() as i64
}
fn arr(v: &V) -> &[V] {
    v.as_array().map(Vec::as_slice).unwrap_or_default()
}
fn h(k: &str, v: &str) -> Header {
    Header::from_bytes(k, v).unwrap()
}
fn reply(data: impl Into<Vec<u8>>, mime: &str) -> ResponseBox {
    Response::from_data(data)
        .with_header(h("Content-Type", mime))
        .boxed()
}
fn js(v: V) -> ResponseBox {
    reply(v.to_string(), "application/json; charset=utf-8")
}
fn load(path: &Path) -> V {
    fs::read(path)
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or(json!({}))
}
fn save(path: &Path, data: &[u8]) -> Result<()> {
    let part = path.with_extension("tmp");
    fs::write(&part, data)?;
    fs::rename(part, path)?;
    Ok(())
}
struct App {
    spotify: Mutex<Option<spotify::Pending>>,
    last_feed: Mutex<std::collections::VecDeque<Vec<String>>>,
    dir: PathBuf,
    db: Mutex<rusqlite::Connection>,
    client: Client,
    view: Option<EventLoopProxy<String>>,
    visible: Mutex<bool>,
    state: Mutex<V>,
    commands: Mutex<Vec<V>>,
    changed: Condvar,
    queued: Condvar,
    share: Mutex<V>,
    settings: Mutex<()>,
    errors: Mutex<Vec<V>>,
    jobs: Mutex<HashMap<String, Arc<Mutex<()>>>>,
}
impl App {
    fn token(&self) -> String {
        fs::read_to_string(self.dir.join("ym_token.txt"))
            .unwrap_or_default()
            .trim()
            .into()
    }
    fn api(&self, m: &str, p: &[&str], b: &V, q: &V) -> Result<V> {
        let post = m == "POST";
        match p {
            ["health"] => {
                Ok(json!({"ok":true,"version":env!("CARGO_PKG_VERSION"),"backend":"rust"}))
            }
            ["player", "state"] => {
                let mut st = self.state.lock().unwrap();
                if post {
                    let ver = num(&st, "ver") + 1;
                    *st = b.clone();
                    st["ver"] = json!(ver);
                    self.changed.notify_all();
                    if *self.visible.lock().unwrap()
                        && let Some(view) = &self.view
                    {
                        let _ = view.send_event("paint".into());
                    }
                } else if val(&q["since"]) == val(&st["ver"]) {
                    st = self
                        .changed
                        .wait_timeout(st, Duration::from_secs(12))
                        .unwrap()
                        .0
                }
                Ok(st.clone())
            }
            ["player", "command"] if post => {
                let mut queue = self.commands.lock().unwrap();
                if queue.len() < 64 {
                    queue.push(b.clone())
                }
                self.queued.notify_one();
                Ok(json!({"ok":true}))
            }
            ["player", "commands"] => {
                let mut queue = self.commands.lock().unwrap();
                if queue.is_empty() {
                    queue = self
                        .queued
                        .wait_timeout(queue, Duration::from_secs(12))
                        .unwrap()
                        .0
                }
                Ok(json!({"commands":std::mem::take(&mut *queue)}))
            }
            ["desktop", "theme"] => Ok(json!({"ok":true})),
            ["desktop", kind, act] if post => {
                let proxy = self.view.as_ref().context("Только в приложении")?;
                let mut vis = self.visible.lock().unwrap();
                let action = match *kind {
                    "island" => {
                        *vis = match *act {
                            "show" => true,
                            "hide" => false,
                            _ => !*vis,
                        };
                        if *vis { "show" } else { "hide" }
                    }
                    "window" if matches!(*act, "minimize" | "maximize" | "close") => act,
                    _ => bail!("Неизвестная команда"),
                };
                let _ = proxy.send_event(action.to_string());
                Ok(json!({"ok":true,"visible":*vis}))
            }
            ["settings", "tokens"] => {
                let _lock = self.settings.lock().unwrap();
                if post {
                    let raw = s(b, "ym_token").trim();
                    let token = raw
                        .split("access_token=")
                        .last()
                        .unwrap_or("")
                        .split('&')
                        .next()
                        .unwrap_or("")
                        .trim_start_matches("OAuth ");
                    ensure!(!token.contains(['\n', '\r']), "Недопустимый токен");
                    save(&self.dir.join("ym_token.txt"), token.as_bytes())?;
                }
                Ok(json!({"ok":true,"ym_set":!self.token().is_empty()}))
            }
            ["settings", ..] => {
                let file = match &p[1..] {
                    ["ui"] => "ui_settings.json",
                    ["theme", "custom"] => "custom_theme.json",
                    ["discord"] => "discord_rpc.json",
                    _ => bail!("Неизвестная настройка"),
                };
                let _lock = self.settings.lock().unwrap();
                let path = self.dir.join(file);
                let mut data = load(&path);
                if post {
                    if let Some(obj) = data.as_object_mut() {
                        obj.extend(b.as_object().context("Неверные настройки")?.clone())
                    }
                    save(&path, &serde_json::to_vec_pretty(&data)?)?;
                }
                if file == "discord_rpc.json" {
                    data["connected"] = json!(connect::linked())
                }
                data["ok"] = json!(true);
                Ok(data)
            }
            ["wifi", "pair", "connect"] | ["wifi", "transfer"] if post => {
                connect::receive(self, p, b)
            }
            ["diagnostics", "network"] => {
                let mut e = self.errors.lock().unwrap();
                if m == "DELETE" {
                    e.clear()
                }
                Ok(json!({"events":*e,"stats":{"errors":e.len(),"resumes":0,"hls_retries":0}}))
            }
            ["offline", ..] => media::offline(self, m, p, b),
            ["sources", "status"] | ["ym", "status"] => {
                let enabled = !self.token().is_empty();
                Ok(
                    json!({"ym":{"enabled":enabled},"enabled":enabled,"ytm":{"enabled":true},"sc":{"enabled":true}}),
                )
            }
            [
                "search" | "home" | "artist" | "album" | "wave" | "lyrics" | "ym",
                ..,
            ]
            | ["taste", "for_you"]
            | ["track", "stats", _]
            | ["playlists", "import_url"] => online::api(self, p, b, q),
            _ => library::api(&mut self.db.lock().unwrap(), &self.dir, m, p, b),
        }
    }
    fn handle(self: &Arc<Self>, req: &mut Request, host: &str) -> Reply {
        let header = |k: &str| {
            req.headers()
                .iter()
                .find(|x| x.field.as_str().as_str().eq_ignore_ascii_case(k))
                .map(|x| x.value.as_str().to_string())
                .unwrap_or_default()
        };
        // The system browser returns from Spotify cross-site. Only this
        // exact loopback callback accepts that navigation, guarded by state.
        if header("Host") == host
            && req.method().as_str() == "GET"
            && req.url().split('?').next() == Some("/spotify/callback")
        {
            return Ok(spotify::callback(
                self,
                &Url::parse(&format!("http://{host}{}", req.url()))?,
            ));
        }
        let origin = header("Origin");
        if header("Host") != host
            || (!origin.is_empty() && origin != format!("http://{host}"))
            || header("Sec-Fetch-Site") == "cross-site"
        {
            return Ok(js(json!({"error":"Origin"})).with_status_code(403));
        }
        let range = header("Range");
        let content_type = header("Content-Type");
        let url = Url::parse(&format!("http://{host}{}", req.url()))?;
        let mut q = json!({});
        for (k, v) in url.query_pairs() {
            q[k.as_ref()] = json!(v)
        }
        let path = url.path();
        match path {
            "/" | "/island" => {
                let page = if path == "/" {
                    include_str!("../web/templates/player.html")
                } else {
                    include_str!("../web/templates/island.html")
                };
                return Ok(reply(
                    page.replace("{{ app_version }}", env!("CARGO_PKG_VERSION")),
                    "text/html; charset=utf-8",
                ));
            }
            "/static/js/spotify.js" => {
                return Ok(reply(
                    include_str!("../web/static/js/spotify.js"),
                    "application/javascript; charset=utf-8",
                ));
            }
            "/static/js/player.js" => {
                return Ok(reply(
                    include_str!("../web/static/js/player.js"),
                    "text/javascript; charset=utf-8",
                ));
            }
            "/static/js/island.js" => {
                return Ok(reply(
                    include_str!("../web/static/js/island.js"),
                    "text/javascript; charset=utf-8",
                ));
            }
            "/static/css/player.css" => {
                return Ok(reply(
                    include_str!("../web/static/css/player.css"),
                    "text/css",
                ));
            }
            "/static/css/island.css" => {
                return Ok(reply(
                    include_str!("../web/static/css/island.css"),
                    "text/css",
                ));
            }
            "/favicon.ico" => {
                return Ok(reply(
                    include_bytes!("../rift_icon.ico").to_vec(),
                    "image/x-icon",
                ));
            }
            _ => {}
        }
        let Some(route) = path.strip_prefix("/api/") else {
            return Ok(js(json!({})).with_status_code(404));
        };
        let path = url::form_urlencoded::parse(format!("p={route}").as_bytes())
            .next()
            .context("Путь")?
            .1
            .into_owned();
        let p = path.split('/').collect::<Vec<_>>();
        let m = req.method().to_string();
        let mut raw = vec![];
        req.as_reader()
            .take(24 * 1024 * 1024)
            .read_to_end(&mut raw)?;
        if path == "covers/upload" && m == "POST" {
            return media::upload(self, &raw);
        }
        let b: V = if raw.is_empty() {
            json!({})
        } else {
            serde_json::from_slice(&raw)?
        };
        ensure!(b.is_object(), "Ожидается объект JSON");
        if m == "GET"
            && matches!(
                p.as_slice(),
                ["history" | "playlists"]
                    | ["playlists", _, "tracks"]
                    | ["offline", "open_folder" | "clear" | "download"]
                    | ["library", "import"]
                    | ["playlists", "import_url"]
                    | ["taste", "signal"]
                    | ["track", "duration"]
                    | [.., "toggle"]
            )
        {
            bail!("Требуется POST")
        }
        match p.as_slice() {
            ["spotify", action]
                if m == "POST"
                    && origin == format!("http://{host}")
                    && content_type.starts_with("application/json") =>
            {
                let mut r = js(spotify::api(self, host, action, &b)?);
                r.add_header(h("Cache-Control", "no-store"));
                Ok(r)
            }
            ["wifi", "account"] => Ok(js(connect::share(self, false)?)),
            ["wifi", "pair", "start"] if m == "POST" => Ok(js(connect::share(self, true)?)),
            ["stream", id] | ["offline", "file", id] => media::stream(self, id, &q, &range),
            ["offline", "cover", name] | ["custom_media", name] => {
                media::picture(self, name, p[0] == "offline")
            }
            ["img_proxy"] => media::image(self, &q),
            ["prefetch", id] => {
                media::prefetch(self, id, &b, &q);
                Ok(js(json!({"ok":true})))
            }
            _ => {
                let mut response = js(self.api(&m, &p, &b, &q)?);
                if path == "library/export" {
                    response.add_header(h(
                        "Content-Disposition",
                        "attachment; filename=rift-library.json",
                    ))
                }
                Ok(response)
            }
        }
    }
}
fn run() -> Result<()> {
    let args = std::env::args().collect::<Vec<_>>();
    let headless = args.get(1).is_some_and(|x| x == "--server");
    let exe = std::env::current_exe()?;
    let dir = std::env::var_os("RIFT_DATA_DIR")
        .map(PathBuf::from)
        .unwrap_or(exe.parent().unwrap().join("data"));
    for part in ["offline_music", "custom_media", "audio_cache"] {
        fs::create_dir_all(dir.join(part))?
    }
    let port: u16 = args.get(2).and_then(|x| x.parse().ok()).unwrap_or(18325);
    let server = Server::http(("127.0.0.1", port)).map_err(|e| anyhow::anyhow!("{e}"))?;
    let host = server.server_addr().to_string();
    let ev =
        (!headless).then(|| tao::event_loop::EventLoopBuilder::<String>::with_user_event().build());
    let app = Arc::new(App {
        last_feed:Mutex::default(),spotify:Mutex::default(),
db:Mutex::new(library::open(&dir)?),dir:dir.clone(),
client:Client::builder().user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36").timeout(Duration::from_secs(12)).connect_timeout(Duration::from_secs(5)).build()?,
view:ev.as_ref().map(|x|x.create_proxy()),visible:Mutex::default(),state:Mutex::new(json!({"ver":0})),commands:Mutex::default(),
changed:Condvar::new(),queued:Condvar::new(),share:Mutex::default(),settings:Mutex::new(()),errors:Mutex::default(),jobs:Mutex::default()
});
    let server = Arc::new(server);
    for _ in 0..12 {
        let (server, app, host) = (server.clone(), app.clone(), host.clone());
        thread::spawn(move || {
            for mut req in server.incoming_requests() {
                let resp = match app.handle(&mut req, &host) {
                    Ok(r) => r,
                    Err(e) => {
                        let msg = format!("{e:#}");
                        let mut errors = app.errors.lock().unwrap();
                        errors.insert(0, json!({"stage":"network","reason":msg,"source":"Rift"}));
                        errors.truncate(25);
                        js(json!({"error":msg,"ok":false})).with_status_code(400)
                    }
                };
                let _ = req.respond(
                    resp.with_header(h("X-Content-Type-Options", "nosniff"))
                        .with_header(h("X-Frame-Options", "DENY"))
                        .with_header(h("Cache-Control", "no-store")),
                );
            }
        });
    }
    if let Some(ev) = ev {
        desktop::repair_cached_name(&exe);
        if exe
            .file_stem()
            .is_some_and(|n| n.to_string_lossy().to_lowercase().contains("lite"))
            || args.get(1).is_some_and(|x| x.starts_with("--lite"))
        {
            lite::show(
                ev,
                app,
                &format!("http://{host}"),
                args.get(1).is_some_and(|x| x == "--lite-smoke"),
            )?
        } else {
            connect::discord(app.clone());
            desktop::show(ev, app, &format!("http://{host}"))?
        }
    } else {
        loop {
            thread::park()
        }
    }
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        let msg = format!("Rift: {e:#}\0").encode_utf16().collect::<Vec<_>>();
        if std::env::args().nth(1).as_deref() != Some("--server") {
            unsafe {
                windows_sys::Win32::UI::WindowsAndMessaging::MessageBoxW(
                    std::ptr::null_mut(),
                    msg.as_ptr(),
                    std::ptr::null(),
                    16,
                );
            }
        }
        std::process::exit(1)
    }
}
