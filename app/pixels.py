# -*- coding: utf-8 -*-
"""
像素算法：环形采样 → 邻域重建 → k/L 反解 → 合成补丁位图。

坐标约定：Defect.x/y 是「显示器本地物理像素」，Frame 负责换算到自己的缓冲。

物理模型（见 docs/01）：
    屏幕实际发光  D′ = clamp(k·F + L)
    想要显示 D    F  = (D − L) / k      可行域 D ≥ L
k≈0 的通道（完全卡死）送什么都没用，此时补丁只能做「掩蔽」。
"""


def _clamp(v, lo=0.0, hi=255.0):
    return lo if v < lo else (hi if v > hi else v)


def _mean(pxs):
    n = len(pxs)
    if not n:
        return None
    return (sum(p[0] for p in pxs) / n,
            sum(p[1] for p in pxs) / n,
            sum(p[2] for p in pxs) / n)


def _median(vals):
    s = sorted(vals)
    n = len(s)
    if not n:
        return 0.0
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


class Frame(object):
    """一次 BitBlt 的结果，按显示器本地坐标取像素。"""

    __slots__ = ("buf", "stride", "ox", "oy", "w", "h")

    def __init__(self, buf, stride, ox, oy, w, h):
        self.buf = buf
        self.stride = stride
        self.ox, self.oy, self.w, self.h = ox, oy, w, h

    def get(self, lx, ly):
        dx = lx - self.ox
        dy = ly - self.oy
        if dx < 0 or dy < 0 or dx >= self.w or dy >= self.h:
            return None
        i = dy * self.stride + dx * 4
        return (self.buf[i], self.buf[i + 1], self.buf[i + 2])


def patch_half(d):
    return d.patch // 2


def patch_rect(d):
    """补丁窗在显示器本地坐标里的矩形 (lx, ly, w, h)。"""
    h = patch_half(d)
    return (d.x - h, d.y - h, d.patch, d.patch)


def capture_rect(d):
    """采样需要覆盖的范围（补丁外再加两圈）。"""
    pad = patch_half(d) + 3
    return (d.x - pad, d.y - pad, 2 * pad + 1, 2 * pad + 1)


def union_rect(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x, y = min(ax, bx), min(ay, by)
    return (x, y, max(ax + aw, bx + bw) - x, max(ay + ah, by + bh) - y)


def _border(samples, r):
    """取切比雪夫半径 r 的一圈（只保留成功读到的）。"""
    out = {}
    for dx in range(-r, r + 1):
        for dy in (-r, r):
            v = samples.get((dx, dy))
            if v is not None:
                out[(dx, dy)] = v
    for dy in range(-r + 1, r):
        for dx in (-r, r):
            v = samples.get((dx, dy))
            if v is not None:
                out[(dx, dy)] = v
    return out


def _estimate(samples, kernel, r1):
    """从环上样本估计中心本该是什么颜色，返回 (b, g, r)。"""
    all_px = list(samples.values())
    if not all_px:
        return (0.0, 0.0, 0.0)

    left = [v for (dx, dy), v in samples.items() if dx < 0 and abs(dy) <= 1]
    right = [v for (dx, dy), v in samples.items() if dx > 0 and abs(dy) <= 1]
    up = [v for (dx, dy), v in samples.items() if dy < 0 and abs(dx) <= 1]
    down = [v for (dx, dy), v in samples.items() if dy > 0 and abs(dx) <= 1]

    ml, mr, mu, md = _mean(left), _mean(right), _mean(up), _mean(down)

    def _pair(a, b):
        if a and b:
            return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5)
        return a or b

    if kernel == "auto":
        dh = sum(abs(ml[i] - mr[i]) for i in range(3)) if (ml and mr) else 1e9
        dv = sum(abs(mu[i] - md[i]) for i in range(3)) if (mu and md) else 1e9
        kernel = "horiz" if dh <= dv else "vert"

    est = None
    if kernel == "horiz":
        est = _pair(ml, mr)
    elif kernel == "vert":
        est = _pair(mu, md)
    elif kernel == "median4":
        quad = [samples.get((0, -r1)), samples.get((0, r1)),
                samples.get((-r1, 0)), samples.get((r1, 0))]
        quad = [q for q in quad if q is not None] or all_px
        est = (_median([q[0] for q in quad]),
               _median([q[1] for q in quad]),
               _median([q[2] for q in quad]))
    elif kernel == "bilinear":
        corners = [v for (dx, dy), v in samples.items()
                   if abs(dx) == abs(dy) and abs(dx) > 0]
        est = _mean(corners) or _mean(all_px)

    if est is None:
        est = _mean(all_px)

    ring = _mean(all_px)
    if ring:
        est = tuple(est[i] * 0.85 + ring[i] * 0.15 for i in range(3))
    return est


def solve_drive(target, d):
    """
    反解驱动值：F = (D − L) / k。
    k 太小的通道送什么都没用，直接送重建色（不给画面添额外偏色）。
    """
    out = [0.0, 0.0, 0.0]
    for c in range(3):
        k = d.k[c]
        if k >= 0.05:
            out[c] = _clamp((target[c] - d.L[c]) / k, 0.0, 255.0)
        else:
            out[c] = _clamp(target[c], 0.0, 255.0)
    return out


def predict(drive, d):
    """正向模型：这个驱动值最终会在屏幕上发出多少光。"""
    out = [0.0, 0.0, 0.0]
    for c in range(3):
        k = d.k[c]
        if k >= 0.05:
            out[c] = _clamp(k * drive[c] + d.L[c], 0.0, 255.0)
        else:
            out[c] = _clamp(d.L[c], 0.0, 255.0)
    return out


def analyze(frame, d):
    """采样 + 重建 + 反解，返回中间量（供渲染和自检共用）。"""
    p = d.patch
    half = p // 2
    r1 = half + 1
    r2 = half + 2

    raw = {}
    for r in (r1, r2):
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if max(abs(dx), abs(dy)) == r:
                    raw[(dx, dy)] = frame.get(d.x + dx, d.y + dy)

    samples = {}
    samples.update(_border(raw, r1))
    samples.update(_border(raw, r2))

    target = _estimate(samples, d.kernel, r1)
    drive = solve_drive(target, d)
    emit = predict(drive, d)
    return {"target": target, "drive": drive, "emit": emit,
            "samples": len(samples), "kernel": d.kernel}


def render(frame, d, theta_scale=1.0, alpha=1.0):
    """
    生成补丁位图（BGRA，已预乘）。

    中心像素：不透明，显示反解出来的驱动值 drive。
    外圈像素：半透明，叠在实时画面上，颜色取「中心实际会发的光」emit，
              这样周围被拉向中心色，边缘对比被摊平，而不是把补丁内容重画一遍。
    """
    p = d.patch
    half = p // 2
    info = analyze(frame, d)
    drive = info["drive"]
    emit = info["emit"]

    hb, hg, hr = emit
    theta = max(0.0, min(0.5, d.theta * theta_scale))

    out = bytearray(p * p * 4)
    for j in range(p):
        dy = j - half
        for i in range(p):
            dx = i - half
            k = max(abs(dx), abs(dy))
            if k == 0:
                a = 255.0 * alpha
                b, g, r = drive[0], drive[1], drive[2]
            else:
                w = 1.0 if k == 1 else (0.5 if k == 2 else 0.35)
                a = 255.0 * theta * w * alpha
                if a > 127.0:
                    a = 127.0
                b, g, r = hb, hg, hr
            if a <= 0.5:
                continue
            af = a / 255.0
            o = (j * p + i) * 4
            out[o + 0] = int(b * af)
            out[o + 1] = int(g * af)
            out[o + 2] = int(r * af)
            out[o + 3] = int(a)
    return bytes(out)
