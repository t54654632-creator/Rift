import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request

# Exercise real window visibility and composited pixels, not an offscreen render.
user, gdi = c.windll.user32, c.windll.gdi32
user.SetProcessDpiAwarenessContext(c.c_void_p(-4))
user.WindowFromPoint.argtypes = [w.POINT]
user.WindowFromPoint.restype = w.HWND
user.GetDC.restype = w.HDC
gdi.GetPixel.argtypes = [w.HDC, c.c_int, c.c_int]
user.ReleaseDC.argtypes = [w.HWND, w.HDC]
callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def api(endpoint, data=None):
    req = urllib.request.Request(base + endpoint, None if data is None else json.dumps(data).encode(),
                                 {'Content-Type': 'application/json'})
    with http.open(req, timeout=3) as r:
        return json.load(r)

def window(pid):
    found = []
    @callback
    def check(hwnd, _):
        owner = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, c.byref(owner))
        if owner.value == pid:
            title = c.create_unicode_buffer(120)
            user.GetWindowTextW(hwnd, title, len(title))
            if title.value == 'Rift · Островок':
                found.append(hwnd)
        return True
    user.EnumWindows(check, 0)
    return found[0] if found else None

def measure(hwnd, height):
    time.sleep(.35)
    c.windll.dwmapi.DwmFlush()
    assert user.IsWindowVisible(hwnd), 'island did not show'
    r = w.RECT()
    user.GetWindowRect(hwnd, c.byref(r))
    scale = (r.right - r.left)/408
    style = user.GetWindowLongW(hwnd, -20)
    # Only sample points belonging to the test process and within its own window.
    dc = user.GetDC(None)
    def pixel(x, y):
        point = w.POINT(r.left + round(x*scale), r.top + round(y*scale))
        assert user.WindowFromPoint(point) == hwnd, 'test window obscured'
        return gdi.GetPixel(dc, point.x, point.y)
    try:
        bg, button = pixel(218, 16), pixel(294, 34)
    finally:
        user.ReleaseDC(None, dc)
    print(f'visible {r.right-r.left}x{r.bottom-r.top}, layered={bool(style & 0x80000)}, background={bg:06x}, button={button:06x}', flush=True)
    assert style & 0x80000, 'lost WS_EX_LAYERED on show'
    assert abs(r.bottom-r.top - height*scale) < 2, 'wrong island height'
    assert max(bg & 255, (bg >> 8) & 255, bg >> 16) < 70 and min(button & 255, (button >> 8) & 255, button >> 16) > 200
    assert user.WindowFromPoint(w.POINT(r.left+1, r.top+1)) != hwnd, 'opaque rectangle'
    return scale

def click(hwnd, x, y):
    pos = (round(y*scale) << 16) | round(x*scale)
    for msg, key in [(0x200, 0), (0x201, 1), (0x202, 0)]:
        user.PostMessageW(hwnd, msg, key, pos)
        time.sleep(.05)

with tempfile.TemporaryDirectory(prefix='rift-visible-', ignore_cleanup_errors=True) as tmp:
    # Let the server select a free port by trying a local ephemeral address.
    import socket
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}/api/'
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    p = subprocess.Popen([str(Path(sys.argv[1]).resolve()), '--desktop', str(port)],
                         env=dict(os.environ, RIFT_DATA_DIR=tmp), startupinfo=startup)
    try:
        for i in range(100):
            hwnd = window(p.pid)
            if hwnd or p.poll() is not None:
                break
            time.sleep(.1)
        assert hwnd
        time.sleep(1)
        print(api('health'))
        api('player/state', dict(title='Rift', artist='Test', duration=100, current_time=50))
        api('desktop/island/show', {})
        scale = measure(hwnd, 68)
        click(hwnd, 370, 34)
        measure(hwnd, 132)
        click(hwnd, 200, 106)
        time.sleep(.35)
        assert abs(api('player/state')['volume'] - 140/286) < .02, 'volume click missed'
        click(hwnd, 370, 34)
        measure(hwnd, 68)
        click(hwnd, 391, 34)
        time.sleep(.2)
        assert not user.IsWindowVisible(hwnd)
        api('desktop/island/toggle', {})
        measure(hwnd, 68)
        api('desktop/island/hide', {})
        time.sleep(.2)
        assert not user.IsWindowVisible(hwnd)
        print('PASS visible / expand / volume / collapse / close / reopen / hide')
    finally:
        if p.poll() is None:
            try:
                if hwnd:
                    api('desktop/window/close', {})
                p.wait(timeout=3)
            except Exception:
                p.kill()
                p.wait()
