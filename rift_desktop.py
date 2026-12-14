#!/usr/bin/env python3
"""
Rift v8.0 Desktop — Строго типизированный 64-bit Win32 Островок (без серых рамок, без обрезания звука на 125%/150% DPI, без съезжания).
"""

import ctypes
import gc
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

import config
from logger import get_logger, setup_logging
import rift

setup_logging()
log = get_logger("desktop")

# Обходим системный HTTP-прокси (Happ / VPN) для локальных обращений к 127.0.0.1!
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_shutdown_started = threading.Event()


def graceful_shutdown(window=None, island=None) -> None:
    """Штатное завершение: Discord RPC + остановка воркеров + SQLite WAL checkpoint + watchdog 3с."""
    if _shutdown_started.is_set():
        return
    _shutdown_started.set()
    log.info("Запуск штатного завершения Rift Desktop...")

    def _watchdog() -> None:
        time.sleep(3.0)
        log.warning("Таймаут штатного завершения (3с) — аварийный os._exit(0).")
        os._exit(0)

    threading.Thread(target=_watchdog, name="rift-shutdown-watchdog", daemon=True).start()

    try:
        rift.shutdown_backend()
    except Exception:
        log.exception("Ошибка при остановке бэкенда в graceful_shutdown")

    for label, win in (("island", island), ("main", window)):
        if win is not None:
            try:
                win.destroy()
            except Exception as exc:
                log.debug("Закрытие окна %s: %s", label, exc)

    log.info("Штатное завершение Rift Desktop завершено.")
    os._exit(0)

HWND_TOPMOST = ctypes.c_void_p(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_BORDER = 0x00800000
WS_DLGFRAME = 0x00400000
WS_POPUP = 0x80000000
WS_CLIPCHILDREN = 0x02000000

WS_EX_DLGMODALFRAME = 0x00000001
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_WINDOWEDGE = 0x00000100
WS_EX_CLIENTEDGE = 0x00000200
WS_EX_STATICEDGE = 0x00020000
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
VK_LBUTTON = 0x01
GA_ROOT = 2

DWMWA_NCRENDERING_POLICY = 2
DWMNCRP_DISABLED = 1
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_COLOR_NONE = 0xFFFFFFFE

def _trim_win32_working_set(include_children: bool = False) -> None:
    """Мягко сжимает Working Set (ОЗУ) процесса Rift.exe и (при сворачивании) дочерних WebView2."""
    try:
        if hasattr(rift, "trim_backend_memory"):
            rift.trim_backend_memory(aggressive=include_children)
        else:
            gc.collect()
    except Exception:
        pass
    if sys.platform != "win32":
        return
    def _empty_ws(proc_handle) -> None:
        k32 = ctypes.windll.kernel32
        ok = False
        try:
            k32.K32EmptyWorkingSet.argtypes = [ctypes.c_void_p]
            k32.K32EmptyWorkingSet.restype = ctypes.c_bool
            ok = bool(k32.K32EmptyWorkingSet(proc_handle))
        except Exception:
            ok = False
        if not ok:
            try:
                k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
                k32.SetProcessWorkingSetSize.restype = ctypes.c_bool
                neg1 = ctypes.c_size_t(-1).value
                k32.SetProcessWorkingSetSize(proc_handle, neg1, neg1)
            except Exception:
                pass

    try:
        k32 = ctypes.windll.kernel32
        _empty_ws(k32.GetCurrentProcess())
    except Exception:
        pass

    if not include_children:
        return
    # При сворачивании окна также мягко урезаем idle-память дочерних процессов msedgewebview2.exe
    try:
        import ctypes.wintypes as wt

        TH32CS_SNAPPROCESS = 0x00000002
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wt.DWORD),
                ("cntUsage", wt.DWORD),
                ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", wt.LONG),
                ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260),
            ]

        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == ctypes.c_void_p(-1).value:
            return
        try:
            my_pid = os.getpid()
            entries = []
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    entries.append((int(pe.th32ProcessID), int(pe.th32ParentProcessID), pe.szExeFile.lower()))
                    if not k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
            # Ищем дерево потомков текущего Rift.exe (обычно msedgewebview2.exe)
            desc = {my_pid}
            changed = True
            while changed:
                changed = False
                for pid, ppid, _name in entries:
                    if ppid in desc and pid not in desc:
                        desc.add(pid)
                        changed = True
            desc.discard(my_pid)
            neg1 = ctypes.c_size_t(-1).value
            for pid in desc:
                h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if h:
                    try:
                        _empty_ws(h)
                    finally:
                        k32.CloseHandle(h)
        finally:
            k32.CloseHandle(snap)
    except Exception as _exc:
        log.debug("Child working set trim skipped: %s", _exc)


def _start_periodic_ram_trimmer() -> None:
    def _loop():
        while not _shutdown_started.is_set():
            _shutdown_started.wait(180.0)
            if _shutdown_started.is_set():
                break
            # Чистим только просроченные кэши Python (не трогаем Working Set активного WebView2,
            # чтобы Windows не гоняла CPU на hard page faults; полное сжатие делается при сворачивании окна!)
            try:
                if hasattr(rift, "trim_backend_memory"):
                    rift.trim_backend_memory(aggressive=False)
            except Exception:
                pass
    threading.Thread(target=_loop, name="rift-ram-trimmer", daemon=True).start()


def _configure_webview2_low_ram_env() -> None:
    """Настраивает аргументы Chromium WebView2 для экономного расхода ОЗУ (1 общий renderer, лимит V8, без лишних сервисов Edge)."""
    if sys.platform != "win32":
        return
    flags = [
        "--process-per-site",
        "--renderer-process-limit=1",
        "--js-flags=--max-old-space-size=192",
        "--disk-cache-size=20971520",
        "--media-cache-size=12582912",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-domain-reliability",
        "--disable-sync",
        "--disable-extensions",
        "--disable-speech-api",
        "--disable-breakpad",
        "--metrics-recording-only",
        "--no-first-run",
        "--disable-features=msEdgeTranslate,msSmartScreenProtection,msEdgeCollections,InterestFeedContentSuggestions,OptimizationHints,MediaRouter,Translate",
    ]
    existing = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
    if existing:
        merged = existing
        for fl in flags:
            if fl.split("=")[0] not in merged:
                merged += " " + fl
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = merged
    else:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join(flags)


ISLAND_POS_FILE = config.ISLAND_POS_FILE


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# Строгие 64-битные Win32 прототипы — исключают усечение HRGN/HWND и OverflowError на WS_POPUP (0x80000000)!
_W32_READY = False
_u32 = None
_g32 = None
_dwm = None


def _ensure_win32() -> bool:
    global _W32_READY, _u32, _g32, _dwm
    if sys.platform != "win32":
        return False
    if _W32_READY:
        return True
    try:
        _u32 = ctypes.WinDLL("user32", use_last_error=True)
        _g32 = ctypes.WinDLL("gdi32", use_last_error=True)
        _dwm = ctypes.WinDLL("dwmapi", use_last_error=True)

        _u32.GetSystemMetrics.argtypes = [ctypes.c_int]
        _u32.GetSystemMetrics.restype = ctypes.c_int

        _u32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        _u32.FindWindowW.restype = ctypes.c_void_p

        _u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        _u32.GetAncestor.restype = ctypes.c_void_p

        _u32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _u32.GetWindowLongW.restype = ctypes.c_uint32

        _u32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32]
        _u32.SetWindowLongW.restype = ctypes.c_uint32

        _u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
        _u32.GetWindowRect.restype = ctypes.c_int

        _u32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint32,
        ]
        _u32.SetWindowPos.restype = ctypes.c_int

        _u32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        _u32.SetWindowRgn.restype = ctypes.c_int

        _u32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        _u32.GetCursorPos.restype = ctypes.c_int

        _u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        _u32.GetAsyncKeyState.restype = ctypes.c_short

        if hasattr(_u32, "GetDpiForWindow"):
            _u32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
            _u32.GetDpiForWindow.restype = ctypes.c_uint32
        if hasattr(_u32, "GetDpiForSystem"):
            _u32.GetDpiForSystem.argtypes = []
            _u32.GetDpiForSystem.restype = ctypes.c_uint32

        _g32.CreateRoundRectRgn.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int,
        ]
        _g32.CreateRoundRectRgn.restype = ctypes.c_void_p

        _dwm.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32
        ]
        _dwm.DwmSetWindowAttribute.restype = ctypes.c_long

        _W32_READY = True
        return True
    except Exception:
        return False


def get_system_dpi_scale() -> float:
    if _ensure_win32() and hasattr(_u32, "GetDpiForSystem"):
        try:
            dpi = int(_u32.GetDpiForSystem())
            if dpi >= 96:
                return dpi / 96.0
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
    return 1.0


def get_window_dpi_scale(hwnd: int) -> float:
    if _ensure_win32() and hwnd and hasattr(_u32, "GetDpiForWindow"):
        try:
            dpi = int(_u32.GetDpiForWindow(ctypes.c_void_p(hwnd)))
            if dpi >= 96:
                return dpi / 96.0
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
    return get_system_dpi_scale()


def get_screen_size() -> tuple[int, int]:
    if _ensure_win32():
        try:
            return int(_u32.GetSystemMetrics(0)), int(_u32.GetSystemMetrics(1))
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
    return 1920, 1080


def load_saved_island_pos(default_phys_w: int) -> tuple[int, int]:
    sw, sh = get_screen_size()
    def_x = max(0, (sw - default_phys_w) // 2)
    def_y = 16
    try:
        if os.path.exists(ISLAND_POS_FILE):
            with open(ISLAND_POS_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            x = int(d.get("x", def_x))
            y = int(d.get("y", def_y))
            x = max(0, min(sw - 120, x))
            y = max(0, min(sh - 60, y))
            return x, y
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    return def_x, def_y


def save_island_pos(x: int, y: int) -> None:
    try:
        config.atomic_write_json(ISLAND_POS_FILE, {"x": int(x), "y": int(y)})
    except Exception as exc:
        log.warning("Не удалось сохранить позицию Островка: %s", exc)


def get_window_physical_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not _ensure_win32() or not hwnd:
        return None
    rc = _RECT()
    if _u32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rc)):
        return int(rc.left), int(rc.top), int(rc.right - rc.left), int(rc.bottom - rc.top)
    return None


def _apply_win32_island_chrome(hwnd: int, radius_dip: int = 30, scale_override: float | None = None) -> None:
    """
    Чистая 64-битная настройка Островка:
    1) Вычищает WS_BORDER/THICKFRAME/CAPTION и 3D-edge стили (без OverflowError на WS_POPUP!).
    2) Отключает DWM non-client border/shadow (DWMNCRP_DISABLED) — никаких серых квадратных углов!
    3) Ставит WS_EX_TOPMOST + WS_EX_TOOLWINDOW + WS_EX_NOACTIVATE — поверх всего, не выделяется, не открывает Rift.
    4) Вырезает точную скруглённую капсулу через 64-bit HRGN CreateRoundRectRgn (DPI-safe).
    """
    if not _ensure_win32() or not hwnd:
        return
    try:
        root_h = _u32.GetAncestor(ctypes.c_void_p(hwnd), GA_ROOT)
        h = int(root_h) if root_h else int(hwnd)
        hp = ctypes.c_void_p(h)

        # 1. Чистый WS_POPUP без каких-либо системных рамок
        style = int(_u32.GetWindowLongW(hp, GWL_STYLE))
        clean_style = ((style & ~(WS_CAPTION | WS_THICKFRAME | WS_BORDER | WS_DLGFRAME)) | WS_POPUP | WS_CLIPCHILDREN) & 0xFFFFFFFF
        if clean_style != style:
            _u32.SetWindowLongW(hp, GWL_STYLE, clean_style)

        # 2. TOPMOST + скрыт из панели задач + не активируется при клике
        ex = int(_u32.GetWindowLongW(hp, GWL_EXSTYLE))
        strip_ex = WS_EX_APPWINDOW | WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE | WS_EX_STATICEDGE | WS_EX_DLGMODALFRAME
        new_ex = ((ex & ~strip_ex) | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE) & 0xFFFFFFFF
        if new_ex != ex:
            _u32.SetWindowLongW(hp, GWL_EXSTYLE, new_ex)

        # 3. Полностью отключаем DWM-рамку/тень вокруг прямоугольника
        nc_disabled = ctypes.c_int(DWMNCRP_DISABLED)
        no_border = ctypes.c_uint32(DWMWA_COLOR_NONE)
        no_round = ctypes.c_int(1)
        for attr, val in (
            (DWMWA_NCRENDERING_POLICY, nc_disabled),
            (DWMWA_BORDER_COLOR, no_border),
            (DWMWA_WINDOW_CORNER_PREFERENCE, no_round),
        ):
            try:
                _dwm.DwmSetWindowAttribute(hp, attr, ctypes.byref(val), ctypes.sizeof(val))
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

        # 4. Точный 64-bit HRGN контур в физических пикселях
        rect = get_window_physical_rect(h)
        if rect:
            _, _, phys_w, phys_h = rect
            scale = scale_override if (scale_override and scale_override >= 1.0) else get_window_dpi_scale(h)
            rad = int(round(radius_dip * scale))
            rgn = _g32.CreateRoundRectRgn(0, 0, phys_w, phys_h, rad * 2, rad * 2)
            if rgn:
                _u32.SetWindowRgn(hp, ctypes.c_void_p(rgn), 1)

        # 5. Закрепляем строго поверх всех окон без активации
        _u32.SetWindowPos(
            hp,
            HWND_TOPMOST,
            0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except Exception as exc:
        log.warning("Island chrome error: %s", exc)


def _reinforce_topmost(hwnd: int) -> None:
    if not _ensure_win32() or not hwnd:
        return
    try:
        _u32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            HWND_TOPMOST,
            0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)


def _find_icon_path() -> str:
    candidates = [
        os.path.join(rift.BASE_DIR, "rift_icon.ico"),
        os.path.join(rift.BASE_DIR, "_internal", "rift_icon.ico"),
    ]
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, "rift_icon.ico"))
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return ""


def _set_win32_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Rift.Music.Desktop")
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)


def _apply_win32_window_icon(hwnd: int) -> None:
    if not _ensure_win32() or not hwnd:
        return
    ico = _find_icon_path()
    if not ico:
        return
    try:
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        _u32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        _u32.LoadImageW.restype = ctypes.c_void_p
        _u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        _u32.SendMessageW.restype = ctypes.c_void_p
        h_small = _u32.LoadImageW(None, ico, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        h_big = _u32.LoadImageW(None, ico, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        hp = ctypes.c_void_p(hwnd)
        if h_small:
            _u32.SendMessageW(hp, WM_SETICON, ctypes.c_void_p(0), ctypes.c_void_p(h_small))
        if h_big:
            _u32.SendMessageW(hp, WM_SETICON, ctypes.c_void_p(1), ctypes.c_void_p(h_big))
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)


def _apply_win32_window_polish(hwnd: int, theme: str = "oled") -> bool:
    if not _ensure_win32() or not hwnd:
        return False
    try:
        hp = ctypes.c_void_p(hwnd)
        is_light = theme == "light"
        dark_val = ctypes.c_int(0 if is_light else 1)

        for attr in (20, 19):
            try:
                _dwm.DwmSetWindowAttribute(hp, attr, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

        round_pref = ctypes.c_int(2)
        try:
            _dwm.DwmSetWindowAttribute(hp, 33, ctypes.byref(round_pref), ctypes.sizeof(round_pref))
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)

        caption_colors = {
            "oled": 0x00000000,
            "dark": 0x00070505,
            "midnight": 0x00140B07,
            "light": 0x00F9F5F3,
        }
        border_colors = {
            "oled": 0x00484210,
            "dark": 0x001E1B1B,
            "midnight": 0x00442B16,
            "light": 0x00DCE2EA,
        }
        text_color = ctypes.c_uint32(0x002A170F if is_light else 0x00FAF7F5)
        cap_color = ctypes.c_uint32(caption_colors.get(theme, 0x00000000))
        brd_color = ctypes.c_uint32(border_colors.get(theme, 0x00484210))

        for attr, val in ((35, cap_color), (34, brd_color), (36, text_color)):
            try:
                _dwm.DwmSetWindowAttribute(hp, attr, ctypes.byref(val), ctypes.sizeof(val))
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

        _apply_win32_window_icon(hwnd)
        _u32.SetWindowPos(
            hp, None, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False


def find_hwnd_by_title(target_title: str = "Rift") -> int:
    if not _ensure_win32():
        return 0
    try:
        hwnd = _u32.FindWindowW(None, target_title)
        if hwnd:
            return int(hwnd)
        found_hwnd = ctypes.c_void_p(0)

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_cb(h, _lparam):
            if not ctypes.windll.user32.IsWindowVisible(h):
                return True
            buf = ctypes.create_unicode_buffer(256)
            ctypes.windll.user32.GetWindowTextW(h, buf, 256)
            title = buf.value or ""
            if title == target_title or (target_title == "Rift" and title.startswith("Rift —")):
                found_hwnd.value = h
                return False
            return True

        ctypes.windll.user32.EnumWindows(_enum_cb, 0)
        return int(found_hwnd.value or 0)
    except Exception:
        return 0


def get_webview_hwnd(window, title_fallback: str = "Rift") -> int:
    # Сначала ищем по точному заголовку (потокобезопасно на WinForms!), затем пробуем .native.Handle
    h = find_hwnd_by_title(title_fallback)
    if h:
        return h
    try:
        native = getattr(window, "native", None)
        if native is not None and hasattr(native, "Handle"):
            return int(native.Handle.ToInt64())
    except Exception as _exc:
        log.debug("Игнорируемое исключение: %s", _exc)
    return 0


def apply_window_polish_async(window=None, theme: str = "oled", retries: int = 25) -> None:
    if sys.platform != "win32":
        return

    def _worker():
        for _ in range(retries):
            hwnd = get_webview_hwnd(window, "Rift") if window is not None else find_hwnd_by_title("Rift")
            if hwnd:
                _apply_win32_window_polish(hwnd, theme)
                time.sleep(0.35)
                _apply_win32_window_polish(hwnd, theme)
                return
            time.sleep(0.15)

    threading.Thread(target=_worker, daemon=True).start()


APP_VERSION = config.APP_VERSION


def is_rift_alive(port: int, expected_version: str | None = APP_VERSION) -> bool:
    try:
        with _LOCAL_OPENER.open(f"http://127.0.0.1:{port}/api/health", timeout=0.8) as resp:
            if resp.status != 200:
                return False
            if not expected_version:
                return True
            data = json.loads(resp.read().decode("utf-8"))
            return str(data.get("version") or "") == expected_version
    except Exception:
        return False


def find_port(preferred: int = 8000) -> tuple[int, bool]:
    if is_rift_alive(preferred):
        return preferred, True
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port, False
            except OSError:
                if is_rift_alive(port):
                    return port, True
    return preferred, False


def wait_for_server(port: int, timeout: float = 12.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_rift_alive(port):
            return True
        time.sleep(0.15)
    return False



_DOTNET_REMOTE_CFG_XML = """<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true"/>
  </runtime>
</configuration>
"""


def _unblock_zone_identifiers() -> int:
    """Снимает Windows Mark of the Web (:Zone.Identifier) с распакованных DLL/EXE,
    чтобы .NET Framework (pythonnet / pywebview) не блокировал загрузку на чужих ПК."""
    if sys.platform != "win32":
        return 0
    roots: list[str] = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        roots.append(exe_dir)
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass and os.path.abspath(meipass) != os.path.abspath(exe_dir):
            roots.append(meipass)
    else:
        roots.append(os.path.dirname(os.path.abspath(__file__)))

    removed = 0
    seen_dirs: set[str] = set()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        norm = os.path.abspath(root).lower()
        if norm in seen_dirs:
            continue
        seen_dirs.add(norm)
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                if not fn.lower().endswith((".dll", ".pyd", ".exe", ".config")):
                    continue
                ads_path = os.path.join(dirpath, fn) + ":Zone.Identifier"
                try:
                    if os.path.exists(ads_path):
                        os.remove(ads_path)
                        removed += 1
                except OSError:
                    pass
    if removed:
        log.info("Снята блокировка Windows (Zone.Identifier) с %d файлов.", removed)
    return removed


def _ensure_dotnet_remote_sources_config() -> str:
    """Гарантирует наличие Rift.exe.config с <loadFromRemoteSources enabled="true"/>."""
    if sys.platform != "win32":
        return ""
    cfg_candidates: list[str] = []
    if getattr(sys, "frozen", False):
        cfg_candidates.append(sys.executable + ".config")
    cfg_candidates.append(os.path.join(config.DATA_DIR, "Rift.exe.config"))
    for path in cfg_candidates:
        try:
            if os.path.exists(path):
                return path
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(_DOTNET_REMOTE_CFG_XML)
            return path
        except OSError:
            continue
    return ""


def _has_webview2_runtime() -> bool:
    """Проверяет, установлен ли Microsoft Edge WebView2 Runtime на ПК."""
    if sys.platform != "win32":
        return True
    try:
        import winreg

        guids = (
            "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",  # Stable WebView2 Runtime
            "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",  # Beta
            "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",  # Dev
            "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",  # Canary
        )
        for guid in guids:
            for hive, sub in (
                (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
                (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
                (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
            ):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        pv, _ = winreg.QueryValueEx(k, "pv")
                        if pv and str(pv) != "0.0.0.0":
                            return True
                except OSError:
                    continue
    except Exception as exc:
        log.debug("Проверка реестра WebView2: %s", exc)

    # Запасная проверка по типовым папкам установки WebView2
    for base_dir in (
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("ProgramFiles", ""),
        os.environ.get("LOCALAPPDATA", ""),
    ):
        if not base_dir:
            continue
        wv_dir = os.path.join(base_dir, "Microsoft", "EdgeWebView", "Application")
        if os.path.isdir(wv_dir):
            return True
    return False


def _show_desktop_warning_box(title: str, text: str) -> None:
    if sys.platform != "win32":
        return
    try:
        MB_OK = 0x00000000
        MB_ICONWARNING = 0x00000030
        MB_SETFOREGROUND = 0x00010000
        ctypes.windll.user32.MessageBoxW(None, text, title, MB_OK | MB_ICONWARNING | MB_SETFOREGROUND)
    except Exception:
        pass


def launch_browser_app_window(url: str) -> bool:
    """Открывает Rift в изолированном окне приложения (без вкладок и адресной строки) через Edge/Chrome/Yandex/Brave/Opera."""
    local_app = os.environ.get("LOCALAPPDATA") or ""
    prog_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
    prog_x86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"

    candidates = [
        shutil.which("msedge"),
        os.path.join(prog_x86, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(prog_files, "Microsoft", "Edge", "Application", "msedge.exe"),
        shutil.which("chrome"),
        os.path.join(prog_files, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(prog_x86, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(local_app, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(local_app, "Yandex", "YandexBrowser", "Application", "browser.exe"),
        os.path.join(prog_files, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
        os.path.join(local_app, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
        os.path.join(local_app, "Vivaldi", "Application", "vivaldi.exe"),
        os.path.join(local_app, "Programs", "Opera", "opera.exe"),
        os.path.join(local_app, "Programs", "Opera GX", "opera.exe"),
    ]

    profile_dir = os.path.join(config.DATA_DIR, "app_window_profile")
    try:
        os.makedirs(profile_dir, exist_ok=True)
    except OSError:
        profile_dir = ""

    for exe in candidates:
        if exe and os.path.exists(exe):
            cmd = [
                exe,
                f"--app={url}",
                "--new-window",
                "--window-size=1360,860",
                "--force-dark-mode",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            if profile_dir:
                cmd.append(f"--user-data-dir={profile_dir}")
            try:
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                log.info("Открыто резервное окно приложения через %s", exe)
                return True
            except Exception as exc:
                log.debug("Не удалось запустить %s: %s", exe, exc)
                continue
    return False


class DesktopWindowAPI:
    def __init__(self):
        self._window = None
        self._island = None
        self._maximized = False

    def bind(self, window, island=None):
        self._window = window
        self._island = island

    def minimize(self):
        if self._window is not None:
            try:
                self._window.minimize()
                threading.Thread(
                    target=lambda: (time.sleep(0.35), _trim_win32_working_set(include_children=True)),
                    daemon=True,
                ).start()
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

    def maximize(self):
        if self._window is None:
            return
        try:
            if self._maximized:
                prev = getattr(self, "_prev_geom", None)
                if prev:
                    x, y, w, h = prev
                    self._window.move(x, y)
                    self._window.resize(w, h)
                else:
                    self._window.restore()
                self._maximized = False
                return

            if sys.platform == "win32":
                rc = _RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):
                    try:
                        self._prev_geom = (
                            int(self._window.x),
                            int(self._window.y),
                            int(self._window.width),
                            int(self._window.height),
                        )
                    except Exception:
                        self._prev_geom = (120, 60, 1380, 870)
                    self._window.move(int(rc.left), int(rc.top))
                    self._window.resize(int(rc.right - rc.left), int(rc.bottom - rc.top))
                    self._maximized = True
                    return

            self._window.maximize()
            self._maximized = True
        except Exception:
            try:
                self._window.toggle_fullscreen()
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)

    def close(self):
        graceful_shutdown(window=self._window, island=self._island)


class PyWebViewIslandAPI:
    """
    DPI-aware Островок v6.9:
    - JS передаёт точные CSS-размеры и devicePixelRatio -> окно физически подгоняется
      под 100%/125%/150%/200% масштаб Windows, поэтому ползунок звука ВСЕГДА виден целиком!
    - 64-битный Win32 CreateRoundRectRgn + DWMNCRP_DISABLED полностью убирает серые края.
    """

    CSS_FULL_W, CSS_FULL_H = 356, 148
    CSS_COMP_W, CSS_COMP_H = 288, 52

    def __init__(self, start_x: int, start_y: int):
        self._window = None
        self._visible = True
        self._dragging = False
        self._x = start_x
        self._y = start_y
        self._cur_rad = 30
        self._cur_dpr = get_system_dpi_scale()

    def bind(self, window):
        self._window = window

    def _hwnd(self) -> int:
        return get_webview_hwnd(self._window, "Rift Island")

    def _apply_shape_now(self):
        hwnd = self._hwnd()
        if hwnd:
            _apply_win32_island_chrome(hwnd, radius_dip=self._cur_rad, scale_override=self._cur_dpr)

    def sync_size(self, css_w: int, css_h: int, radius_dip: int = 30, dpr: float = 1.0):
        """Точно выставляет физические размеры окна под реальный devicePixelRatio WebView2 без смещения (x, y)."""
        self._cur_rad = int(radius_dip)
        scale = max(1.0, float(dpr or 1.0))
        self._cur_dpr = scale
        pw = int(round(css_w * scale))
        ph = int(round(css_h * scale))

        def _do():
            if not _ensure_win32():
                return
            for _ in range(15):
                hwnd = self._hwnd()
                if hwnd:
                    root_h = _u32.GetAncestor(ctypes.c_void_p(hwnd), GA_ROOT)
                    h = int(root_h) if root_h else int(hwnd)
                    rect = get_window_physical_rect(h)
                    cur_x = rect[0] if rect else self._x
                    cur_y = rect[1] if rect else self._y
                    _u32.SetWindowPos(
                        ctypes.c_void_p(h),
                        HWND_TOPMOST,
                        int(cur_x),
                        int(cur_y),
                        pw,
                        ph,
                        SWP_NOACTIVATE | SWP_FRAMECHANGED,
                    )
                    _apply_win32_island_chrome(h, radius_dip=self._cur_rad, scale_override=scale)
                    time.sleep(0.08)
                    _apply_win32_island_chrome(h, radius_dip=self._cur_rad, scale_override=scale)
                    return
                time.sleep(0.08)

        threading.Thread(target=_do, daemon=True).start()

    def init_shape_async(self):
        def _w():
            for _ in range(45):
                hwnd = self._hwnd()
                if hwnd:
                    _apply_win32_island_chrome(hwnd, radius_dip=self._cur_rad, scale_override=self._cur_dpr)
                    time.sleep(0.25)
                    _apply_win32_island_chrome(hwnd, radius_dip=self._cur_rad, scale_override=self._cur_dpr)
                    time.sleep(0.6)
                    _apply_win32_island_chrome(hwnd, radius_dip=self._cur_rad, scale_override=self._cur_dpr)
                    break
                time.sleep(0.12)

            while True:
                time.sleep(8.0)
                if self._visible and not self._dragging:
                    h = self._hwnd()
                    if h:
                        _reinforce_topmost(h)

        threading.Thread(target=_w, daemon=True).start()

    def start_drag(self):
        """Плавное перетаскивание в физических пикселях с 4px deadzone — клики не сдвигают островок."""
        if not _ensure_win32() or self._dragging:
            return
        hwnd = self._hwnd()
        if not hwnd:
            return
        root_h = _u32.GetAncestor(ctypes.c_void_p(hwnd), GA_ROOT)
        h = int(root_h) if root_h else int(hwnd)
        rect = get_window_physical_rect(h)
        if not rect:
            return
        self._dragging = True

        def _drag_loop():
            sw, sh = get_screen_size()
            pt0 = _POINT()
            _u32.GetCursorPos(ctypes.byref(pt0))
            wx0, wy0, ww, _ = rect
            last_x, last_y = wx0, wy0
            moved = False
            try:
                while _u32.GetAsyncKeyState(VK_LBUTTON) & 0x8000:
                    pt = _POINT()
                    _u32.GetCursorPos(ctypes.byref(pt))
                    dx = pt.x - pt0.x
                    dy = pt.y - pt0.y
                    if not moved and abs(dx) < 4 and abs(dy) < 4:
                        time.sleep(0.01)
                        continue
                    moved = True
                    nx = max(-ww + 60, min(sw - 60, wx0 + dx))
                    ny = max(0, min(sh - 40, wy0 + dy))
                    if nx != last_x or ny != last_y:
                        _u32.SetWindowPos(
                            ctypes.c_void_p(h),
                            HWND_TOPMOST,
                            int(nx),
                            int(ny),
                            0,
                            0,
                            SWP_NOSIZE | SWP_NOACTIVATE,
                        )
                        last_x, last_y = nx, ny
                    time.sleep(0.008)
                if moved:
                    self._x, self._y = last_x, last_y
                    save_island_pos(last_x, last_y)
            finally:
                self._dragging = False

        threading.Thread(target=_drag_loop, daemon=True).start()

    def expand(self):
        self.sync_size(self.CSS_FULL_W, self.CSS_FULL_H, 30, self._cur_dpr)

    def collapse(self):
        self.sync_size(self.CSS_COMP_W, self.CSS_COMP_H, 26, self._cur_dpr)

    def set_visible(self, action: str) -> bool:
        if self._window is None:
            return False
        if action == "toggle":
            target = not self._visible
        else:
            target = action == "show"
        try:
            if target:
                self._window.show()
                threading.Thread(
                    target=lambda: (time.sleep(0.08), self._apply_shape_now()), daemon=True
                ).start()
            else:
                self._window.hide()
            self._visible = target
        except Exception as _exc:
            log.debug("Игнорируемое исключение: %s", _exc)
        return self._visible


class TkinterDynamicIsland:
    """Запасной нативный ПК-островок (если pywebview не установлен, например Python 3.14)."""

    FULL_W, FULL_H = 364, 144
    COMPACT_W, COMPACT_H = 296, 52

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.root = None
        self.visible = True
        self.compact = False
        self._cur_dur = 0.0
        self._running = True
        self._last_state = {}

    def _post_cmd(self, cmd: str, value=None):
        def _req():
            try:
                body = {"cmd": cmd}
                if value is not None:
                    body["value"] = value
                req = urllib.request.Request(
                    f"{self.base_url}/api/player/command",
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                _LOCAL_OPENER.open(req, timeout=1.5).close()
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
        threading.Thread(target=_req, daemon=True).start()

    def set_visible(self, action: str) -> bool:
        if action == "toggle":
            self.visible = not self.visible
        else:
            self.visible = action == "show"
        if self.root is not None:
            try:
                if self.visible:
                    self.root.after(0, self.root.deiconify)
                else:
                    self.root.after(0, self.root.withdraw)
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
        return self.visible

    def run_forever(self):
        try:
            import tkinter as tk
        except Exception:
            return

        root = tk.Tk()
        self.root = root
        root.title("Rift Island")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg="#05060b")

        x0, y0 = load_saved_island_pos(self.FULL_W)
        root.geometry(f"{self.FULL_W}x{self.FULL_H}+{x0}+{y0}")

        border = tk.Frame(root, bg="#00d8b4", padx=1, pady=1)
        border.pack(fill="both", expand=True)
        inner = tk.Frame(border, bg="#05060b", padx=14, pady=8)
        inner.pack(fill="both", expand=True)

        top = tk.Frame(inner, bg="#05060b")
        top.pack(fill="x")

        badge = tk.Label(top, text="♪", bg="#0d1324", fg="#00f5d4", font=("Segoe UI", 12, "bold"), width=2)
        badge.pack(side="left", padx=(0, 8))

        text_box = tk.Frame(top, bg="#05060b")
        text_box.pack(side="left", fill="x", expand=True)

        lbl_title = tk.Label(
            text_box, text="Rift", bg="#05060b", fg="#f8fafc",
            font=("Segoe UI", 9, "bold"), anchor="w"
        )
        lbl_title.pack(fill="x")
        lbl_artist = tk.Label(
            text_box, text="Ожидание музыки...", bg="#05060b", fg="#8f95a8",
            font=("Segoe UI", 8), anchor="w"
        )
        lbl_artist.pack(fill="x")

        extra = tk.Frame(inner, bg="#05060b")
        extra.pack(fill="x")

        prog_canvas = tk.Canvas(extra, height=5, bg="#1b1e2b", highlightthickness=0, cursor="hand2")
        prog_canvas.pack(fill="x", pady=(6, 6))
        prog_rect = prog_canvas.create_rectangle(0, 0, 0, 5, fill="#00f5d4", width=0)

        def on_prog_click(ev):
            if self._cur_dur > 0:
                w = max(1, prog_canvas.winfo_width())
                r = max(0.0, min(1.0, ev.x / w))
                self._post_cmd("seek", r * self._cur_dur)

        prog_canvas.bind("<Button-1>", on_prog_click)

        ctrls = tk.Frame(extra, bg="#05060b")
        ctrls.pack(fill="x")

        btn_cfg = dict(
            bg="#05060b", fg="#d5dae6", activebackground="#1a1d2a", activeforeground="#ffffff",
            bd=0, highlightthickness=0, takefocus=0, cursor="hand2", font=("Segoe UI", 10, "bold")
        )
        b_dis = tk.Button(ctrls, text="👎", command=lambda: self._post_cmd("dislike"), **btn_cfg)
        b_prev = tk.Button(ctrls, text="⏮", command=lambda: self._post_cmd("prev"), **btn_cfg)
        b_play = tk.Button(
            ctrls, text="▶", command=lambda: self._post_cmd("toggle"),
            bg="#ffffff", fg="#05060b", activebackground="#00f5d4",
            bd=0, highlightthickness=0, takefocus=0, width=3, cursor="hand2", font=("Segoe UI", 10, "bold")
        )
        b_next = tk.Button(ctrls, text="⏭", command=lambda: self._post_cmd("next"), **btn_cfg)
        b_lik = tk.Button(ctrls, text="♥", command=lambda: self._post_cmd("like"), **btn_cfg)
        for b in (b_dis, b_prev, b_play, b_next, b_lik):
            b.pack(side="left", expand=True)

        vol_row = tk.Frame(extra, bg="#05060b")
        vol_row.pack(fill="x", pady=(6, 0))
        b_mute = tk.Button(vol_row, text="🔊", command=lambda: self._post_cmd("mute"), **btn_cfg)
        b_mute.pack(side="left", padx=(0, 6))
        vol_canvas = tk.Canvas(vol_row, height=5, bg="#1b1e2b", highlightthickness=0, cursor="hand2")
        vol_canvas.pack(side="left", fill="x", expand=True)
        vol_rect = vol_canvas.create_rectangle(0, 0, 120, 5, fill="#00f5d4", width=0)
        lbl_vol = tk.Label(vol_row, text="90%", bg="#05060b", fg="#8f95a8", font=("Segoe UI", 8), width=4, anchor="e")
        lbl_vol.pack(side="right", padx=(6, 0))

        def set_vol_ev(ev):
            w = max(1, vol_canvas.winfo_width())
            r = max(0.0, min(1.0, ev.x / w))
            vol_canvas.coords(vol_rect, 0, 0, int(w * r), 5)
            lbl_vol.config(text=f"{int(round(r * 100))}%")
            self._post_cmd("volume", round(r, 2))

        vol_canvas.bind("<Button-1>", set_vol_ev)
        vol_canvas.bind("<B1-Motion>", set_vol_ev)

        def get_tk_hwnd() -> int:
            if not _ensure_win32():
                return 0
            try:
                raw_h = int(root.winfo_id())
                root_h = _u32.GetAncestor(ctypes.c_void_p(raw_h), GA_ROOT)
                return int(root_h) if root_h else raw_h
            except Exception:
                return 0

        def apply_shape(w, h, rad):
            cur_x = root.winfo_x()
            cur_y = root.winfo_y()
            root.geometry(f"{w}x{h}+{cur_x}+{cur_y}")
            root.update_idletasks()
            hwnd = get_tk_hwnd()
            if hwnd:
                _apply_win32_island_chrome(hwnd, radius_dip=rad)

        def toggle_compact():
            self.compact = not self.compact
            if self.compact:
                extra.pack_forget()
                b_mode.config(text="▾")
                apply_shape(self.COMPACT_W, self.COMPACT_H, 26)
            else:
                extra.pack(fill="x")
                b_mode.config(text="▴")
                apply_shape(self.FULL_W, self.FULL_H, 28)

        b_mode = tk.Button(top, text="▴", command=toggle_compact, **btn_cfg)
        b_mode.pack(side="right", padx=(4, 0))

        drag_pos = {"x": 0, "y": 0, "moved": False}

        def start_drag(ev):
            drag_pos["x"] = ev.x_root - root.winfo_x()
            drag_pos["y"] = ev.y_root - root.winfo_y()
            drag_pos["rx0"] = ev.x_root
            drag_pos["ry0"] = ev.y_root
            drag_pos["moved"] = False

        def do_drag(ev):
            if not drag_pos["moved"] and abs(ev.x_root - drag_pos["rx0"]) < 4 and abs(ev.y_root - drag_pos["ry0"]) < 4:
                return
            drag_pos["moved"] = True
            nx = ev.x_root - drag_pos["x"]
            ny = ev.y_root - drag_pos["y"]
            root.geometry(f"+{nx}+{ny}")

        def end_drag(_ev):
            if drag_pos["moved"]:
                save_island_pos(root.winfo_x(), root.winfo_y())

        for w_drag in (inner, top, badge, text_box, lbl_title, lbl_artist):
            w_drag.bind("<ButtonPress-1>", start_drag)
            w_drag.bind("<B1-Motion>", do_drag)
            w_drag.bind("<ButtonRelease-1>", end_drag)

        root.update_idletasks()
        hwnd0 = get_tk_hwnd()
        if hwnd0:
            _apply_win32_island_chrome(hwnd0, radius_dip=28)

        def _poller():
            last_ver = -1
            while self._running:
                try:
                    url = f"{self.base_url}/api/player/state" if last_ver < 0 else f"{self.base_url}/api/player/state?since={last_ver}&wait=12"
                    with _LOCAL_OPENER.open(url, timeout=15.0) as r:
                        st = json.loads(r.read().decode("utf-8"))
                        self._last_state = st
                        last_ver = int(st.get("ver") or 0)
                except Exception:
                    time.sleep(1.5)

        threading.Thread(target=_poller, daemon=True).start()

        tick_n = [0]
        last_tk_theme = [None]

        def _apply_tk_theme(is_dark: bool):
            bg_c = "#050507" if is_dark else "#05060b"
            brd_c = "#1e1e26" if is_dark else "#00d8b4"
            bar_c = "#cfd4df" if is_dark else "#00f5d4"
            trk_c = "#14141b" if is_dark else "#1b1e2b"
            bdg_bg = "#101016" if is_dark else "#0d1324"
            bdg_fg = "#cfd4df" if is_dark else "#00f5d4"
            play_bg = "#e6e8ee" if is_dark else "#ffffff"
            play_act = "#ffffff" if is_dark else "#00f5d4"
            root.configure(bg=bg_c)
            border.configure(bg=brd_c)
            for frm in (inner, top, text_box, extra, ctrls, vol_row):
                frm.configure(bg=bg_c)
            badge.configure(bg=bdg_bg, fg=bdg_fg)
            lbl_title.configure(bg=bg_c, fg="#e6e8ee" if is_dark else "#f8fafc")
            lbl_artist.configure(bg=bg_c, fg="#7e8494" if is_dark else "#8f95a8")
            lbl_vol.configure(bg=bg_c, fg="#7e8494" if is_dark else "#8f95a8")
            prog_canvas.configure(bg=trk_c)
            vol_canvas.configure(bg=trk_c)
            prog_canvas.itemconfig(prog_rect, fill=bar_c)
            vol_canvas.itemconfig(vol_rect, fill=bar_c)
            for b in (b_dis, b_prev, b_next, b_lik, b_mute, b_mode):
                b.configure(bg=bg_c)
            b_play.configure(bg=play_bg, fg=bg_c, activebackground=play_act)

        def _ui_tick():
            tick_n[0] += 1
            st = self._last_state
            if st:
                is_dark = st.get("theme") == "dark"
                if last_tk_theme[0] != is_dark:
                    last_tk_theme[0] = is_dark
                    _apply_tk_theme(is_dark)
                title = str(st.get("title") or "Rift")
                artist = str(st.get("artist") or "Ожидание музыки...")
                if len(title) > 32:
                    title = title[:31] + "…"
                if len(artist) > 36:
                    artist = artist[:35] + "…"
                lbl_title.config(text=title)
                lbl_artist.config(text=artist)
                playing = bool(st.get("playing"))
                b_play.config(text="❚❚" if playing else "▶")
                is_dark_now = st.get("theme") == "dark"
                lik_on = "#ffffff" if is_dark_now else "#1ed760"
                dis_on = "#c97886" if is_dark_now else "#fb7185"
                off_fg = "#7e8494" if is_dark_now else "#a1a6b8"
                b_lik.config(fg=lik_on if st.get("liked") else off_fg)
                b_dis.config(fg=dis_on if st.get("disliked") else off_fg)
                self._cur_dur = float(st.get("duration") or 0.0)
                cur_t = float(st.get("current_time") or 0.0)
                ratio = 1.0 if st.get("source") == "radio" else (min(1.0, cur_t / self._cur_dur) if self._cur_dur > 0 else 0.0)
                cw = max(1, prog_canvas.winfo_width())
                prog_canvas.coords(prog_rect, 0, 0, int(cw * ratio), 5)
                v = 0.0 if st.get("muted") else float(st.get("volume", 0.9))
                vw = max(1, vol_canvas.winfo_width())
                vol_canvas.coords(vol_rect, 0, 0, int(vw * v), 5)
                lbl_vol.config(text=f"{int(round(v * 100))}%")
                b_mute.config(text="🔇" if v <= 0.001 else "🔊")
            if self.visible and tick_n[0] % 4 == 0:
                h = get_tk_hwnd()
                if h:
                    _reinforce_topmost(h)
            if self._running:
                root.after(750, _ui_tick)

        root.after(200, _ui_tick)
        try:
            root.mainloop()
        finally:
            self._running = False


def main() -> None:
    _set_win32_app_id()
    preferred_port = int(os.environ.get("PORT", 8000))
    port, already_running = find_port(preferred_port)
    base_url = f"http://127.0.0.1:{port}"
    frameless_url = f"{base_url}/?desktop=1"
    island_url = f"{base_url}/island"

    scale0 = get_system_dpi_scale()
    init_w = int(round(PyWebViewIslandAPI.CSS_FULL_W * scale0))
    init_h = int(round(PyWebViewIslandAPI.CSS_FULL_H * scale0))
    ix, iy = load_saved_island_pos(init_w)
    win_api = DesktopWindowAPI()
    island_api = PyWebViewIslandAPI(ix, iy)
    active_window_ref = [None]

    def _on_window_action(act: str):
        if act == "minimize":
            win_api.minimize()
        elif act == "maximize":
            win_api.maximize()
        elif act == "close":
            win_api.close()

    rift.set_desktop_window_hook(_on_window_action)
    rift.set_desktop_theme_hook(lambda theme: apply_window_polish_async(active_window_ref[0], theme, retries=6))

    if not already_running:
        srv_thread = threading.Thread(
            target=rift.run_server,
            kwargs={"host": "0.0.0.0", "port": port},
            daemon=True,
        )
        srv_thread.start()
        wait_for_server(port, timeout=12.0)

    # 1. Снимаем Mark of the Web (:Zone.Identifier) и создаём Rift.exe.config ДО загрузки .NET / pywebview!
    _unblock_zone_identifiers()
    _ensure_dotnet_remote_sources_config()
    _configure_webview2_low_ram_env()
    _start_periodic_ram_trimmer()

    fallback_reason = ""
    if sys.platform == "win32" and not _has_webview2_runtime():
        fallback_reason = "no_webview2"
        log.warning("Microsoft Edge WebView2 Runtime не найден в системе — пропускаю mshtml и запускаю окно приложения.")
    else:
        try:
            import webview

            icon_path = _find_icon_path()
            storage_dir = os.path.join(config.DATA_DIR, "webview_data")
            os.makedirs(storage_dir, exist_ok=True)
            saved_theme = rift._load_ui_settings().get("theme", "oled")

            window = webview.create_window(
                "Rift",
                url=frameless_url,
                width=1380,
                height=870,
                min_size=(960, 640),
                resizable=True,
                frameless=True,
                easy_drag=False,
                background_color="#000000",
                text_select=True,
                js_api=win_api,
            )

            island_win = webview.create_window(
                "Rift Island",
                url=island_url,
                width=init_w,
                height=init_h,
                x=ix,
                y=iy,
                resizable=False,
                frameless=True,
                on_top=True,
                easy_drag=False,
                background_color="#05060b",
                js_api=island_api,
            )

            win_api.bind(window, island_win)
            island_api.bind(island_win)
            active_window_ref[0] = window
            rift.set_desktop_island_hook(island_api.set_visible)

            try:
                window.events.shown += lambda: apply_window_polish_async(window, saved_theme, retries=15)
                window.events.closed += lambda: graceful_shutdown(window=None, island=island_win)
                island_win.events.shown += lambda: island_api.init_shape_async()
            except Exception as _exc:
                log.debug("Игнорируемое исключение: %s", _exc)
            apply_window_polish_async(window, saved_theme, retries=25)
            island_api.init_shape_async()

            start_kwargs = {
                "private_mode": False,
                "storage_path": storage_dir,
            }
            if sys.platform == "win32":
                start_kwargs["gui"] = "edgechromium"
            if os.path.exists(icon_path):
                start_kwargs["icon"] = icon_path

            # Не сбрасываем Working Set WebView2 в первые секунды работы (делаем только при сворачивании)
            webview.start(**start_kwargs)
            return
        except Exception as exc:
            fallback_reason = "webview_error"
            log.exception("pywebview не удалось запустить (%s) — переключаюсь на изолированное окно приложения + Островок", exc)

    # 2. Резервный режим: всегда стараемся открыть отдельное окно приложения (--app + свой профиль),
    #    передавая ?app_fallback=1, чтобы показать пользователю предупреждение внутри окна.
    fallback_url = f"{base_url}/?app_fallback=1&fb_reason={fallback_reason or 'webview_error'}"
    if launch_browser_app_window(fallback_url):
        apply_window_polish_async(None, rift._load_ui_settings().get("theme", "oled"), retries=35)
    else:
        _show_desktop_warning_box(
            "Rift — Предупреждение запуска",
            "На этом ПК не найден Microsoft Edge WebView2 Runtime и ни один Chromium-браузер "
            "(Edge, Chrome, Яндекс Браузер, Brave, Opera).\n\n"
            "Rift откроется в обычном браузере. Чтобы Rift запускался как полноценное настольное приложение "
            "со встроенным окном, установи бесплатный Microsoft Edge WebView2 Runtime.",
        )
        webbrowser.open(fallback_url)

    tk_island = TkinterDynamicIsland(base_url)
    rift.set_desktop_island_hook(tk_island.set_visible)
    try:
        tk_island.run_forever()
    finally:
        graceful_shutdown()


if __name__ == "__main__":
    main()
