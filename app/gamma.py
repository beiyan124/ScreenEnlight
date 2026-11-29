# -*- coding: utf-8 -*-
"""
整屏色彩滤镜（GPU 扫描输出前的硬件 LUT）。

为什么用 gamma ramp 而不是覆盖层：
  · 覆盖层要抓屏 + 重绘整屏，代价高、盖不住独占全屏、还有一帧延迟
  · SetDeviceGammaRamp 改的是显卡输出前的查表，零 CPU、零延迟、全屏通吃

能力边界（必须说清楚）：
  · 每个通道只能做一条 1D 曲线（增益 / 偏移 / 伽马），不能做 3x3 色彩矩阵
  · 只能"加光/减光"，不能把已经发出来的光收回去
    → 黑场本身发绿（绿通道下限 > 0）时，只能压绿让中高调变中性，黑位救不回来

参数通道顺序是 **RGB**（面向用户），与 pixels.py 内部的 BGR 无关。
"""

import ctypes
import ctypes.wintypes as wt

from . import w32

gdi32 = w32.gdi32

gdi32.CreateDCW.restype = wt.HDC
gdi32.CreateDCW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.SetDeviceGammaRamp.argtypes = [wt.HDC, ctypes.c_void_p]
gdi32.GetDeviceGammaRamp.argtypes = [wt.HDC, ctypes.c_void_p]

RampType = ctypes.c_ushort * 768


def default_params():
    return {"enabled": False,
            "gain": [1.0, 1.0, 1.0],
            "offset": [0.0, 0.0, 0.0],
            "gamma": [1.0, 1.0, 1.0]}


def _dc(mon):
    hdc = gdi32.CreateDCW("DISPLAY", mon.gdi, None, None)
    return hdc or 0


def build(gain, offset, gamma):
    """把参数编成 3×256 的 LUT。值域 0..65535，单调不减。"""
    ramp = RampType()
    for c in range(3):
        g = max(0.05, float(gain[c]))
        off = float(offset[c]) / 255.0
        gm = max(0.2, float(gamma[c]))
        last = 0
        for i in range(256):
            v = (i / 255.0) ** (1.0 / gm)
            v = v * g + off
            v = 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)
            n = int(round(v * 65535))
            if n < last:          # 保证单调，否则驱动会拒收
                n = last
            last = n
            ramp[c * 256 + i] = n
    return ramp


def read(mon):
    hdc = _dc(mon)
    if not hdc:
        return None
    try:
        ramp = RampType()
        ok = gdi32.GetDeviceGammaRamp(hdc, ctypes.byref(ramp))
        return ramp if ok else None
    finally:
        gdi32.DeleteDC(hdc)


def write(mon, ramp):
    """返回 (ok, err)。err 常见：87=参数错，5=拒绝访问，1=驱动不支持。"""
    hdc = _dc(mon)
    if not hdc:
        return False, -1
    try:
        ok = bool(gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(ramp)))
        return ok, (0 if ok else ctypes.get_last_error())
    finally:
        gdi32.DeleteDC(hdc)


def build_from_params(p):
    """有 ramp（按颜色标定后拟合出来的曲线）就优先用它，否则用增益/偏移/伽马生成。"""
    r = p.get("ramp")
    if isinstance(r, (list, tuple)) and len(r) == 768:
        out = RampType()
        for i in range(768):
            v = int(max(0, min(65535, r[i])))
            out[i] = v
        return out
    return build(p.get("gain", [1, 1, 1]), p.get("offset", [0, 0, 0]),
                 p.get("gamma", [1, 1, 1]))


def compose_curves(first, second):
    """
    两条 1D 曲线串联：先过 first 再过 second。
    first / second 都是 [[256]x3] 的 0..255 曲线，返回同样结构。
    """
    out = []
    for c in range(3):
        a = first[c]
        b = second[c]
        out.append([b[int(max(0, min(255, a[i])))] for i in range(256)])
    return out


def apply_params(mon, p):
    return write(mon, build_from_params(p))


def restore(mon):
    ramp = build([1, 1, 1], [0, 0, 0], [1, 1, 1])
    return write(mon, ramp)


def same_as(applied, p):
    """当前屏幕上的 LUT 是否已经等于这组参数（用于避免重复写入 / 检测被系统重置）。"""
    if applied is None:
        return False
    want = build_from_params(p)
    return all(abs(applied[i] - want[i]) <= 64 for i in range(768))


def ensure(mon, p):
    """保证 LUT 处于我们想要的状态；被系统/驱动重置时自动补回。"""
    if not p.get("enabled"):
        return None
    cur = read(mon)
    if same_as(cur, p):
        return True
    ok, err = apply_params(mon, p)
    return ok


def estimate_cast(mon):
    """
    读当前 LUT 顺便估算此前的增益设置，只用于给 UI 一个初始值。
    读不到就返回 None。
    """
    cur = read(mon)
    if cur is None:
        return None
    out = []
    for c in range(3):
        v = cur[c * 256 + 255] / 65535.0
        out.append(max(0.2, min(1.5, v)))
    return out
