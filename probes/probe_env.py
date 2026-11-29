# -*- coding: utf-8 -*-
"""
probe_env.py  —— 零依赖环境探针（仅用 ctypes / stdlib）

目的：在动手写程序之前，先把「这块副屏 + 这套 Windows」的边界测清楚。
输出四组事实：
  A. 显示器清单（GDI 名 / EDID 身份 / 分辨率 / 刷新率 / DPI 缩放）
  B. BitBlt 抓屏一小块要多久（决定实时重建能不能跑 60Hz）
  C. 我们的置顶补丁窗口，会不会被 BitBlt 抓到自己（决定要不要做环形采样）
  D. SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) 对 BitBlt 是否生效
  E. DwmFlush 的节拍（决定帧调度方式）

用法：
    python probes/probe_env.py
    python probes/probe_env.py --no-window     # 跳过 C/D 的窗口实验（不想闪窗口时）

这个脚本不写文件、不改设置，只读。
"""

import ctypes
import ctypes.wintypes as wt
import sys
import time
import hashlib
import winreg
import io
import traceback

# ---- 可选：把报告同时落盘（沙箱里控制台输出常被吞，落盘最稳） ----
_OUT_FH = None
if "--out" in sys.argv:
    p = sys.argv[sys.argv.index("--out") + 1]
    _OUT_FH = io.open(p, "w", encoding="utf-8", newline="\n")

    class _Tee(object):
        def write(self, s):
            try:
                sys.__stdout__.write(s)
            except Exception:
                pass
            _OUT_FH.write(s)

        def flush(self):
            try:
                sys.__stdout__.flush()
            except Exception:
                pass
            _OUT_FH.flush()

    sys.stdout = _Tee()
    sys.stderr = _Tee()

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

# ---------------------------------------------------------------- 常量
MONITORINFOF_PRIMARY = 0x1
EDD_GET_DEVICE_INTERFACE_NAME = 0x1

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

SW_SHOWNOACTIVATE = 4
BI_RGB = 0
DIB_RGB_COLORS = 0

LONG_PTR = ctypes.c_ssize_t

# ---------------------------------------------------------------- 结构体


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG),
                ("right", wt.LONG), ("bottom", wt.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD),
                ("rcMonitor", RECT),
                ("rcWork", RECT),
                ("dwFlags", wt.DWORD),
                ("szDevice", wt.WCHAR * 32)]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD),
                ("DeviceName", wt.WCHAR * 32),
                ("DeviceString", wt.WCHAR * 128),
                ("StateFlags", wt.DWORD),
                ("DeviceID", wt.WCHAR * 128),
                ("DeviceKey", wt.WCHAR * 128)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte),
                ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


WNDPROC = ctypes.WINFUNCTYPE(LONG_PTR, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
                ("hIconSm", wt.HICON)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC,
                                     ctypes.POINTER(RECT), wt.LPARAM)

# ---------------------------------------------------------------- 原型
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.POINTER(RECT),
                                       MONITORENUMPROC, wt.LPARAM]
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
user32.EnumDisplayDevicesW.argtypes = [wt.LPCWSTR, wt.DWORD,
                                       ctypes.POINTER(DISPLAY_DEVICEW), wt.DWORD]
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
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetModuleHandleW.restype = wt.HINSTANCE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]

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

# ---------------------------------------------------------------- 工具


def hr(title):
    print()
    print("=" * 74)
    print(title)
    print("=" * 74)


def set_dpi_aware():
    try:
        # -4 == DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "PER_MONITOR_AWARE_V2"
    except Exception:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        return "PER_MONITOR_AWARE(v1)"
    except Exception:
        return "NONE"


def parse_edid(raw: bytes):
    """最简 EDID 解析：厂商/型号/序列号/名称/物理尺寸。"""
    out = {}
    if len(raw) < 128 or raw[0:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return out
    mfg = (raw[8] << 8) | raw[9]
    out["mfg"] = "".join(chr(ord("A") + ((mfg >> s) & 0x1F) - 1) for s in (10, 5, 0))
    out["product"] = "%02X%02X" % (raw[11], raw[10])
    out["serial_num"] = raw[12] | (raw[13] << 8) | (raw[14] << 16) | (raw[15] << 24)
    out["week"] = raw[16]
    out["year"] = 1990 + raw[17]
    out["cm"] = (raw[21], raw[22])  # 宽/高 cm
    for i in range(4):
        off = 54 + i * 18
        if off + 18 > 128:
            break
        if raw[off] == 0 and raw[off + 1] == 0:
            tag = raw[off + 3]
            text = raw[off + 5:off + 18].split(b"\x0a")[0].decode("ascii", "ignore").strip()
            if tag == 0xFC and text:
                out["name"] = text
            elif tag == 0xFF and text:
                out["serial_str"] = text
    out["sha1"] = hashlib.sha1(raw).hexdigest()
    return out


def read_edid(device_id: str):
    """从注册表读 EDID。device_id 形如 \\\\?\\DISPLAY#DEL40A1#5&2b0e...#{guid}"""
    try:
        body = device_id.lstrip("\\?")
        if body.startswith("\\"):
            body = body[1:]
        body = body.split("#{")[0]
        parts = [p for p in body.split("#") if p]
        if len(parts) < 3:
            return None
        mon, inst = parts[1], parts[2]
        key = r"SYSTEM\CurrentControlSet\Enum\DISPLAY\%s\%s\Device Parameters" % (mon, inst)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            raw, _ = winreg.QueryValueEx(k, "EDID")
        return bytes(raw)
    except Exception:
        return None


def enum_monitors():
    """返回 [{gdi, rect, primary, adapter_id, monitor_id, edid}]"""
    found = []
    seen = set()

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
                "hmon": int(hmon) if hmon else 0,
            })
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)

    # 把 GDI 名映射到适配器 / 显示器 / EDID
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
        m["adapter"] = adapter

        mon = DISPLAY_DEVICEW()
        mon.cb = ctypes.sizeof(mon)
        if user32.EnumDisplayDevicesW(m["gdi"], 0, ctypes.byref(mon),
                                      EDD_GET_DEVICE_INTERFACE_NAME):
            m["monitor_name"] = mon.DeviceString
            m["monitor_id"] = mon.DeviceID
            m["edid"] = parse_edid(read_edid(mon.DeviceID) or b"")

    # 刷新率：EnumDisplaySettingsW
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

    user32.EnumDisplaySettingsW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(DEVMODEW)]
    ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
    for m in found:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        if user32.EnumDisplaySettingsW(m["gdi"], ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
            m["bpp"] = dm.dmBitsPerPel
            m["hz"] = dm.dmDisplayFrequency
            m["wh"] = (dm.dmPelsWidth, dm.dmPelsHeight)

    return found


def make_dib(w, h):
    """建一个 32bpp top-down DIB，返回 (memdc, dib, bits_ptr)"""
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h          # 负数 = top-down
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = BI_RGB
    hdc = user32.GetDC(None)
    memdc = gdi32.CreateCompatibleDC(hdc)
    ptr = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(memdc, ctypes.byref(bmi), DIB_RGB_COLORS,
                                 ctypes.byref(ptr), None, 0)
    gdi32.SelectObject(memdc, dib)
    user32.ReleaseDC(None, hdc)
    return memdc, dib, ptr


def read_bgra(ptr, w, x, y):
    off = (y * w + x) * 4
    buf = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ubyte))
    b, g, r, a = buf[off], buf[off + 1], buf[off + 2], buf[off + 3]
    return (r, g, b, a)


def grab_pixel(x, y, blit_flags=SRCCOPY):
    """从屏幕抓 1 个点，返回 (r,g,b)，失败返回 None"""
    W = 8
    memdc, dib, ptr = make_dib(W, W)
    src = user32.GetDC(None)
    ok = gdi32.BitBlt(memdc, 0, 0, W, W, src, x, y, blit_flags)
    px = read_bgra(ptr, W, W // 2, W // 2) if ok else None
    user32.ReleaseDC(None, src)
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(memdc)
    return px[:3] if px else None


# ---------------------------------------------------------------- A
hr("A. 显示器清单")
dpi = set_dpi_aware()
print("DPI 感知模式 : %s" % dpi)

mons = enum_monitors()
print("显示器数量   : %d" % len(mons))
print()
for idx, m in enumerate(mons):
    l, t, r, b = m["rect"]
    ed = m.get("edid") or {}
    tag = "主屏" if m["primary"] else "副屏"
    print("  [%d] %s  %s" % (idx, m["gdi"], tag))
    print("      区域      : (%d,%d)-(%d,%d)  %dx%d" % (l, t, r, b, r - l, b - t))
    print("      适配器    : %s" % (m.get("adapter") or "?"))
    print("      显示器名  : %s" % (m.get("monitor_name") or "?"))
    if ed:
        print("      EDID      : %s %s  serial=%s  %s年%02d周  尺寸≈%.1f×%.1f cm"
              % (ed.get("mfg", "??"), ed.get("product", "????"),
                 ed.get("serial_str") or ed.get("serial_num"),
                 ed.get("year", 0), ed.get("week", 0),
                 ed.get("cm", (0, 0))[0] / 2.54, ed.get("cm", (0, 0))[1] / 2.54))
        print("      EDID hash : %s" % ed.get("sha1", "")[:16])
    if m["monitor_id"]:
        print("      设备接口  : %s" % m["monitor_id"][:78])
    print("      色深/刷新 : %s bpp / %s Hz" % (m.get("bpp", "?"), m.get("hz", "?")))
    print()

# ---- 目标屏选择 / 等待副屏接入 ----
if "--watch" in sys.argv:
    print("  等待第二块屏接入（最多 300s；插上副屏会自动继续）…")
    waited = 0
    while len(enum_monitors()) < 2 and waited < 300:
        time.sleep(1)
        waited += 1
        if waited % 5 == 0:
            print("    …已等待 %ds" % waited)
    mons = enum_monitors()
    print("  现在检测到 %d 块屏" % len(mons))

TGT = None
if "--target" in sys.argv:
    v = sys.argv[sys.argv.index("--target") + 1]
    if v.isdigit() and int(v) < len(mons):
        TGT = mons[int(v)]
    else:
        print("  [警告] --target 无效，改用默认选择")
if TGT is None:
    cands = [m for m in mons if not m["primary"]]
    TGT = cands[0] if cands else mons[0]

print("  ▶ 本次测量目标屏：%s（%s）"
      % (TGT["gdi"], "主屏" if TGT["primary"] else "副屏"))
if len(mons) < 2:
    print("  ⚠ 只检测到 1 块屏。若副屏已接好却没出现在上面，依次检查：")
    print("    1. Win+P 是否选了「扩展」（不是「仅电脑屏幕」/「复制」）")
    print("    2. 视频线插在哪个口：部分轻薄本的 HDMI 直连独显，需确认该口有输出")
    print("    3. 显示器是否处于休眠/无信号，按一下显示器电源键唤醒")
    print("    4. 接好后重跑：python probes\\probe_env.py --watch")
print()

# ---------------------------------------------------------------- B
hr("B. 抓屏代价（关键：决定实时重建能不能 60Hz）")
mon0 = TGT
L0, T0, R0, B0 = mon0["rect"]
MONW, MONH = R0 - L0, B0 - T0
hz = mon0.get("hz") or 60
FRAME_MS = 1000.0 / hz
print("  参考：%d Hz → 单帧预算 %.2f ms" % (hz, FRAME_MS))
print()

src = user32.GetDC(None)


def bench_rect(w, h, x, y, n):
    memdc, dib, ptr = make_dib(w, h)
    t = time.perf_counter()
    for _ in range(n):
        gdi32.BitBlt(memdc, 0, 0, w, h, src, x, y, SRCCOPY)
    dt = (time.perf_counter() - t) / n * 1000
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(memdc)
    return dt


cx = L0 + MONW // 2
cy = T0 + MONH // 2

print("  B1 单个 16x16 区域，连续抓 200 次 : %.3f ms/次" % bench_rect(16, 16, cx, cy, 200))

# B2: 三个分散坏点，逐个抓
spots = [(L0 + 200, T0 + 200), (cx, cy), (R0 - 300, B0 - 300)]
pairs = []
for (sx, sy) in spots:
    memdc, dib, ptr = make_dib(16, 16)
    pairs.append((memdc, dib))
t = time.perf_counter()
N = 100
for _ in range(N):
    for i, (sx, sy) in enumerate(spots):
        gdi32.BitBlt(pairs[i][0], 0, 0, 16, 16, src, sx, sy, SRCCOPY)
dt3 = (time.perf_counter() - t) / N * 1000
for (_m, _d) in pairs:
    gdi32.DeleteObject(_d)
    gdi32.DeleteDC(_m)
print("  B2 三个分散坏点，逐点抓       : %.3f ms/帧  ← 若是逐次等帧，这里会翻倍" % dt3)

# B3: 用一个外接矩形一次抓完
bx0, by0 = spots[0][0], spots[0][1]
bx1 = max(s[0] for s in spots) + 16
by1 = max(s[1] for s in spots) + 16
bw, bh = bx1 - bx0, by1 - by0
print("  B3 一次抓外接矩形 %dx%d      : %.3f ms/帧"
      % (bw, bh, bench_rect(bw, bh, bx0, by0, 120)))

# B4: 整屏
dt_full = bench_rect(MONW, MONH, L0, T0, 60)
print("  B4 整屏 %dx%d 一次抓完        : %.3f ms/帧  (%.0f MB/s)"
      % (MONW, MONH, dt_full, MONW * MONH * 4 / (dt_full / 1000) / 1e6))

# B5: 同一帧内连抓 5 次，看是否每次都要等下一帧
memdc, dib, ptr = make_dib(16, 16)
gaps = []
prev = time.perf_counter()
for _ in range(40):
    gdi32.BitBlt(memdc, 0, 0, 16, 16, src, cx, cy, SRCCOPY)
    now = time.perf_counter()
    gaps.append((now - prev) * 1000)
    prev = now
gdi32.DeleteObject(dib)
gdi32.DeleteDC(memdc)
print("  B5 背靠背连续调用间隔         : 最小 %.2f / 中位 %.2f / 最大 %.2f ms"
      % (min(gaps[1:]), sorted(gaps[1:])[len(gaps[1:]) // 2], max(gaps[1:])))
print("     → 若间隔≈帧周期，说明 BitBlt 每次都要等下一次桌面合成（必须合并成一次抓取）")
print()
user32.ReleaseDC(None, src)

# ---------------------------------------------------------------- C / D
if "--no-window" not in sys.argv:
    hr("C. 置顶补丁窗口会不会被 BitBlt 抓到自己")
    W = 12
    px_x = mon0["rect"][2] - 160
    px_y = mon0["rect"][1] + 40

    MEMBER = WNDPROC(lambda h, m, w_, l: user32.DefWindowProcW(h, m, w_, l))
    hinst = kernel32.GetModuleHandleW(None)
    cls = WNDCLASSEXW()
    cls.cbSize = ctypes.sizeof(WNDCLASSEXW)
    cls.style = 0
    cls.lpfnWndProc = MEMBER
    cls.hInstance = hinst
    cls.lpszClassName = "ScreenEnlightProbe"
    cls.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
    if not user32.RegisterClassExW(ctypes.byref(cls)):
        print("  [跳过] RegisterClassEx 失败 err=%d" % ctypes.get_last_error())
    else:
        ex = (WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TRANSPARENT |
              WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(ex, cls.lpszClassName, "probe", WS_POPUP,
                                      px_x, px_y, W, W, None, None, hinst, None)
        if not hwnd:
            print("  [跳过] CreateWindowEx 失败 err=%d" % ctypes.get_last_error())
        else:
            memdc, dib, ptr = make_dib(W, W)
            buf = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ubyte))
            for i in range(W * W):        # 品红 B=255,G=0,R=255,A=255
                buf[i * 4 + 0] = 255
                buf[i * 4 + 1] = 0
                buf[i * 4 + 2] = 255
                buf[i * 4 + 3] = 255

            bf = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            pt_dst = wt.POINT(px_x, px_y)
            sz = wt.SIZE(W, W)
            pt_src = wt.POINT(0, 0)
            ok = user32.UpdateLayeredWindow(hwnd, None, ctypes.byref(pt_dst),
                                            ctypes.byref(sz), memdc,
                                            ctypes.byref(pt_src), 0,
                                            ctypes.byref(bf), ULW_ALPHA)
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), px_x, px_y, W, W, 0x0010 | 0x0040)
            try:
                dwmapi.DwmFlush()
            except Exception:
                pass
            time.sleep(0.25)

            cx2, cy2 = px_x + W // 2, px_y + W // 2
            p_plain = grab_pixel(cx2, cy2, SRCCOPY)
            p_cap = grab_pixel(cx2, cy2, SRCCOPY | CAPTUREBLT)
            print("  补丁窗口 = 品红 (255,0,255)，UpdateLayeredWindow %s"
                  % ("OK" if ok else "FAIL"))
            print("  屏幕坐标      : (%d,%d)" % (cx2, cy2))
            print("  BitBlt 普通    : %s" % (p_plain,))
            print("  BitBlt+CAPTUREBLT: %s" % (p_cap,))
            print()

            aff = user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            time.sleep(0.15)
            dwmapi.DwmFlush()
            p_ex = grab_pixel(cx2, cy2, SRCCOPY)
            p_ex_cap = grab_pixel(cx2, cy2, SRCCOPY | CAPTUREBLT)
            print("  WDA_EXCLUDEFROMCAPTURE 设置 %s" % ("OK" if aff else "FAIL"))
            print("  BitBlt 普通    : %s" % (p_ex,))
            print("  BitBlt+CAPTUREBLT: %s" % (p_ex_cap,))
            print()
            print("  判读：")
            print("   · 普通 BitBlt 读到品红 → 抓屏会包含自己的补丁，必须用『环形采样』")
            print("   · 普通 BitBlt 读到背景 → 抓屏天然不含 layered 窗口，可直接读补丁区")
            print("   · 设置排除后读黑/黑背景 → 该 API 对 BitBlt 生效，但会把补丁区挖空")

            user32.DestroyWindow(hwnd)
            gdi32.DeleteObject(dib)
            gdi32.DeleteDC(memdc)

# ---------------------------------------------------------------- F
hr("F. 补丁窗口刷新代价（决定用不透明微窗还是分层窗）")
if "--no-window" not in sys.argv:
    PWD = 8
    wx = mon0["rect"][0] + 120
    wy = mon0["rect"][1] + 120

    MEM2 = WNDPROC(lambda h, m, w_, l: user32.DefWindowProcW(h, m, w_, l))
    hinst2 = kernel32.GetModuleHandleW(None)

    def mkwin(cls_name, ex):
        c = WNDCLASSEXW()
        c.cbSize = ctypes.sizeof(WNDCLASSEXW)
        c.lpfnWndProc = MEM2
        c.hInstance = hinst2
        c.lpszClassName = cls_name
        if not user32.RegisterClassExW(ctypes.byref(c)):
            return 0
        h = user32.CreateWindowExW(ex, cls_name, "p", WS_POPUP,
                                   wx, wy, PWD, PWD, None, None, hinst2, None)
        if h:
            user32.ShowWindow(h, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(h, ctypes.c_void_p(-1), wx, wy, PWD, PWD, 0x0010 | 0x0040)
        return h

    base_ex = WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    src2 = user32.GetDC(None)

    h_op = mkwin("SEProbeOpaque", base_ex)
    if h_op:
        wdc = user32.GetDC(h_op)
        n = 120
        t = time.perf_counter()
        for _ in range(n):
            gdi32.BitBlt(wdc, 0, 0, PWD, PWD, src2, cx, cy, SRCCOPY)
        dt_a = (time.perf_counter() - t) / n * 1000
        user32.ReleaseDC(h_op, wdc)
        print("  F1 不透明微窗 + BitBlt 自绘 8x8 : %.3f ms/次  → 10 个补丁 %.2f ms/帧"
              % (dt_a, dt_a * 10))
        user32.DestroyWindow(h_op)

    h_ly = mkwin("SEProbeLayered", base_ex | WS_EX_LAYERED)
    if h_ly:
        memdc2, dib2, ptr2 = make_dib(PWD, PWD)
        bf2 = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        pt2 = wt.POINT(wx, wy)
        sz2 = wt.SIZE(PWD, PWD)
        ps2 = wt.POINT(0, 0)
        n = 120
        t = time.perf_counter()
        for _ in range(n):
            user32.UpdateLayeredWindow(h_ly, None, ctypes.byref(pt2), ctypes.byref(sz2),
                                       memdc2, ctypes.byref(ps2), 0,
                                       ctypes.byref(bf2), ULW_ALPHA)
        dt_b = (time.perf_counter() - t) / n * 1000
        print("  F2 分层窗 UpdateLayeredWindow  : %.3f ms/次  → 10 个补丁 %.2f ms/帧"
              % (dt_b, dt_b * 10))
        gdi32.DeleteObject(dib2)
        gdi32.DeleteDC(memdc2)
        user32.DestroyWindow(h_ly)

    user32.ReleaseDC(None, src2)
    print("  判读：数值 ≥ 单帧预算时，N 个补丁不能每帧全刷，必须分帧轮转或只在变化时刷。")
    print("        （分层窗还要额外付预乘 alpha 的 CPU 成本，纯遮盖用不透明窗更划算）")

# ---------------------------------------------------------------- E
hr("E. DwmFlush 节拍（帧调度基准）")
N = 90
t0 = time.perf_counter()
fail = 0
for _ in range(N):
    if dwmapi.DwmFlush() != 0:
        fail += 1
dt = (time.perf_counter() - t0) / N * 1000
print("  平均间隔 : %.2f ms  (≈%.0f Hz)  失败 %d 次" % (dt, 1000.0 / dt if dt else 0, fail))
print("  说明：DwmFlush 会阻塞到下一次桌面合成，是覆盖层最省 CPU 的节拍源。")

hr("结论摘要")
for m in mons:
    l, t, r, b = m["rect"]
    print("  %s %s : %dx%d @ %sHz  缩放需实测"
          % (m["gdi"], "主屏" if m["primary"] else "副屏", r - l, b - t, m.get("hz", "?")))
print("  下一步：把上面的 BitBlt 耗时 × 坏点数量，对照 16.7ms 判断实时重建的可行性。")
