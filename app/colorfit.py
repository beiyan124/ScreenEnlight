# -*- coding: utf-8 -*-
"""
从「颜色锚点」拟合每通道曲线。

输入：anchors = [((r,g,b) 原色, (r,g,b) 目标色), ...]
输出：768 项 gamma ramp（0..65535）

限制（必须记住）：
    显卡查表是 **每通道一条曲线**，不能表达"R 高的时候 G 要低一点"这种跨通道关系。
    所以同一 G 值的所有颜色会被一起改。拟合器会把冲突的锚点摊平，并如实报告残差。
"""

from . import gamma

CLAMP_MAX = 255


def _clamp(v, lo=0.0, hi=255.0):
    return lo if v < lo else (hi if v > hi else v)


def base_curve(gain, offset, gm):
    out = []
    for i in range(256):
        v = (i / 255.0) ** (1.0 / max(0.2, gm))
        v = v * max(0.05, gain) + offset / 255.0
        out.append(_clamp(round(v * 255.0)))
    return out


def _pava(vals):
    """保序回归：在保持单调不减的前提下做最小二乘拟合。"""
    v = [float(x) for x in vals]
    w = [1.0] * len(v)
    i = 0
    while i < len(v) - 1:
        if v[i] > v[i + 1] + 1e-9:
            nw = w[i] + w[i + 1]
            v[i] = (v[i] * w[i] + v[i + 1] * w[i + 1]) / nw
            w[i] = nw
            del v[i + 1]
            del w[i + 1]
            if i > 0:
                i -= 1
        else:
            i += 1
    out = []
    for vi, wi in zip(v, w):
        out.extend([vi] * int(round(wi)))
    if len(out) < 256:
        out.extend([out[-1] if out else 0.0] * (256 - len(out)))
    return out[:256]


def _delta_curve(points, decay=24.0):
    """points=[(x, delta)]，线性插值；锚点范围之外按指数衰减到 0。"""
    agg = {}
    for x, d in points:
        x = int(_clamp(round(x), 0, 255))
        agg.setdefault(x, []).append(d)
    if not agg:
        return [0.0] * 256

    xs = sorted(agg)
    ds = [sum(agg[x]) / len(agg[x]) for x in xs]

    out = [0.0] * 256
    for i in range(256):
        if i <= xs[0]:
            d = ds[0]
            if i < xs[0]:
                d = ds[0] * (2.718281828 ** (-(xs[0] - i) / decay))
        elif i >= xs[-1]:
            d = ds[-1]
            if i > xs[-1]:
                d = ds[-1] * (2.718281828 ** (-(i - xs[-1]) / decay))
        else:
            j = 0
            while j < len(xs) - 1 and xs[j + 1] < i:
                j += 1
            x0, x1 = xs[j], xs[j + 1]
            t = (i - x0) / float(x1 - x0) if x1 > x0 else 0.0
            d = ds[j] * (1 - t) + ds[j + 1] * t
        out[i] = d
    return out


DECAY = 22.0          # 单点增量的衰减半径（级）


def curves_from_params(params):
    gains = params.get("gain", [1.0, 1.0, 1.0])
    offs = params.get("offset", [0.0, 0.0, 0.0])
    gms = params.get("gamma", [1.0, 1.0, 1.0])
    return [base_curve(gains[c], offs[c], gms[c]) for c in range(3)]


def curves_from_ramp(ramp):
    if not (isinstance(ramp, (list, tuple)) and len(ramp) == 768):
        return None
    return [[int(round(ramp[c * 256 + i] / 65535.0 * 255.0)) for i in range(256)]
            for c in range(3)]


def ramp_from_curves(curves):
    out = []
    for c in range(3):
        for i in range(256):
            out.append(int(round(curves[c][i] / 255.0 * 65535)))
    return out


def apply_anchor(curves, src, dst, decay=DECAY):
    """
    单点增量：让「src 现在看起来」变成「dst 现在看起来」。

    以每个通道的原值为中心，向两侧按指数衰减，避免整条曲线被拉平。
    返回 (new_curves, affected) —— affected 是每通道「变化 > 5 级」的区间。
    """
    new = []
    affected = []
    for c in range(3):
        base = curves[c]
        xs = int(max(0, min(255, round(src[c]))))
        xd = int(max(0, min(255, round(dst[c]))))
        delta = float(base[xd]) - float(base[xs])
        d = [delta * (2.718281828 ** (-abs(i - xs) / decay)) for i in range(256)]
        raw = [max(0.0, min(255.0, base[i] + d[i])) for i in range(256)]
        curve = [int(round(v)) for v in _pava(raw)]
        new.append(curve)

        lo = hi = xs
        for i in range(256):
            if abs(curve[i] - base[i]) > 5:
                lo = min(lo, i)
                hi = max(hi, i)
        affected.append((lo, hi, curve[xs] - base[xs]))

    return new, affected


def fit(anchors, params):
    """
    返回 dict(ramp=[768], curves=[[256]x3], report={...})

    anchors = [(原色 RGB, 参考色 RGB)]，两者都是**帧缓冲值**（网格里看到的格子）。
    因为网格是在当前滤镜生效的状态下看的，所以
        「原色 A 应该看起来像参考色 B 现在这样」
        ⇒ 新曲线(A) = 当前曲线(B)
    这样既保留了之前调好的灰阶，又只修正被点名的颜色。
    """
    if not anchors:
        return {"ramp": None, "curves": None, "report": {"applied": 0, "items": []}}

    gains = params.get("gain", [1.0, 1.0, 1.0])
    offs = params.get("offset", [0.0, 0.0, 0.0])
    gms = params.get("gamma", [1.0, 1.0, 1.0])

    curves = []
    report_items = []

    for c in range(3):
        base = base_curve(gains[c], offs[c], gms[c])
        pts = []
        for src, dst in anchors:
            xs = int(_clamp(round(src[c]), 0, 255))
            xd = int(_clamp(round(dst[c]), 0, 255))
            pts.append((xs, float(base[xd]) - base[xs]))
        delta = _delta_curve(pts)
        raw = [_clamp(base[i] + delta[i]) for i in range(256)]
        curve = [int(round(v)) for v in _pava(raw)]
        curves.append(curve)

        for src, dst in anchors:
            xs = int(_clamp(round(src[c]), 0, 255))
            xd = int(_clamp(round(dst[c]), 0, 255))
            want = base[xd]
            report_items.append({
                "ch": "RGB"[c], "in": src[c], "want": dst[c],
                "got": curve[xs], "err": curve[xs] - want,
            })

    ramp = []
    for c in range(3):
        for i in range(256):
            ramp.append(int(round(curves[c][i] / 255.0 * 65535)))

    worst = max((abs(it["err"]) for it in report_items), default=0)
    conflicts = [it for it in report_items if abs(it["err"]) >= 6]
    return {
        "ramp": ramp,
        "curves": curves,
        "report": {
            "applied": len(anchors),
            "worst_err": worst,
            "conflicts": conflicts,
            "items": report_items,
        },
    }


def describe(report, limit=6):
    """给 UI 用的一行摘要。"""
    items = sorted(report.get("items", []),
                   key=lambda it: -abs(it["err"]))[:limit]
    parts = ["%s%d→%d(得%d)" % (it["ch"], it["in"], it["want"], it["got"])
             for it in items if abs(it["err"]) >= 2]
    if not parts:
        return "所有锚点都满足（误差 ≤1）"
    return "最大误差 %d：" % report.get("worst_err", 0) + "，".join(parts)
