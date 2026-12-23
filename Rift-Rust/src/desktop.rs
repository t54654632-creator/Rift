use super::*;
use tao::{
    dpi::{LogicalPosition, LogicalSize},
    event::{ElementState, Event, MouseButton, WindowEvent},
    event_loop::{ControlFlow, EventLoop},
    platform::windows::{IconExtWindows, WindowBuilderExtWindows, WindowExtWindows},
    window::{Icon, Window, WindowBuilder},
};
use windows_sys::Win32::{Foundation::RECT, Graphics::Gdi::*};
use wry::{
    MemoryUsageLevel, WebContext, WebViewBuilder, WebViewBuilderExtWindows, WebViewExtWindows,
};

// The island owns only a Win32 window. All painting is on the UI thread.
fn paint(w: &Window, st: &V) {
    let dpi = w.scale_factor();
    let px = |n: i32| (n as f64 * dpi).round() as i32;
    let rect = |x, y, r, b| RECT {
        left: px(x),
        top: px(y),
        right: px(r),
        bottom: px(b),
    };
    let hwnd = w.hwnd() as _;
    unsafe {
        let dc = GetDC(hwnd);
        if dc.is_null() {
            return;
        }
        let bg = CreateSolidBrush(0x191510);
        FillRect(dc, &rect(0, 0, 394, 66), bg);
        DeleteObject(bg);
        SetBkMode(dc, TRANSPARENT as _);
        let label = |mut area: RECT, text: &str, size, weight, color, align| {
            let font = CreateFontW(
                -px(size),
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
            let old = SelectObject(dc, font);
            SetTextColor(dc, color);
            let wide: Vec<_> = text.encode_utf16().collect();
            DrawTextW(
                dc,
                wide.as_ptr(),
                wide.len() as i32,
                &mut area,
                DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX | DT_VCENTER | align,
            );
            SelectObject(dc, old);
            DeleteObject(font);
        };
        let title = s(st, "title");
        label(
            rect(18, 6, 193, 31),
            if title.is_empty() { "Rift" } else { title },
            15,
            650,
            0xffffff,
            0,
        );
        label(rect(18, 30, 193, 53), s(st, "artist"), 12, 400, 0xc0b5ac, 0);
        let playing = st["playing"] == true;
        for (i, glyph) in [
            if st["liked"] == true { "♥" } else { "♡" },
            "◀",
            if playing { "Ⅱ" } else { "▶" },
            "▶|",
            "×",
        ]
        .iter()
        .enumerate()
        {
            let x = 196 + i as i32 * 38;
            label(
                rect(x, 4, x + 38, 58),
                glyph,
                18,
                600,
                if i == 2 || i == 0 && st["liked"] == true {
                    0xd4f500
                } else {
                    0xeeeeee
                },
                DT_CENTER,
            );
        }
        let pos = st["current_time"].as_f64().unwrap_or_default()
            / st["duration"].as_f64().unwrap_or(1.).max(1.);
        let accent = CreateSolidBrush(0xd4f500);
        FillRect(
            dc,
            &rect(22, 59, 22 + (350. * pos.clamp(0., 1.)) as i32, 61),
            accent,
        );
        DeleteObject(accent);
        ReleaseDC(hwnd, dc);
    }
}
pub fn show(ev: EventLoop<String>, app: Arc<App>, base: &str) -> Result<()> {
    let smoke = std::env::args().nth(1).as_deref() == Some("--smoke");
    let main = WindowBuilder::new()
        .with_title("Rift · Rust")
        .with_decorations(false)
        .with_visible(!smoke)
        .with_window_icon(Icon::from_resource(1, None).ok())
        .with_inner_size(LogicalSize::new(1250., 800.))
        .with_min_inner_size(LogicalSize::new(780., 520.))
        .build(&ev)?;
    let mini = WindowBuilder::new()
        .with_title("Rift · Островок")
        .with_visible(false)
        .with_skip_taskbar(true)
        .with_resizable(false)
        .with_always_on_top(true)
        .with_decorations(false)
        .with_inner_size(LogicalSize::new(394., 64.))
        .build(&ev)?;
    let scale = mini.scale_factor();
    let width = mini
        .current_monitor()
        .map(|m| m.size().width as f64 / scale)
        .unwrap_or(1366.);
    mini.set_outer_position(LogicalPosition::new((width - 394.) / 2., 12.));
    let size = mini.inner_size();
    unsafe {
        let r = CreateRoundRectRgn(
            0,
            0,
            size.width as i32 + 1,
            size.height as i32 + 1,
            size.height as i32,
            size.height as i32,
        );
        if SetWindowRgn(mini.hwnd() as _, r, 1) == 0 {
            DeleteObject(r);
        }
    }
    let mut context = WebContext::new(Some(app.dir.join("webview")));
    let proxy = ev.create_proxy();
    let allowed = format!("{base}/");
    let mut builder = WebViewBuilder::new_with_web_context(&mut context)
 .with_url(format!("{base}/?desktop=1")).with_background_color((9,9,13,255))
 .with_additional_browser_args("--renderer-process-limit=1 --disk-cache-size=16777216 --media-cache-size=8388608 --autoplay-policy=no-user-gesture-required")
 .with_navigation_handler(move |uri|uri.starts_with(&allowed))
 .with_initialization_script("addEventListener('mousedown',e=>{if(e.button===0&&e.target.closest('.pywebview-drag-region')&&!e.target.closest('button,input,select,a,[onclick]:not(.pywebview-drag-region)'))window.ipc.postMessage('drag')})")
 .with_ipc_handler(move|req|{let _=proxy.send_event(req.body().clone());});
    if smoke {
        builder=builder.with_initialization_script("addEventListener('load',async()=>{if(document.querySelector('audio')&&typeof window.riftHandleNativeCommand==='function'&&(await fetch('/api/library')).ok)window.ipc.postMessage('ready')})");
    }
    let web = builder.build(&main)?;
    let _ = web.set_memory_usage_level(MemoryUsageLevel::Low);
    let mut cursor = (0., 0.);
    ev.run(move |event, _, flow| {
        *flow = ControlFlow::Wait;
        let _keep_alive = (&web, &context);
        match event {
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                window_id,
                ..
            } if window_id == main.id() => *flow = ControlFlow::Exit,
            Event::WindowEvent {
                event: WindowEvent::CursorMoved { position, .. },
                window_id,
                ..
            } if window_id == mini.id() => {
                cursor = (
                    position.x / mini.scale_factor(),
                    position.y / mini.scale_factor(),
                )
            }
            Event::WindowEvent {
                event:
                    WindowEvent::MouseInput {
                        button: MouseButton::Left,
                        state: ElementState::Pressed,
                        ..
                    },
                window_id,
                ..
            } if window_id == mini.id() => {
                if cursor.1 > 53. {
                    let dur = app.state.lock().unwrap()["duration"]
                        .as_f64()
                        .unwrap_or_default();
                    app.commands
                        .lock()
                        .unwrap()
                        .push(json!({"cmd":"seek","value":dur*((cursor.0-22.)/350.).clamp(0.,1.)}));
                    app.queued.notify_one();
                } else if cursor.0 < 196. {
                    let _ = mini.drag_window();
                } else {
                    let i = ((cursor.0 - 196.) / 38.) as usize;
                    if let Some(cmd) = ["like", "prev", "toggle", "next"].get(i) {
                        app.commands.lock().unwrap().push(json!({"cmd":cmd}));
                        app.queued.notify_one();
                    } else {
                        mini.set_visible(false);
                        *app.visible.lock().unwrap() = false;
                    }
                }
            }
            Event::RedrawRequested(id) if id == mini.id() => {
                paint(&mini, &app.state.lock().unwrap())
            }
            Event::UserEvent(action) => match action.as_str() {
                "drag" => {
                    let _ = main.drag_window();
                }
                "minimize" => main.set_minimized(true),
                "maximize" => main.set_maximized(!main.is_maximized()),
                "close" => *flow = ControlFlow::Exit,
                "show" => {
                    mini.set_visible(true);
                    mini.request_redraw()
                }
                "hide" => mini.set_visible(false),
                "paint" => mini.request_redraw(),
                "ready" if smoke => {
                    let _ = fs::write(app.dir.join("ready"), "OK");
                }
                _ => {}
            },
            _ => {}
        }
    })
}
