# -*- coding: utf-8 -*-
"""
ScreenEnlight · Win32 绑定层（纯 ctypes，零第三方依赖）

只做四件事：
  1) 枚举显示器 + 读 EDID 身份
  2) 从屏幕抓一小块（BitBlt）
  3) 维护一个逐像素 alpha 的置顶微窗（UpdateLayeredWindow）
  4) 注册全局热键 + 消息泵

所有坐标都是「物理像素 / 虚拟桌面坐标」，调用方负责在屏内坐标与桌面坐标间换算。
"""

import ctypes
import ctypes.wintypes as wt
import hashlib
import time
import winreg

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm = ctypes.WinDLL("winmm", use_last_error=True)

# ------------------------------------------------------------------ 常量
MONITORINFOF_PRIMARY = 0x1
EDD_GET_DEVICE_INTERFACE_NAME = 0x1

SRCCOPY = 0x00CC0020

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

BI_RGB = 0
DIB_RGB_COLORS = 0

PM_REMOVE = 0x0001
WM_HOTKEY = 0x0312
WM_DISPLAYCHANGE = 0x007E

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

LONG_PTR = ctypes.c_ssize_t

# ------------------------------------------------------------------ 结构体


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG),
                ("right", wt.LONG), ("bottom", wt.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("DeviceName", wt.WCHAR * 32),
                ("DeviceString", wt.WCHAR * 128), ("StateFlags", wt.DWORD),
                ("DeviceID", wt.WCHAR * 128), ("DeviceKey", wt.WCHAR * 128)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("message", wt.UINT), ("wParam", wt.WPARAM),
                ("lParam", wt.LPARAM), ("time", wt.DWORD), ("pt", wt.POINT)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wt.WCHAR * 32), ("dmSpecVersion", wt.WORD),
                ("dmDriverVersion", wt.WORD), ("dmSize", wt.WORD),
                ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD),
                ("dmOrientation", ctypes.c_short), ("dmPaperSize", ctypes.c_short),
                ("dmPaperLength", ctypes.c_short), ("dmPaperWidth", ctypes.c_short),
                ("dmScale", ctypes.c_short), ("dmCopies", ctypes.c_short),
                ("dmDefaultSource", ctypes.c_short), ("dmPrintQuality", ctypes.c_short),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short), ("dmFormName", wt.WCHAR * 32),
                ("dmLogPixels", wt.WORD), ("dmBitsPerPel", wt.DWORD),
                ("dmPelsWidth", wt.DWORD), ("dmPelsHeight", wt.DWORD),
                ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD),
                ("dmICMMethod", wt.DWORD), ("dmICMIntent", wt.DWORD),
                ("dmMediaType", wt.DWORD), ("dmDitherType", wt.DWORD),
                ("dmReserved1", wt.DWORD), ("dmReserved2", wt.DWORD),
                ("dmPanningWidth", wt.DWORD), ("dmPanningHeight", wt.DWORD)]


WNDPROC = ctypes.WINFUNCTYPE(LONG_PTR, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC,
                                     ctypes.POINTER(RECT), wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
                ("hIconSm", wt.HICON)]


# ------------------------------------------------------------------ 原型
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.POINTER(RECT),
                                       MONITORENUMPROC, wt.LPARAM]
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
user32.EnumDisplayDevicesW.argtypes = [wt.LPCWSTR, wt.DWORD,
                                       ctypes.POINTER(DISPLAY_DEVICEW), wt.DWORD]
user32.EnumDisplaySettingsW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(DEVMODEW)]
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.DefWindowProcW.restype = LONG_PTR
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT),
                                       ctypes.POINTER(wt.SIZE), wt.HDC,
                                       ctypes.POINTER(wt.POINT), wt.DWORD,
                                       ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.DestroyWindow.argtypes = [wt.HWND]
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
user32.IsZoomed.argtypes = [wt.HWND]

gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]

dwmapi.DwmFlush.restype = ctypes.c_long
kernel32.GetModuleHandleW.restype = wt.HINSTANCE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
winmm.timeBeginPeriod.argtypes = [wt.UINT]
winmm.timeEndPeriod.argtypes = [wt.UINT]


# ------------------------------------------------------------------ DPI


def dpi_aware():
    """必须在创建任何窗口之前调用。"""
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "PER_MONITOR_AWARE_V2"
    except Exception:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        return "PER_MONITOR_AWARE"
    except Exception:
        return "NONE"


# ------------------------------------------------------------------ 显示器


def _parse_edid(raw):
    out = {}
    if not raw or len(raw) < 128 or raw[0:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return out
    mfg = (raw[8] << 8) | raw[9]
    out["mfg"] = "".join(chr(ord("A") + ((mfg >> s) & 0x1F) - 1) for s in (10, 5, 0))
    out["product"] = "%02X%02X" % (raw[11], raw[10])
    out["year"] = 1990 + raw[17]
    out["week"] = raw[16]
    out["sha1"] = hashlib.sha1(raw).hexdigest()
    for i in range(4):
        off = 54 + i * 18
        if off + 18 > 128:
            break
        if raw[off] == 0 and raw[off + 1] == 0:
            tag = raw[off + 3]
            txt = raw[off + 5:off + 18].split(b"\x0a")[0].decode("ascii", "ignore").strip()
            if tag == 0xFC and txt:
                out["name"] = txt
            elif tag == 0xFF and txt:
                out["serial"] = txt
    return out


def _read_edid(device_id):
    try:
        body = device_id.lstrip("\\?")
        if body.startswith("\\"):
            body = body[1:]
        body = body.split("#{")[0]
        parts = [p for p in body.split("#") if p]
        if len(parts) < 3:
            return None
        key = r"SYSTEM\CurrentControlSet\Enum\DISPLAY\%s\%s\Device Parameters" % (
            parts[1], parts[2])
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            raw, _ = winreg.QueryValueEx(k, "EDID")
        return bytes(raw)
    except Exception:
        return None


class Monitor(object):
    def __init__(self, **kw):
        self.__dict__.update(kw)

    @property
    def width(self):
        return self.rect[2] - self.rect[0]

    @property
    def height(self):
        return self.rect[3] - self.rect[1]

    @property
    def uid(self):
        return "edid:%s" % self.edid.get("sha1", "")[:16] if self.edid else \
            "geo:%dx%d@%d,%d" % (self.width, self.height, self.rect[0], self.rect[1])

    @property
    def label(self):
        nm = (self.edid or {}).get("name") or self.monitor_name or "?"
        return "%s %dx%d@%dHz%s" % (nm, self.width, self.height, self.hz,
                                    "（主屏）" if self.primary else "")

    def contains(self, x, y):
        l, t, r, b = self.rect
        return l <= x < r and t <= y < b

    def to_screen(self, x, y):
        return self.rect[0] + x, self.rect[1] + y

    def to_local(self, x, y):
        return x - self.rect[0], y - self.rect[1]

    def __repr__(self):
        return "<Monitor %s %s>" % (self.gdi, self.label)


def list_monitors():
    found = []

    def cb(hmon, hdc, lprc, lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            found.append({
                "gdi": mi.szDevice,
                "rect": (mi.rcMonitor.left, mi.rcMonitor.top,
                         mi.rcMonitor.right, mi.rcMonitor.bottom),
                "work": (mi.rcWork.left, mi.rcWork.top,
                         mi.rcWork.right, mi.rcWork.bottom),
                "primary": bool(mi.dwFlags & MONITORINFOF_PRIMARY),
            })
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    found.sort(key=lambda m: (not m["primary"], m["rect"][0]))

    out = []
    for m in found:
        dev = DISPLAY_DEVICEW()
        dev.cb = ctypes.sizeof(dev)
        adapter = None
        i = 0
        while user32.EnumDisplayDevicesW(None, i, ctypes.byref(dev), 0):
            if dev.DeviceName == m["gdi"]:
                adapter = dev.DeviceString
                break
            i += 1
            dev = DISPLAY_DEVICEW()
            dev.cb = ctypes.sizeof(dev)

        mon = DISPLAY_DEVICEW()
        mon.cb = ctypes.sizeof(mon)
        name = device_id = None
        edid = {}
        if user32.EnumDisplayDevicesW(m["gdi"], 0, ctypes.byref(mon),
                                      EDD_GET_DEVICE_INTERFACE_NAME):
            name = mon.DeviceString
            device_id = mon.DeviceID
            edid = _parse_edid(_read_edid(mon.DeviceID))

        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        hz = bpp = 0
        if user32.EnumDisplaySettingsW(m["gdi"], 0xFFFFFFFF, ctypes.byref(dm)):
            hz, bpp = dm.dmDisplayFrequency, dm.dmBitsPerPel

        out.append(Monitor(gdi=m["gdi"], rect=m["rect"], work=m["work"],
                           primary=m["primary"], adapter=adapter,
                           monitor_name=name, device_id=device_id,
                           edid=edid, hz=hz or 60, bpp=bpp or 32))
    return out


def find_monitor(uid=None, index=None):
    mons = list_monitors()
    if index is not None:
        return mons[index] if 0 <= index < len(mons) else None
    if uid:
        for m in mons:
            if m.uid == uid:
                return m
    return None


# ------------------------------------------------------------------ 抓屏


class ScreenCapture(object):
    """复用 DIB 的 BitBlt 抓取器。实测：一次抓取固定约 6ms（等一帧）。"""

    def __init__(self):
        self._src = user32.GetDC(None)
        self._cache = {}

    def _surface(self, w, h):
        key = (w, h)
        s = self._cache.get(key)
        if s:
            return s
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        memdc = gdi32.CreateCompatibleDC(self._src)
        ptr = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(memdc, ctypes.byref(bmi), DIB_RGB_COLORS,
                                     ctypes.byref(ptr), None, 0)
        gdi32.SelectObject(memdc, dib)
        s = (memdc, dib, ptr, w * 4)
        self._cache[key] = s
        return s

    def grab(self, x, y, w, h):
        """返回 (buf, stride)，buf 是 top-down BGRA 的 ctypes 数组视图。"""
        memdc, dib, ptr, stride = self._surface(w, h)
        ok = gdi32.BitBlt(memdc, 0, 0, w, h, self._src, x, y, SRCCOPY)
        if not ok:
            return None, stride
        return ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ubyte)), stride

    def pixel(self, x, y):
        buf, stride = self.grab(x, y, 1, 1)
        if buf is None:
            return None
        return (buf[0], buf[1], buf[2])

    def close(self):
        for memdc, dib, ptr, stride in self._cache.values():
            gdi32.DeleteObject(dib)
            gdi32.DeleteDC(memdc)
        self._cache.clear()
        if self._src:
            user32.ReleaseDC(None, self._src)
            self._src = None


# ------------------------------------------------------------------ 覆盖窗

_WNDPROC_REF = None
_CLASS_REGISTERED = False
_CLASS_NAME = "ScreenEnlightOverlay"


def _ensure_class():
    global _WNDPROC_REF, _CLASS_REGISTERED
    if _CLASS_REGISTERED:
        return True

    def _proc(h, msg, wp, lp):
        if msg == 0x0084:          # WM_NCHITTEST
            return 0xFFFFFFFE      # HTTRANSPARENT
        if msg == 0x0021:          # WM_MOUSEACTIVATE
            return 3               # MA_NOACTIVATE
        if msg == 0x0014:          # WM_ERASEBKGND
            return 1
        return user32.DefWindowProcW(h, msg, wp, lp)

    _WNDPROC_REF = WNDPROC(_proc)
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = _WNDPROC_REF
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = _CLASS_NAME
    wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
    if not user32.RegisterClassExW(ctypes.byref(wc)):
        err = ctypes.get_last_error()
        if err != 1410:            # ERROR_CLASS_ALREADY_EXISTS
            return False
    _CLASS_REGISTERED = True
    return True


class Overlay(object):
    """一个逐像素 alpha 的置顶微窗。不抢焦点、不挡点击、不进 Alt-Tab。"""

    def __init__(self, x, y, w, h):
        if not _ensure_class():
            raise OSError("RegisterClassExW failed")
        self.x, self.y, self.w, self.h = x, y, w, h
        ex = (WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TRANSPARENT |
              WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        self.hwnd = user32.CreateWindowExW(
            ex, _CLASS_NAME, "se", WS_POPUP, x, y, w, h,
            None, None, kernel32.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError("CreateWindowExW failed err=%d" % ctypes.get_last_error())

        self._bmi = BITMAPINFO()
        self._bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        self._bmi.bmiHeader.biWidth = w
        self._bmi.bmiHeader.biHeight = -h
        self._bmi.bmiHeader.biPlanes = 1
        self._bmi.bmiHeader.biBitCount = 32
        self._bmi.bmiHeader.biCompression = BI_RGB

        screen_dc = user32.GetDC(None)
        self._memdc = gdi32.CreateCompatibleDC(screen_dc)
        self._bits = ctypes.c_void_p()
        self._dib = gdi32.CreateDIBSection(self._memdc, ctypes.byref(self._bmi),
                                           DIB_RGB_COLORS, ctypes.byref(self._bits),
                                           None, 0)
        gdi32.SelectObject(self._memdc, self._dib)
        user32.ReleaseDC(None, screen_dc)

        self._bf = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        self._size = wt.SIZE(w, h)
        self._pt_src = wt.POINT(0, 0)
        self.hide()

    def update(self, bgra):
        """bgra: 已预乘的 BGRA 字节串，长度 = w*h*4。"""
        ctypes.memmove(self._bits, bgra, len(bgra))
        user32.UpdateLayeredWindow(self.hwnd, None, None, ctypes.byref(self._size),
                                   self._memdc, ctypes.byref(self._pt_src), 0,
                                   ctypes.byref(self._bf), ULW_ALPHA)

    def move(self, x, y):
        self.x, self.y = x, y
        user32.SetWindowPos(self.hwnd, ctypes.c_void_p(HWND_TOPMOST), x, y, self.w,
                            self.h, SWP_NOACTIVATE)

    def show(self):
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(self.hwnd, ctypes.c_void_p(HWND_TOPMOST), self.x, self.y,
                            0, 0, SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def hide(self):
        user32.ShowWindow(self.hwnd, SW_HIDE)

    def close(self):
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        if getattr(self, "_dib", None):
            gdi32.DeleteObject(self._dib)
            self._dib = None
        if getattr(self, "_memdc", None):
            gdi32.DeleteDC(self._memdc)
            self._memdc = None


# ------------------------------------------------------------------ 热键


class HotkeyManager(object):
    """
    在调用线程注册全局热键，靠 pump() 取事件。

    注意：Ctrl+Alt+方向键在 Intel 显卡驱动里是「屏幕旋转」，必须避开；
    所以用 PageUp/PageDown。每个动作都给一串候选，注册上哪个用哪个。
    """

    ACTIONS = {
        "toggle": [("Ctrl+Alt+P", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x50),
                   ("Ctrl+Alt+F10", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x79)],
        "alpha_up": [("Ctrl+Alt+PageUp", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x21),
                     ("Ctrl+Alt+]", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0xDD)],
        "alpha_down": [("Ctrl+Alt+PageDown", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x22),
                       ("Ctrl+Alt+[", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0xDB)],
        "quit": [("Ctrl+Alt+Q", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x51),
                 ("Ctrl+Alt+F12", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x7B)],
    }

    def __init__(self):
        self._ids = {}
        self.bound = {}
        self.failed = []
        seq = 1
        for name, cands in self.ACTIONS.items():
            ok = False
            for desc, mods, vk in cands:
                if user32.RegisterHotKey(None, seq, mods, vk):
                    self._ids[seq] = name
                    self.bound[name] = desc
                    seq += 1
                    ok = True
                    break
            if not ok:
                self.failed.append(name)

    def pump(self):
        """返回本帧触发的动作名列表，同时排空窗口消息。"""
        hits = []
        msg = MSG()
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
            if msg.message == WM_HOTKEY:
                name = self._ids.get(int(msg.wParam))
                if name:
                    hits.append(name)
            else:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        return hits

    def close(self):
        for i in list(self._ids):
            user32.UnregisterHotKey(None, i)
        self._ids.clear()


# ------------------------------------------------------------------ 杂项


def dwm_flush():
    try:
        dwmapi.DwmFlush()
    except Exception:
        pass


def window_from_point(x, y):
    """该屏幕坐标上，命中测试归属哪个窗口（用来验证点击穿透）。"""
    user32.WindowFromPoint.restype = wt.HWND
    user32.WindowFromPoint.argtypes = [wt.POINT]
    h = user32.WindowFromPoint(wt.POINT(int(x), int(y)))
    return int(h) if h else 0


def get_foreground():
    h = user32.GetForegroundWindow()
    return int(h) if h else 0


def foreground_covers(mon):
    """
    前台窗口是否真的「全屏占用」该显示器。

    必须排除「最大化」窗口：副屏通常不挂任务栏，最大化窗口会铺满整块屏，
    如果不排除，用户一最大化浏览器引擎就会暂停。
    """
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    if user32.IsZoomed(hwnd):
        return False
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    l, t, rr, bb = mon.rect
    return (r.left <= l + 2 and r.top <= t + 2 and
            r.right >= rr - 2 and r.bottom >= bb - 2)


def beep(kind="ok"):
    try:
        if kind == "ok":
            ctypes.windll.kernel32.Beep(880, 60)
        elif kind == "warn":
            ctypes.windll.kernel32.Beep(440, 120)
        else:
            ctypes.windll.kernel32.Beep(320, 160)
    except Exception:
        pass


def timer_precision(on=True):
    try:
        if on:
            winmm.timeBeginPeriod(1)
        else:
            winmm.timeEndPeriod(1)
    except Exception:
        pass
