# -*- coding: utf-8 -*-
"""
系统托盘图标（通知区域），纯 ctypes。

为什么单独开线程：
    TrackPopupMenu / GetMessage 需要一个稳定的消息循环，而 Tk 的主循环在跑自己的东西。
    托盘线程只负责"弹菜单"，把命令塞进队列，由主线程的 _tick 取走执行——
    避免跨线程碰 Tk 控件。

命令 id：
    1 显示/隐藏窗口   2 应用灰阶   3 应用映射   4 停用滤镜   5 退出
"""

import ctypes
import ctypes.wintypes as wt
import sys
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_NULL = 0x0000

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04

WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_GRAYED = 0x0001

IMAGE_ICON = 1
LR_DEFAULTSIZE = 0x0040
HWND_MESSAGE = -3
IDI_APPLICATION = 32512

LONG_PTR = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LONG_PTR, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wt.HICON),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
                ("hIconSm", wt.HICON)]


user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wt.HWND, wt.HMENU,
                                   wt.HINSTANCE, wt.LPVOID]
user32.DefWindowProcW.restype = LONG_PTR
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.DestroyWindow.argtypes = [wt.HWND]
user32.LoadIconW.restype = wt.HICON
user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT,
                              ctypes.c_int, ctypes.c_int, wt.UINT]
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, wt.WPARAM, wt.LPCWSTR]
user32.TrackPopupMenu.restype = wt.BOOL
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
kernel32.GetModuleHandleW.restype = wt.HINSTANCE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]

shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]

CLASS_NAME = "ScreenEnlightTray"


def _load_icon():
    # 1) 冻结后直接从 exe 里取主图标，最可靠
    if getattr(sys, "frozen", False):
        large = wt.HICON()
        small = wt.HICON()
        try:
            shell32.ExtractIconExW.argtypes = [wt.LPCWSTR, ctypes.c_int,
                                               ctypes.POINTER(wt.HICON),
                                               ctypes.POINTER(wt.HICON), wt.UINT]
            n = shell32.ExtractIconExW(sys.executable, 0, ctypes.byref(large),
                                       ctypes.byref(small), 1)
            if n:
                return small.value or large.value
        except Exception:
            pass

    # 2) 资源 ID 1（PyInstaller --icon 默认落点）
    hinst = kernel32.GetModuleHandleW(None)
    for ident in (1, 2, 3):
        h = user32.LoadIconW(hinst, ctypes.cast(ctypes.c_void_p(ident), wt.LPCWSTR))
        if h:
            return h
    h = user32.LoadImageW(hinst, ctypes.cast(ctypes.c_void_p(1), wt.LPCWSTR),
                          IMAGE_ICON, 0, 0, LR_DEFAULTSIZE)
    if h:
        return h

    # 3) 兜底
    return user32.LoadIconW(None, ctypes.cast(ctypes.c_void_p(IDI_APPLICATION),
                                              wt.LPCWSTR))


class TrayIcon(threading.Thread):
    def __init__(self, tip, on_command, on_left_click=None):
        super(TrayIcon, self).__init__(daemon=True)
        self.tip = tip[:120]
        self._on_command = on_command
        self._on_left = on_left_click
        self.hwnd = 0
        self.ok = False
        self.icon_ok = False
        self._ready = threading.Event()
        self._wndproc = None

    # ---------------------------------------------------------------- 内部
    def _menu(self):
        h = user32.CreatePopupMenu()
        user32.AppendMenuW(h, MF_STRING, 1, "显示 / 隐藏窗口")
        user32.AppendMenuW(h, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(h, MF_STRING, 2, "应用灰阶")
        user32.AppendMenuW(h, MF_STRING, 3, "应用映射")
        user32.AppendMenuW(h, MF_STRING, 4, "停用滤镜")
        user32.AppendMenuW(h, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(h, MF_STRING, 5, "退出 ScreenEnlight")
        return h

    def _show_menu(self):
        h = self._menu()
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(h, TPM_RETURNCMD | TPM_RIGHTBUTTON,
                                    pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(h)
        if cmd:
            try:
                self._on_command(int(cmd))
            except Exception:
                pass

    # ---------------------------------------------------------------- 线程
    def run(self):
        def _proc(h, msg, wp, lp):
            if msg == WM_TRAY:
                ev = int(lp) & 0xFFFF
                if ev == WM_RBUTTONUP:
                    self._show_menu()
                elif ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    if self._on_left:
                        try:
                            self._on_left()
                        except Exception:
                            pass
                return 0
            if msg == WM_CLOSE:
                nid = self._nid()
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.DestroyWindow(h)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(h, msg, wp, lp)

        self._wndproc = WNDPROC(_proc)
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = CLASS_NAME
        user32.RegisterClassExW(ctypes.byref(wc))

        self.hwnd = user32.CreateWindowExW(
            0, CLASS_NAME, "se-tray", 0, 0, 0, 0, 0,
            wt.HWND(HWND_MESSAGE), None, hinst, None)
        if not self.hwnd:
            self._ready.set()
            return

        nid = self._nid()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = _load_icon() or 0
        self.icon_ok = bool(nid.hIcon)
        nid.szTip = self.tip
        self.ok = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        self._ready.set()

        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _nid(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        return nid

    # ---------------------------------------------------------------- 外部
    def start_tray(self, timeout=3.0):
        self.start()
        self._ready.wait(timeout)
        return self.ok

    def set_tip(self, text):
        if not self.ok:
            return
        nid = self._nid()
        nid.uFlags = NIF_TIP
        nid.szTip = text[:120]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
