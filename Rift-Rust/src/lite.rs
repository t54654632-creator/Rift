use super::*;
use tao::{
    dpi::LogicalSize,
    event::{ElementState, Event, MouseButton, MouseScrollDelta, WindowEvent},
    event_loop::{ControlFlow, EventLoop},
    keyboard::Key,
    platform::windows::{IconExtWindows, WindowExtWindows},
    window::{Icon, Window, WindowBuilder},
};
use windows::{
    Foundation::{TimeSpan, TypedEventHandler, Uri},
    Media::{
        Core::MediaSource,
        Playback::{MediaPlaybackState, MediaPlayer},
    },
    Win32::System::WinRT::{RO_INIT_SINGLETHREADED, RoInitialize},
};
use windows_sys::Win32::{Foundation::RECT, Graphics::Gdi::*};
const ACCENT: u32 = 0xcff300;
const FG: u32 = 0xf8f5f2;
const MUTED: u32 = 0xb3a99b;
const TABS: [&str; 4] = ["Офлайн", "Любимое", "История", "Поиск"];
fn clock(seconds: i64) -> String {
    format!("{}:{:02}", seconds / 60, seconds % 60)
}
struct View {
    list: Vec<V>,
    queue: Vec<V>,
    index: usize,
    offset: usize,
    tab: usize,
    query: String,
    status: String,
    liked: bool,
    playing: bool,
    position: i64,
    total: i64,
    volume: f64,
    serial: u64,
}
impl View {
    fn reload(&mut self, a: &App, tab: usize) -> Result<()> {
        self.tab = tab;
        self.offset = 0;
        self.serial += 1;
        if tab == 3 {
            let query = self.query.trim().to_owned();
            if query.is_empty() {
                self.list.clear();
                self.status = "Введите запрос и нажмите Enter".into();
                return Ok(());
            }
            self.status = "Ищу музыку…".into();
            self.list.clear();
        } else {
            let lib = a.api("GET", &["library"], &V::Null, &V::Null)?;
            self.list = match tab {
                0 => arr(&media::scan(&a.db.lock().unwrap(), &a.dir)?["tracks"]).to_vec(),
                1 => arr(&lib["likes"]).to_vec(),
                _ => arr(&lib["history"]).to_vec(),
            };
            self.status = if self.list.is_empty() {
                if tab == 0 {
                    "Добавьте музыку в папку или найдите трек в поиске"
                } else {
                    "Пока здесь нет треков"
                }
                .into()
            } else {
                format!("Треков  ·  {}", self.list.len())
            };
        }
        Ok(())
    }
    fn play(&mut self, a: &App, mp: &MediaPlayer, base: &str, n: usize) -> Result<()> {
        if self.queue.is_empty() {
            return Ok(());
        }
        self.index = n % self.queue.len();
        let t = &self.queue[self.index];
        let mut url = Url::parse(base)?;
        url.path_segments_mut()
            .unwrap()
            .extend(["api", "stream", s(t, "id")]);
        if matches!(s(t, "source"), "sc" | "free") {
            url.query_pairs_mut()
                .append_pair("url", s(t, "webpage_url"));
        }
        let uri = Uri::CreateUri(&url.as_str().into())?;
        mp.SetSource(&MediaSource::CreateFromUri(&uri)?)?;
        mp.Play()?;
        self.status = "Подключение…".into();
        self.liked = !library::rows(
            &a.db.lock().unwrap(),
            "SELECT track_id FROM likes WHERE track_id=?",
            [s(t, "id")],
        )?
        .is_empty();
        a.api("POST", &["history"], t, &V::Null)?;
        Ok(())
    }
    fn draw(&self, w: &Window) {
        let factor = w.scale_factor();
        let px = |n: i32| (n as f64 * factor).round() as i32;
        let area = |x, y, r, b| RECT {
            left: px(x),
            top: px(y),
            right: px(r),
            bottom: px(b),
        };
        let hwnd = w.hwnd() as _;
        unsafe {
            let target = GetDC(hwnd);
            if target.is_null() {
                return;
            }
            let dc = CreateCompatibleDC(target);
            let bitmap = CreateCompatibleBitmap(target, px(536), px(658));
            let original = SelectObject(dc, bitmap);
            let fill = |r: RECT, c| {
                let br = CreateSolidBrush(c);
                FillRect(dc, &r, br);
                DeleteObject(br);
            };
            let label = |mut r: RECT, txt: &str, sz: i32, weight, color, align| {
                let f = CreateFontW(
                    -px(sz),
                    0,
                    0,
                    0,
                    weight,
                    0,
                    0,
                    0,
                    1,
                    0,
                    0,
                    5,
                    0,
                    windows_sys::w!("Segoe UI"),
                );
                let old = SelectObject(dc, f);
                SetTextColor(dc, color);
                let wide: Vec<_> = txt.encode_utf16().collect();
                DrawTextW(
                    dc,
                    wide.as_ptr(),
                    wide.len() as i32,
                    &mut r,
                    DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX | DT_VCENTER | align,
                );
                SelectObject(dc, old);
                DeleteObject(f);
            };
            fill(area(0, 0, 536, 658), 0x120f0c);
            SetBkMode(dc, TRANSPARENT as i32);
            for (i, hh) in [11, 22, 32, 18, 10].iter().enumerate() {
                let x = 22 + 6 * i as i32;
                fill(area(x, 31 - hh / 2, x + 3, 31 + hh / 2), ACCENT);
            }
            label(area(62, 8, 145, 52), "Rift", 27, 700, FG, 0);
            label(area(117, 10, 170, 54), "LITE", 11, 700, ACCENT, 0);
            label(
                area(192, 8, 512, 54),
                "Открыть папку музыки  ↗",
                13,
                500,
                MUTED,
                DT_RIGHT,
            );
            fill(area(22, 62, 514, 106), 0x25201b);
            let prompt = if self.query.is_empty() {
                "Поиск музыки    ·    Enter"
            } else {
                &self.query
            };
            label(
                area(38, 62, 449, 106),
                prompt,
                15,
                400,
                if self.query.is_empty() { MUTED } else { FG },
                0,
            );
            label(area(450, 62, 505, 106), "Найти", 14, 600, ACCENT, DT_CENTER);
            for (i, name) in TABS.iter().enumerate() {
                let x = 22 + i as i32 * 124;
                let active = self.tab == i;
                label(
                    area(x, 117, x + 114, 154),
                    name,
                    15,
                    600,
                    if active { FG } else { MUTED },
                    DT_CENTER,
                );
                if active {
                    fill(area(x, 154, x + 114, 156), ACCENT)
                }
            }
            let current = self.queue.get(self.index).unwrap_or(&V::Null);
            for (i, t) in self.list.iter().skip(self.offset).take(7).enumerate() {
                let y = 166 + i as i32 * 49;
                let active = t["id"] == current["id"];
                if active {
                    fill(area(18, y, 518, y + 48), 0x27241a)
                }
                label(
                    area(24, y, 59, y + 48),
                    &format!("{:02}", self.offset + i + 1),
                    12,
                    500,
                    if active { ACCENT } else { MUTED },
                    DT_CENTER,
                );
                label(
                    area(66, y + 2, 435, y + 26),
                    s(t, "title"),
                    15,
                    600,
                    if active { ACCENT } else { FG },
                    0,
                );
                label(
                    area(66, y + 24, 435, y + 44),
                    s(t, "artist"),
                    12,
                    400,
                    MUTED,
                    0,
                );
                label(
                    area(434, y, 505, y + 48),
                    &s(t, "source").to_uppercase(),
                    11,
                    600,
                    MUTED,
                    DT_RIGHT,
                );
            }
            label(area(24, 508, 510, 540), &self.status, 12, 400, MUTED, 0);
            fill(area(0, 542, 536, 658), 0x201c17);
            label(
                area(24, 550, 386, 579),
                if current.is_null() {
                    "Выберите трек"
                } else {
                    s(current, "title")
                },
                16,
                650,
                FG,
                0,
            );
            label(
                area(390, 550, 512, 579),
                &format!("{}  /  {}", clock(self.position), clock(self.total)),
                12,
                500,
                MUTED,
                DT_RIGHT,
            );
            fill(area(24, 582, 512, 586), 0x443c34);
            fill(
                area(
                    24,
                    582,
                    24 + (488 * self.position / self.total.max(1)).min(488) as i32,
                    586,
                ),
                ACCENT,
            );
            for (i, name) in [
                if self.liked { "♥" } else { "♡" },
                "|◀",
                if self.playing { "Ⅱ" } else { "▶" },
                "▶|",
                "−",
                "+",
            ]
            .iter()
            .enumerate()
            {
                let x = [22, 146, 224, 302, 390, 472][i];
                label(
                    area(x, 594, x + 44, 648),
                    name,
                    22,
                    600,
                    if i == 2 || i == 0 && self.liked {
                        ACCENT
                    } else {
                        FG
                    },
                    DT_CENTER,
                );
            }
            label(
                area(425, 594, 482, 648),
                &format!("{}%", (self.volume * 100.).round()),
                12,
                500,
                MUTED,
                DT_CENTER,
            );
            BitBlt(target, 0, 0, px(536), px(658), dc, 0, 0, SRCCOPY);
            SelectObject(dc, original);
            DeleteObject(bitmap);
            DeleteDC(dc);
            ReleaseDC(hwnd, target);
        }
    }
}
pub fn show(ev: EventLoop<String>, a: Arc<App>, base: &str, smoke: bool) -> Result<()> {
    unsafe { RoInitialize(RO_INIT_SINGLETHREADED)? };
    let mp = MediaPlayer::new()?;
    let session = mp.PlaybackSession()?;
    let window = WindowBuilder::new()
        .with_title("Rift Lite")
        .with_window_icon(Icon::from_resource(1, None).ok())
        .with_inner_size(LogicalSize::new(536., 658.))
        .with_visible(!smoke)
        .with_resizable(false)
        .build(&ev)?;
    let mut v = View {
        list: vec![],
        queue: vec![],
        index: 0,
        tab: 0,
        offset: 0,
        query: String::new(),
        status: String::new(),
        liked: false,
        playing: false,
        position: 0,
        total: 0,
        volume: 0.75,
        serial: 0,
    };
    mp.SetVolume(v.volume)?;
    v.reload(&a, 0)?;
    let proxy = ev.create_proxy();
    mp.MediaEnded(&TypedEventHandler::new(move |_, _| {
        let _ = proxy.send_event("next".into());
        Ok(())
    }))?;
    let proxy = ev.create_proxy();
    mp.MediaFailed(&TypedEventHandler::new(move |_, _| {
        let _ = proxy.send_event("failed".into());
        Ok(())
    }))?;
    let proxy = ev.create_proxy();
    thread::spawn(move || {
        loop {
            thread::sleep(Duration::from_millis(500));
            if proxy.send_event("tick".into()).is_err() {
                break;
            }
        }
    });
    if smoke {
        v.queue = v.list.clone();
        v.play(&a, &mp, base, 0)?
    }
    let mut cursor = (0., 0.);
    let base = base.to_string();
    ev.run(move|e,_,flow|{
 *flow=ControlFlow::Wait;
 let result=(||->Result<()>{
 let mut action=String::new();
 match e{
 Event::WindowEvent{event:WindowEvent::CloseRequested,..}=>action="close".into(),
 Event::WindowEvent{event:WindowEvent::CursorMoved{position,..},..}=>cursor=(position.x/window.scale_factor(),position.y/window.scale_factor()),
 Event::RedrawRequested(_)=>v.draw(&window),
 Event::WindowEvent{event:WindowEvent::KeyboardInput{event,..},..} if event.state==ElementState::Pressed=>{
 match event.logical_key{Key::Enter=>action="search".into(),Key::Escape=>v.query.clear(),Key::Backspace=>{v.query.pop();},Key::Character(c) if v.query.len()<160=>v.query.push_str(c),Key::Space=>v.query.push(' '),_=>{}}
 window.request_redraw();
 },
 Event::WindowEvent{event:WindowEvent::MouseWheel{delta,..},..}=>{
 let up=match delta{MouseScrollDelta::LineDelta(_,y)=>y>0.,MouseScrollDelta::PixelDelta(pos)=>pos.y>0.,_=>return Ok(())};
 v.offset=if up{v.offset.saturating_sub(2)}else{(v.offset+2).min(v.list.len().saturating_sub(7))};window.request_redraw()
 },
 Event::WindowEvent{event:WindowEvent::MouseInput{state:ElementState::Pressed,button:MouseButton::Left,..},..}=>{
 let(x,y)=(cursor.0 as usize,cursor.1 as usize);
 match y{
 0..=56 if x>290=>{a.api("POST",&["offline","open_folder"],&json!({}),&V::Null)?;},
 62..=106 if x>430=>action="search".into(),
 117..=156=>{let tab=(x.saturating_sub(22)/124).min(3);if tab==3{action="search".into()}else{v.reload(&a,tab)?}},
 166..=508=>{let idx=v.offset+(y-166)/49;if idx<v.list.len(){v.queue=v.list.clone();v.play(&a,&mp,&base,idx)?}},
 575..=593=>{if v.total>0{session.SetPosition(TimeSpan{Duration:v.total*10_000_000*x.saturating_sub(24).min(488) as i64/488})?}},
 594..=658=>action=match x{0..=90=>"like",110..=205=>"prev",206..=285=>"toggle",286..=370=>"next",371..=448=>"less",_=>"more"}.into(),
 _=>{}
 }
 window.request_redraw()
 },
 Event::UserEvent(msg)=>action=msg,_=>{}
 }
 if action.is_empty(){return Ok(())}
 match action.as_str(){
 "close"=>{let _=mp.Close();*flow=ControlFlow::Exit},
 "tick"=>{let pos=session.Position()?.Duration/10_000_000;let playing=session.PlaybackState()?==MediaPlaybackState::Playing;
 if playing==v.playing&&pos==v.position{return Ok(())}
 v.playing=playing;v.position=pos;v.total=session.NaturalDuration()?.Duration/10_000_000;
 if playing{v.status=format!("{}   ·   {}",s(&v.queue[v.index],"artist"),s(&v.queue[v.index],"source").to_uppercase())}
 if smoke&&pos>0{fs::write(a.dir.join("lite-ok"),format!("Played {pos}s / {}s",v.total))?}
 },
 "failed"=>v.status="Не удалось воспроизвести. Проверьте сеть и формат файла".into(),
 "prev"|"next"=>{let n=if action=="next"{v.index+1}else{(v.index+v.queue.len()).saturating_sub(1)};v.play(&a,&mp,&base,n)?},
 "toggle"=>if v.playing{mp.Pause()?}else if !v.queue.is_empty(){mp.Play()?}else{v.queue=v.list.clone();v.play(&a,&mp,&base,0)?},
 "less"|"more"=>{v.volume=(v.volume+if action=="less"{-0.1}else{0.1}).clamp(0.,1.);mp.SetVolume(v.volume)?},
 "like" if !v.queue.is_empty()=>{v.liked=a.api("POST",&["likes","toggle"],&v.queue[v.index],&V::Null)?["liked"]==true;if v.tab==1{v.reload(&a,1)?}},
 "search"=>{
 v.reload(&a,3)?;if !v.query.trim().is_empty(){
 let q=v.query.clone();let id=v.serial;let a=a.clone();
 thread::spawn(move||{
 let tab=if !a.token().is_empty(){"all"}else{"tracks"};
 let data=online::api(&a,&["search"],&V::Null,&json!({"q":q,"tab":tab})).unwrap_or_default();
 let _=a.view.as_ref().unwrap().send_event(format!("results:{id}:{data}"));
 });}
 },
 _=>if let Some(raw)=action.strip_prefix(&format!("results:{}:",v.serial)){let d:V=serde_json::from_str(raw)?;v.list=["ym_tracks","tracks","sc_tracks"].into_iter().flat_map(|k|arr(&d[k]).iter().cloned()).collect();v.status=if v.list.is_empty(){"Нет результатов. Проверьте подключение".into()}else{format!("Найдено  ·  {}",v.list.len())};}
 }
 window.request_redraw();Ok(())
 })();if let Err(err)=result{v.status=err.to_string();window.request_redraw()}
 })
}
