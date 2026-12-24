use super::*;
use crate::island;
use tao::{
    dpi::{LogicalPosition, LogicalSize},
    event::{ElementState, Event, MouseButton, WindowEvent},
    event_loop::{ControlFlow, EventLoop},
    platform::windows::{IconExtWindows, WindowBuilderExtWindows},
    window::{Icon, WindowBuilder},
};
use wry::{
    MemoryUsageLevel, WebContext, WebViewBuilder, WebViewBuilderExtWindows, WebViewExtWindows,
};

// Beta 1 left a misdecoded description in the per-user Windows shell cache.
// Only migrate this executable's exact legacy value, preserving custom names.
pub fn repair_cached_name(exe: &Path) {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::System::Registry::*;
    let key = windows_sys::core::w!(
        r"Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache"
    );
    let name: Vec<_> = exe
        .as_os_str()
        .encode_wide()
        .chain(".FriendlyAppName\0".encode_utf16())
        .collect();
    let mut value = [0u16; 32];
    let mut bytes = size_of_val(&value) as u32;
    unsafe {
        if RegGetValueW(
            HKEY_CURRENT_USER,
            key,
            name.as_ptr(),
            RRF_RT_REG_SZ,
            std::ptr::null_mut(),
            value.as_mut_ptr().cast(),
            &mut bytes,
        ) == 0
            && value[..bytes as usize / 2]
                .iter()
                .copied()
                .eq("Rift \u{e2}\u{20ac}\u{a2} Rust\0".encode_utf16())
        {
            let fixed: Vec<_> = "Rift\0".encode_utf16().collect();
            RegSetKeyValueW(
                HKEY_CURRENT_USER,
                key,
                name.as_ptr(),
                REG_SZ,
                fixed.as_ptr().cast(),
                size_of_val(&fixed[..]) as u32,
            );
        }
    }
}

pub fn show(ev: EventLoop<String>, app: Arc<App>, base: &str) -> Result<()> {
    let smoke = std::env::args().nth(1).as_deref() == Some("--smoke");
    let main = WindowBuilder::new()
        .with_title("Rift")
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
        .with_inner_size(LogicalSize::new(island::WIDTH, island::COMPACT))
        .build(&ev)?;
    let scale = mini.scale_factor();
    let width = mini
        .current_monitor()
        .map(|m| m.size().width as f64 / scale)
        .unwrap_or(1366.);
    mini.set_outer_position(LogicalPosition::new(
        (width - island::WIDTH as f64) / 2.,
        12.,
    ));
    let mut island = island::Island::default();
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
        builder = builder.with_initialization_script(include_str!("../tests/smoke.js"));
    }
    let web = builder.build(&main)?;
    let _ = web.set_memory_usage_level(MemoryUsageLevel::Low);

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
                event, window_id, ..
            } if window_id == mini.id() => match event {
                WindowEvent::CursorMoved { position, .. } => {
                    island.cursor = (
                        position.x / mini.scale_factor(),
                        position.y / mini.scale_factor(),
                    );
                    if let Some(cmd) = island.dragging {
                        island.command(&app, cmd)
                    }
                }
                WindowEvent::MouseInput {
                    button: MouseButton::Left,
                    state: ElementState::Pressed,
                    ..
                } => match island.hit() {
                    "drag" => {
                        let _ = mini.drag_window();
                    }
                    "expand" => {
                        island.expanded = !island.expanded;
                        island.paint(&mini, &app, smoke)
                    }
                    "hide" => {
                        let _ = app.view.as_ref().unwrap().send_event("hide".into());
                    }
                    cmd => {
                        if matches!(cmd, "seek" | "volume") {
                            island.dragging = Some(cmd)
                        }
                        island.command(&app, cmd)
                    }
                },
                WindowEvent::MouseInput {
                    state: ElementState::Released,
                    ..
                }
                | WindowEvent::CursorLeft { .. } => island.dragging = None,
                WindowEvent::ScaleFactorChanged { .. } => mini.request_redraw(),
                WindowEvent::CloseRequested => {
                    let _ = app.view.as_ref().unwrap().send_event("hide".into());
                }
                _ => {}
            },
            Event::RedrawRequested(id) if id == mini.id() && mini.is_visible() => {
                island.paint(&mini, &app, smoke)
            }
            Event::UserEvent(action) => match action.as_str() {
                "drag" => {
                    let _ = main.drag_window();
                }
                "minimize" => main.set_minimized(true),
                "maximize" => main.set_maximized(!main.is_maximized()),
                "close" => *flow = ControlFlow::Exit,
                "show" => {
                    if !island.show(&mini, &app, smoke) {
                        *app.visible.lock().unwrap() = false;
                        let _ = web.evaluate_script("window.riftSetIsland?.(false);toast('Не удалось показать островок', true)");
                    } else if !smoke {
                        let _ = web.evaluate_script("window.riftSetIsland?.(true)");
                    }
                }
                "hide" => {
                    island::hide(&mini);
                    *app.visible.lock().unwrap() = false;
                    let _ = web.evaluate_script("window.riftSetIsland?.(false)");
                }
                "paint" if *app.visible.lock().unwrap() => island.paint(&mini, &app, smoke),
                msg if msg.starts_with("cover:") => {
                    island.artwork(&msg[6..]);
                    if *app.visible.lock().unwrap() {
                        island.paint(&mini, &app, smoke)
                    }
                }
                "ready" if smoke => {
                    let _ = fs::write(app.dir.join("ready"), "OK");
                }
                _ => {}
            },
            _ => {}
        }
    })
}
