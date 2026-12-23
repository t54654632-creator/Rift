use super::*;
use std::{
    io::Write,
    net::{SocketAddr, UdpSocket},
    sync::atomic::{AtomicBool, Ordering},
    time::Instant,
};
static LINKED: AtomicBool = AtomicBool::new(false);
pub fn linked() -> bool {
    LINKED.load(Ordering::Relaxed)
}
fn frame(pipe: &mut fs::File, op: u32, v: V) -> Result<()> {
    let raw = serde_json::to_vec(&v)?;
    let mut msg = op.to_le_bytes().to_vec();
    msg.extend((raw.len() as u32).to_le_bytes());
    msg.extend(raw);
    pipe.write_all(&msg)?;
    loop {
        let mut header = [0; 8];
        pipe.read_exact(&mut header)?;
        let length = u32::from_le_bytes(header[4..].try_into()?) as usize;
        ensure!(length <= 65536, "Discord IPC");
        let mut bytes = vec![0; length];
        pipe.read_exact(&mut bytes)?;
        let reply: V = serde_json::from_slice(&bytes)?;
        ensure!(
            header[0] != 2 && reply["evt"] != "ERROR",
            "Ошибка Discord IPC"
        );
        if header[0] == 3 {
            header[0] = 4;
            pipe.write_all(&[&header[..], &bytes].concat())?;
            continue;
        }
        if op == 0 || reply["nonce"] == v["nonce"] {
            return Ok(());
        }
    }
}
fn presence(a: &App) -> Result<()> {
    let cfg = load(&a.dir.join("discord_rpc.json"));
    let cid = s(&cfg, "client_id");
    if cfg["enabled"] != true || cid.is_empty() || !cid.bytes().all(|c| c.is_ascii_digit()) {
        return Ok(());
    }
    let mut pipe = (0..10)
        .find_map(|i| {
            fs::OpenOptions::new()
                .read(true)
                .write(true)
                .open(format!(r"\\.\pipe\discord-ipc-{i}"))
                .ok()
        })
        .context("Discord не запущен")?;
    frame(&mut pipe, 0, json!({"v":1,"client_id":cid}))?;
    LINKED.store(true, Ordering::Relaxed);
    let mut last = String::new();
    loop {
        let st = a.state.lock().unwrap().clone();
        let key = format!("{}:{}", s(&st, "id"), st["playing"]);
        if key != last {
            let start = now() as i64 - num(&st, "current_time");
            let mode = match s(&cfg, "display_mode") {
                "artist" => 1,
                "track" => 2,
                _ => 0,
            };
            let activity = if st["playing"] == true {
                let mut activity = json!({"type":2,"status_display_type":mode,"details":s(&st,"title").chars().take(100).collect::<String>(),"state":s(&st,"artist").chars().take(100).collect::<String>(),"timestamps":{"start":start}});
                if num(&st, "duration") > 0 {
                    activity["timestamps"]["end"] = json!(start + num(&st, "duration"))
                }
                activity
            } else {
                V::Null
            };
            frame(
                &mut pipe,
                1,
                json!({"cmd":"SET_ACTIVITY","args":{"pid":std::process::id(),"activity":activity},"nonce":now().to_string()}),
            )?;
            last = key;
        }
        thread::sleep(Duration::from_secs(3));
        if load(&a.dir.join("discord_rpc.json")) != cfg {
            break;
        }
    }
    Ok(())
}
pub fn discord(a: Arc<App>) {
    thread::spawn(move || {
        loop {
            let _ = presence(&a);
            LINKED.store(false, Ordering::Relaxed);
            thread::sleep(Duration::from_secs(5));
        }
    });
}
fn private(addr: SocketAddr) -> bool {
    matches!(addr,SocketAddr::V4(v) if v.ip().is_loopback()||v.ip().is_private())
}
fn local_ip() -> String {
    let ip = || -> std::io::Result<String> {
        let s = UdpSocket::bind("0.0.0.0:0")?;
        s.connect("192.168.1.1:41820")?;
        Ok(s.local_addr()?.ip().to_string())
    };
    ip().unwrap_or_else(|_| "127.0.0.1".into())
}
fn send(a: &App, req: &mut Request, code: &str) -> Result<V> {
    let url = Url::parse(&format!("http://localhost{}", req.url()))?;
    let q = url.query_pairs().collect::<HashMap<_, _>>();
    match url.path() {
        "/api/wifi/handshake" => {
            let b: V = serde_json::from_reader(req.as_reader().take(1024))?;
            ensure!(s(&b, "code") == code, "Код");
            let lib = library::library(&a.db.lock().unwrap(), &a.dir, false)?;
            let pl = arr(&lib["playlists"])
                .iter()
                .map(|p| json!({"id":p["id"],"name":p["name"],"count":p["track_count"]}))
                .collect::<Vec<_>>();
            Ok(
                json!({"ok":true,"playlists":pl,"likes_count":arr(&lib["likes"]).len(),"account_name":"Rift Rust"}),
            )
        }
        "/api/wifi/library" => {
            ensure!(q.get("code").is_some_and(|x| x == code), "Код");
            let lib = library::library(&a.db.lock().unwrap(), &a.dir, true)?;
            let wanted = q.get("playlists").map(|x| x.split(',').collect::<Vec<_>>());
            let pls = arr(&lib["playlists"])
                .iter()
                .filter(|p| {
                    wanted
                        .as_ref()
                        .is_none_or(|ids| ids.contains(&val(&p["id"]).as_str()))
                })
                .collect::<Vec<_>>();
            let likes = q.get("likes").is_none_or(|x| x != "0");
            Ok(
                json!({"app":"Rift","version":1,"likes":if likes{arr(&lib["likes"])}else{&[]},"liked_albums":if likes{arr(&lib["liked_albums"])}else{&[]},"playlists":pls,"history":[]}),
            )
        }
        _ => bail!("Код"),
    }
}
pub fn share(a: &Arc<App>, renew: bool) -> Result<V> {
    let mut info = a.share.lock().unwrap();
    if !renew && num(&info, "expiry") > now() as i64 {
        return Ok(info.clone());
    }
    let server = Server::http(("0.0.0.0", 0)).map_err(|e| anyhow::anyhow!("{e}"))?;
    let port = server.server_addr().to_ip().context("IP")?.port();
    let mut random = [0u8; 6];
    #[link(name = "bcrypt")]
    unsafe extern "system" {
        fn BCryptGenRandom(
            handle: *mut std::ffi::c_void,
            buf: *mut u8,
            len: u32,
            flags: u32,
        ) -> i32;
    }
    ensure!(
        unsafe { BCryptGenRandom(std::ptr::null_mut(), random.as_mut_ptr(), 6, 2) } == 0,
        "Нет источника случайных чисел"
    );
    let code: String = random
        .iter()
        .map(|b| b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789"[*b as usize % 32] as char)
        .collect();
    let ip = local_ip();
    *info = json!({"ok":true,"ip":ip,"port":port,"expiry":now() as i64+900,"code":code,"account_name":"Rift Rust","expires_in":900});
    let a = a.clone();
    thread::spawn(move || {
        let udp = UdpSocket::bind("0.0.0.0:41820")
            .ok()
            .filter(|u| u.set_nonblocking(true).is_ok());
        let mut failures = 0;
        let start = Instant::now();
        while start.elapsed().as_secs() < 900
            && s(&a.share.lock().unwrap(), "code") == code
            && failures < 30
        {
            let mut buf = [0; 128];
            if let Some(sock) = &udp
                && let Ok((n, peer)) = sock.recv_from(&mut buf)
                && private(peer)
                && buf[..n] == *format!("RIFT_PAIR:{code}").as_bytes()
            {
                let _ = sock.send_to(
                    json!({"app":"Rift","ip":ip,"port":port,"name":"Rift Rust"})
                        .to_string()
                        .as_bytes(),
                    peer,
                );
            }
            if let Ok(Some(mut req)) = server.recv_timeout(Duration::from_millis(150)) {
                if s(&a.share.lock().unwrap(), "code") != code {
                    break;
                }
                let res = if req.remote_addr().copied().is_some_and(private) {
                    send(&a, &mut req, &code).ok()
                } else {
                    None
                };
                let _ = req.respond(if let Some(v) = res {
                    js(v)
                } else {
                    failures += 1;
                    js(json!({"error":"Неверный код"})).with_status_code(403)
                });
            }
        }
    });
    Ok(info.clone())
}
fn discover(code: &str) -> Result<SocketAddr> {
    let sock = UdpSocket::bind("0.0.0.0:0")?;
    sock.set_broadcast(true)?;
    sock.set_read_timeout(Some(Duration::from_secs(3)))?;
    sock.send_to(
        format!("RIFT_PAIR:{code}").as_bytes(),
        "255.255.255.255:41820",
    )?;
    let mut buf = [0; 1024];
    let (n, mut peer) = sock
        .recv_from(&mut buf)
        .context("Укажите IP и порт устройства")?;
    let v: V = serde_json::from_slice(&buf[..n])?;
    ensure!(v["app"] == "Rift", "Другое устройство");
    peer.set_port(num(&v, "port").try_into()?);
    Ok(peer)
}
pub fn receive(a: &App, p: &[&str], b: &V) -> Result<V> {
    let code = s(b, "code");
    ensure!(
        code.len() == 6 && code.bytes().all(|x| x.is_ascii_alphanumeric()),
        "Нужен код из 6 символов"
    );
    let host = s(b, "host")
        .trim()
        .trim_start_matches("http://")
        .trim_end_matches('/');
    let addr: SocketAddr = if host.is_empty() {
        discover(code)?
    } else if !host.contains(':') {
        format!("{host}:8000").parse()?
    } else {
        host.parse()?
    };
    ensure!(private(addr), "Нужен адрес локальной сети");
    let client = Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10))
        .build()?;
    let base = format!("http://{addr}/api/wifi");
    if p == ["wifi", "pair", "connect"] {
        let mut reply: V = client
            .post(format!("{base}/handshake"))
            .json(&json!({"code":code}))
            .send()?
            .error_for_status()?
            .json()?;
        reply["host"] = json!(addr.to_string());
        Ok(reply)
    } else {
        let ids = arr(&b["playlist_ids"])
            .iter()
            .map(val)
            .collect::<Vec<_>>()
            .join(",");
        let mut data: V = client
            .get(format!("{base}/library"))
            .query(&[
                ("code", code),
                ("playlists", &ids),
                ("likes", if b["likes"] == true { "1" } else { "0" }),
            ])
            .send()?
            .error_for_status()?
            .json()?;
        if ids.is_empty() {
            data["playlists"] = json!([])
        }
        a.api("POST", &["library", "import"], &data, &V::Null)
    }
}
