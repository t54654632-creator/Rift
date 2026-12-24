use super::*;
use std::ptr::{null, null_mut};
use tao::{platform::windows::WindowExtWindows, window::Window};
use windows_sys::Win32::{
    Foundation::{POINT, RECT, SIZE},
    Graphics::Gdi::*,
    UI::WindowsAndMessaging::*,
};
pub const WIDTH: i32 = 408;
pub const COMPACT: i32 = 68;
const FULL: i32 = 132;
const WHITE: u32 = 0xfaf9f8;
const GREY: u32 = 0xbcb2a6;
const MINT: u32 = 0xc9f335;
const BG: u32 = 0x171411;
const TRACK: u32 = 0x403a36;
const MULT: i32 = 2;
fn info(w: i32, h: i32) -> BITMAPINFO {
    let mut bmi = BITMAPINFO::default();
    bmi.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as _;
    bmi.bmiHeader.biWidth = w;
    bmi.bmiHeader.biHeight = -h;
    bmi.bmiHeader.biPlanes = 1;
    bmi.bmiHeader.biBitCount = 32;
    bmi
}
// A top-down 32-bit bitmap; never draw directly onto the desktop or a window DC.
struct Surface {
    dc: HDC,
    old: HGDIOBJ,
    bmp: HBITMAP,
    ptr: *mut u32,
    w: i32,
    h: i32,
    scale: f64,
}
impl Drop for Surface {
    fn drop(&mut self) {
        unsafe {
            SelectObject(self.dc, self.old);
            DeleteObject(self.bmp);
            DeleteDC(self.dc);
        }
    }
}
impl Surface {
    fn new(w: i32, h: i32, scale: f64) -> Option<Self> {
        unsafe {
            let dc = CreateCompatibleDC(null_mut());
            if dc.is_null() {
                return None;
            }
            let mut ptr = null_mut();
            let bmp = CreateDIBSection(dc, &info(w, h), DIB_RGB_COLORS, &mut ptr, null_mut(), 0);
            if bmp.is_null() {
                DeleteDC(dc);
                return None;
            }
            let old = SelectObject(dc, bmp);
            SetBkMode(dc, TRANSPARENT as _);
            Some(Self {
                dc,
                old,
                bmp,
                ptr: ptr.cast(),
                w,
                h,
                scale,
            })
        }
    }
    fn pixels(&mut self) -> &mut [u32] {
        unsafe {
            GdiFlush();
            std::slice::from_raw_parts_mut(self.ptr, (self.w * self.h) as usize)
        }
    }
    fn px(&self, n: i32) -> i32 {
        (n as f64 * self.scale).round() as i32
    }
    fn fill(&self, x: i32, y: i32, w: i32, h: i32, r: i32, c: u32) {
        if w <= 0 || h <= 0 {
            return;
        }
        unsafe {
            let b = CreateSolidBrush(c);
            let prev = SelectObject(self.dc, b);
            let pen = SelectObject(self.dc, GetStockObject(NULL_PEN));
            RoundRect(
                self.dc,
                self.px(x),
                self.px(y),
                self.px(x + w) + 1,
                self.px(y + h) + 1,
                self.px(2 * r),
                self.px(2 * r),
            );
            SelectObject(self.dc, pen);
            SelectObject(self.dc, prev);
            DeleteObject(b);
        }
    }
    fn label(&self, area: [i32; 4], text: &str, size: i32, heavy: bool, color: u32) {
        let [l, t, r, b] = area.map(|n| self.px(n));
        let mut rect = RECT {
            left: l,
            top: t,
            right: r,
            bottom: b,
        };
        unsafe {
            let font = CreateFontW(
                -self.px(size),
                0,
                0,
                0,
                if heavy { 650 } else { 450 },
                0,
                0,
                0,
                1,
                0,
                0,
                4,
                0,
                windows_sys::w!("Segoe UI"),
            );
            let old = SelectObject(self.dc, font);
            SetTextColor(self.dc, color);
            let wide: Vec<_> = text.encode_utf16().collect();
            DrawTextW(
                self.dc,
                wide.as_ptr(),
                wide.len() as i32,
                &mut rect,
                DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX | DT_VCENTER,
            );
            SelectObject(self.dc, old);
            DeleteObject(font);
        }
    }
    fn path(&self, xy: &[(i32, i32)], color: u32, filled: bool) {
        let pts = xy
            .iter()
            .map(|(x, y)| POINT {
                x: self.px(*x),
                y: self.px(*y),
            })
            .collect::<Vec<_>>();
        unsafe {
            let brush = CreateSolidBrush(color);
            let old = SelectObject(self.dc, brush);
            let pen = CreatePen(PS_SOLID, if filled { 1 } else { self.px(2) }, color);
            let oldpen = SelectObject(self.dc, pen);
            if filled {
                Polygon(self.dc, pts.as_ptr(), pts.len() as i32);
            } else {
                Polyline(self.dc, pts.as_ptr(), pts.len() as i32);
            }
            SelectObject(self.dc, oldpen);
            SelectObject(self.dc, old);
            DeleteObject(pen);
            DeleteObject(brush);
        }
    }
    fn cover(&self, data: &[u32]) {
        self.fill(12, 12, 44, 44, 12, 0x35312b);
        if data.len() == 64 * 64 {
            unsafe {
                let clip = CreateRoundRectRgn(
                    self.px(12),
                    self.px(12),
                    self.px(56) + 1,
                    self.px(56) + 1,
                    self.px(24),
                    self.px(24),
                );
                SelectClipRgn(self.dc, clip);
                StretchDIBits(
                    self.dc,
                    self.px(12),
                    self.px(12),
                    self.px(44),
                    self.px(44),
                    0,
                    0,
                    64,
                    64,
                    data.as_ptr().cast(),
                    &info(64, 64),
                    DIB_RGB_COLORS,
                    SRCCOPY,
                );
                SelectClipRgn(self.dc, null_mut());
                DeleteObject(clip);
            }
        } else {
            for (i, h) in [9, 20, 27, 17, 10].iter().enumerate() {
                self.fill(22 + 5 * i as i32, 34 - h / 2, 4, *h, 2, MINT);
            }
        }
    }
    fn content(&self, st: &V, art: &[u32], expanded: bool) {
        let active = st["playing"] == true;
        let liked = st["liked"] == true;
        let pos = st["current_time"].as_f64().unwrap_or_default();
        let duration = st["duration"].as_f64().unwrap_or_default();
        let fraction = (pos / duration.max(1.)).clamp(0., 1.);
        self.fill(0, 0, WIDTH, FULL, 0, BG);
        self.cover(art);
        let title = s(st, "title");
        self.label(
            [68, 10, 212, 34],
            if title.is_empty() { "Rift" } else { title },
            15,
            true,
            WHITE,
        );
        self.label([68, 33, 212, 54], s(st, "artist"), 12, false, GREY);
        let heart = [
            (231, 41),
            (224, 34),
            (223, 30),
            (225, 27),
            (229, 27),
            (231, 29),
            (233, 27),
            (237, 27),
            (239, 30),
            (238, 34),
            (231, 41),
        ];
        self.path(&heart, if liked { MINT } else { GREY }, liked);
        for (x, d) in [(266, -1), (342, 1)] {
            self.path(
                &[(x - 5 * d, 27), (x + 5 * d, 34), (x - 5 * d, 41)],
                WHITE,
                true,
            );
            self.fill(x + 6 * d - 1, 27, 2, 14, 1, WHITE);
        }
        self.fill(286, 16, 36, 36, 18, WHITE);
        if active {
            for x in [298, 306] {
                self.fill(x, 27, 4, 14, 1, BG)
            }
        } else {
            self.path(&[(300, 26), (312, 34), (300, 42)], BG, true)
        }
        let d = if expanded { -1 } else { 1 };
        self.path(
            &[(365, 34 - 2 * d), (370, 34 + 3 * d), (375, 34 - 2 * d)],
            GREY,
            false,
        );
        self.path(&[(387, 30), (395, 38)], GREY, false);
        self.path(&[(387, 38), (395, 30)], GREY, false);
        if expanded {
            let time = |v: f64| format!("{}:{:02}", v as u64 / 60, v as u64 % 60);
            self.label([18, 64, 57, 84], &time(pos), 12, false, GREY);
            self.label([356, 64, 400, 84], &time(duration), 12, false, GREY);
            self.bar(60, 74, 286, fraction, MINT);
            let v = if st["muted"] == true {
                0.
            } else {
                st["volume"].as_f64().unwrap_or(1.).clamp(0., 1.)
            };
            self.path(
                &[
                    (23, 104),
                    (28, 104),
                    (34, 99),
                    (34, 115),
                    (28, 110),
                    (23, 110),
                ],
                GREY,
                true,
            );
            if v > 0. {
                self.path(&[(38, 103), (40, 107), (38, 111)], GREY, false)
            } else {
                self.path(&[(38, 104), (44, 110)], GREY, false);
                self.path(&[(44, 104), (38, 110)], GREY, false)
            }
            self.bar(60, 107, 286, v, WHITE);
            self.label(
                [356, 96, 400, 118],
                &format!("{:.0}%", v * 100.),
                12,
                false,
                GREY,
            );
        } else {
            self.fill(68, 58, 279, 2, 1, TRACK);
            self.fill(68, 58, (279. * fraction) as i32, 2, 1, MINT);
        }
    }
    fn bar(&self, x: i32, y: i32, w: i32, v: f64, color: u32) {
        let done = (w as f64 * v).round() as i32;
        self.fill(x, y - 2, w, 4, 2, TRACK);
        self.fill(x, y - 2, done, 4, 2, color);
        self.fill(x + done - 4, y - 4, 9, 9, 5, color);
    }
    fn dump(&mut self, path: &Path) {
        let mut b = vec![0u8; 54];
        b[..2].copy_from_slice(b"BM");
        for (i, n) in [
            (2, 54 + self.w * self.h * 4),
            (10, 54),
            (14, 40),
            (18, self.w),
            (22, -self.h),
            (26, 32 * 65536 + 1),
        ] {
            b[i..i + 4].copy_from_slice(&n.to_le_bytes())
        }
        for p in self.pixels() {
            b.extend(p.to_le_bytes())
        }
        let _ = fs::write(path, b);
    }
}
fn render(st: &V, art: &[u32], expanded: bool, scale: f64) -> Option<Surface> {
    let w = (WIDTH as f64 * scale).round() as i32;
    let h = (if expanded { FULL } else { COMPACT } as f64 * scale).round() as i32;
    let mut src = Surface::new(w * MULT, h * MULT, scale * MULT as f64)?;
    src.content(st, art, expanded);
    let mut dst = Surface::new(w, h, scale)?;
    let pixels = src.pixels();
    let out = dst.pixels();
    let r = if expanded { 28. * scale } else { h as f64 / 2. };
    for y in 0..h {
        for x in 0..w {
            let i = ((y * 2) * (w * 2) + x * 2) as usize;
            let j = i + (2 * w) as usize;
            let dx = (r - (x.min(w - 1 - x) as f64 + 0.5)).max(0.);
            let dy = (r - (y.min(h - 1 - y) as f64 + 0.5)).max(0.);
            let alpha = ((r + 0.5 - (dx * dx + dy * dy).sqrt()).clamp(0., 1.) * 255.) as u32;
            let channel = |n: u32| {
                [i, i + 1, j, j + 1]
                    .iter()
                    .map(|k| (pixels[*k] >> n) & 255)
                    .sum::<u32>()
                    * alpha
                    / 1020
            };
            out[(y * w + x) as usize] =
                (alpha << 24) | (channel(16) << 16) | (channel(8) << 8) | channel(0);
        }
    }
    Some(dst)
}
pub fn hide(w: &Window) {
    unsafe {
        ShowWindow(w.hwnd() as _, SW_HIDE);
    }
}
fn setup(w: &Window) {
    let hwnd = w.hwnd() as _;
    unsafe {
        let style = GetWindowLongPtrW(hwnd, GWL_STYLE) as u32;
        SetWindowLongPtrW(
            hwnd,
            GWL_STYLE,
            ((style & !(WS_CAPTION | WS_THICKFRAME | WS_BORDER | WS_DLGFRAME)) | WS_POPUP) as isize,
        );
        let ext = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
        SetWindowLongPtrW(
            hwnd,
            GWL_EXSTYLE,
            ext | WS_EX_LAYERED as isize | WS_EX_TOOLWINDOW as isize,
        );
        SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        );
    }
}
#[derive(Default)]
pub struct Island {
    pub expanded: bool,
    pub cursor: (f64, f64),
    pub dragging: Option<&'static str>,
    cover_id: String,
    cover: Vec<u32>,
}
impl Island {
    pub fn artwork(&mut self, msg: &str) {
        let Some((id, rgb)) = msg.split_once('|') else {
            return;
        };
        if rgb.len() != 64 * 64 * 6 || !rgb.is_ascii() {
            return;
        }
        let pixels: Result<Vec<u32>, _> = rgb
            .as_bytes()
            .as_chunks::<6>()
            .0
            .iter()
            .map(|p| u32::from_str_radix(std::str::from_utf8(p).unwrap(), 16))
            .collect();
        if let Ok(p) = pixels {
            self.cover_id = id.into();
            self.cover = p
        }
    }
    // Tao set_visible rewrites GWL_EXSTYLE, removing WS_EX_LAYERED. Present
    // the first frame while hidden, then reveal it without stealing focus.
    pub fn show(&self, w: &Window, a: &App, smoke: bool) -> bool {
        setup(w);
        if !self.present(w, a, smoke) {
            hide(w);
            return false;
        }
        if !smoke {
            unsafe {
                ShowWindow(w.hwnd() as _, SW_SHOWNOACTIVATE);
            }
        }
        true
    }
    pub fn paint(&self, w: &Window, a: &App, smoke: bool) {
        if !self.present(w, a, smoke) {
            setup(w);
            self.present(w, a, smoke);
        }
    }
    fn present(&self, w: &Window, a: &App, smoke: bool) -> bool {
        let st = a.state.lock().unwrap().clone();
        let art = if self.cover_id == s(&st, "id") {
            &self.cover[..]
        } else {
            &[]
        };
        if let Some(frame) = render(&st, art, self.expanded, w.scale_factor().clamp(0.75, 4.)) {
            let blend = BLENDFUNCTION {
                BlendOp: 0,
                BlendFlags: 0,
                SourceConstantAlpha: 255,
                AlphaFormat: 1,
            };
            let size = SIZE {
                cx: frame.w,
                cy: frame.h,
            };
            let origin = POINT { x: 0, y: 0 };
            let ok = unsafe {
                UpdateLayeredWindow(
                    w.hwnd() as _,
                    null_mut(),
                    null(),
                    &size,
                    frame.dc,
                    &origin,
                    0,
                    &blend,
                    ULW_ALPHA,
                )
            };
            if smoke && ok != 0 {
                for (expanded, name) in [(true, "island.bmp"), (false, "compact.bmp")] {
                    if let Some(mut f) = render(&st, art, expanded, 1.) {
                        f.dump(&a.dir.join(name))
                    }
                }
            }
            return ok != 0;
        }
        false
    }
    pub fn hit(&self) -> &'static str {
        let (x, y) = self.cursor;
        if self.expanded && y >= 61. {
            if y < 91. {
                "seek"
            } else if x < 54. {
                "mute"
            } else {
                "volume"
            }
        } else if !self.expanded && y >= 52. && (64.0..351.0).contains(&x) {
            "seek"
        } else if x < 216. {
            "drag"
        } else if x < 248. {
            "like"
        } else if x < 284. {
            "prev"
        } else if x < 324. {
            "toggle"
        } else if x < 358. {
            "next"
        } else if x < 382. {
            "expand"
        } else {
            "hide"
        }
    }
    pub fn command(&self, a: &App, cmd: &str) {
        let pos = if self.expanded {
            (self.cursor.0 - 60.) / 286.
        } else {
            (self.cursor.0 - 68.) / 279.
        }
        .clamp(0., 1.);
        let payload = match cmd {
            "seek" => {
                json!({"cmd":"seek","value":pos*a.state.lock().unwrap()["duration"].as_f64().unwrap_or_default()})
            }
            "volume" => json!({"cmd":"volume","value":pos}),
            _ => json!({"cmd":cmd}),
        };
        let mut queue = a.commands.lock().unwrap();
        if matches!(cmd, "seek" | "volume") {
            queue.retain(|v| s(v, "cmd") != cmd)
        }
        queue.push(payload);
        a.queued.notify_one();
    }
}
