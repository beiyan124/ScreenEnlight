# -*- coding: utf-8 -*-
"""合成帧自检：不需要副屏、不需要真人看，验证数学与窗口通路。"""

import ctypes
import os
import time

from . import paths, pixels, w32
from .model import Defect

REPORT = paths.log("selftest.txt")

_lines = []


def _say(ok, name, detail=""):
    tag = "PASS" if ok else "FAIL"
    line = "[%s] %-34s %s" % (tag, name, detail)
    print(line, flush=True)
    _lines.append(line)
    return ok


def make_frame(w, h, color=(0, 0, 0)):
    n = w * h * 4
    buf = (ctypes.c_ubyte * n)()
    b, g, r = color
    for i in range(w * h):
        buf[i * 4 + 0] = b
        buf[i * 4 + 1] = g
        buf[i * 4 + 2] = r
        buf[i * 4 + 3] = 255
    return pixels.Frame(buf, w * 4, 0, 0, w, h)


def paint(frame, x, y, w, h, color):
    b, g, r = color
    buf = frame.buf
    for j in range(y, y + h):
        for i in range(x, x + w):
            o = j * frame.stride + i * 4
            buf[o + 0] = b
            buf[o + 1] = g
            buf[o + 2] = r
            buf[o + 3] = 255


def px(frame, x, y):
    return frame.get(x, y)


# ------------------------------------------------------------------ 测试


def t_roundtrip():
    d = Defect(x=10, y=10, k=[1.0, 1.0, 1.0], L=[0.0, 0.0, 0.0])
    ok = True
    for t in ((0, 0, 0), (37, 128, 250)):
        f = pixels.solve_drive(t, d)
        p = pixels.predict(f, d)
        ok = ok and all(abs(p[i] - t[i]) <= 1.0 for i in range(3))
    return _say(ok, "k=1,L=0 正反解往返一致", "solve/predict 互为逆")


def t_stuck_forward():
    d = Defect(x=10, y=10, k=[1.0, 0.03, 1.0], L=[0.0, 214.0, 0.0])
    f = pixels.solve_drive((100, 100, 100), d)
    p = pixels.predict(f, d)
    ok = p[1] >= 213.5 and abs(p[0] - 100) <= 1 and abs(p[2] - 100) <= 1
    return _say(ok, "卡死通道正向恒为 L", "G 通道恒 214，R/B 仍可还原")


def t_ring_isolation():
    """补丁区涂成品红、周围是绿色：估计值必须是绿色，证明没读补丁内部。"""
    f = make_frame(31, 31, (0, 200, 0))
    paint(f, 13, 13, 5, 5, (255, 0, 255))
    d = Defect(x=15, y=15, patch=5, k=[1.0, 1.0, 1.0], L=[0.0, 0.0, 0.0],
               kernel="auto")
    info = pixels.analyze(f, d)
    t = info["target"]
    ok = t[0] < 40 and t[1] > 150 and t[2] < 40
    return _say(ok, "环形采样不读补丁内部", "target=(%.0f,%.0f,%.0f)" % t)


def t_solid_reconstruct():
    """整块纯色时，重建值必须等于底色。"""
    f = make_frame(31, 31, (12, 34, 56))
    d = Defect(x=15, y=15, patch=5, k=[1.0, 1.0, 1.0], L=[0, 0, 0])
    info = pixels.analyze(f, d)
    t = info["target"]
    ok = all(abs(t[i] - (12, 34, 56)[i]) <= 2 for i in range(3))
    return _say(ok, "纯色底重建无损", "target=(%.0f,%.0f,%.0f)" % t)


def t_alpha_bounds():
    f = make_frame(31, 31, (30, 30, 30))
    d = Defect(x=15, y=15, patch=5, theta=0.5)
    img = pixels.render(f, d)
    alphas = [img[i * 4 + 3] for i in range(25)]
    center = alphas[12]
    ring_max = max(alphas[:12] + alphas[13:])
    ok = center == 255 and ring_max <= 127
    return _say(ok, "中心不透明 / 晕圈 alpha≤0.5", "center=%d ring_max=%d" % (center, ring_max))


def t_edge_safe():
    """坏点在屏幕角落时，采样越界不能崩。"""
    f = make_frame(9, 9, (0, 0, 0))
    d = Defect(x=0, y=0, patch=5)
    try:
        info = pixels.analyze(f, d)
        img = pixels.render(f, d)
        ok = len(img) == 5 * 5 * 4
    except Exception as e:
        ok = False
        info = repr(e)
    return _say(ok, "边角坏点不越界崩溃", str(info)[:40])


def t_perf():
    f = make_frame(31, 31, (40, 40, 40))
    d = Defect(x=15, y=15, patch=5)
    n = 500
    t0 = time.perf_counter()
    for _ in range(n):
        pixels.render(f, d)
    ms = (time.perf_counter() - t0) / n * 1000
    return _say(ms < 1.0, "单点渲染耗时", "%.3f ms/帧（预算 1ms）" % ms)


def t_window():
    mons = w32.list_monitors()
    if not mons:
        return _say(False, "窗口通路", "没有显示器")
    mon = mons[-1]
    x = mon.rect[2] - 120
    y = mon.rect[1] + 60
    fg0 = w32.get_foreground()
    ov = None
    try:
        ov = w32.Overlay(x, y, 5, 5)
        img = bytearray(5 * 5 * 4)
        o = (2 * 5 + 2) * 4
        img[o + 0], img[o + 1], img[o + 2], img[o + 3] = 10, 20, 30, 255
        ov.update(bytes(img))
        ov.show()
        w32.dwm_flush()
        time.sleep(0.12)
        cap = w32.ScreenCapture()
        got = cap.pixel(x + 2, y + 2)
        cap.close()
        hit = w32.window_from_point(x + 2, y + 2)
        fg1 = w32.get_foreground()
        ok_color = got is not None and all(abs(got[i] - (10, 20, 30)[i]) <= 3
                                           for i in range(3))
        ok_hit = hit != int(ov.hwnd)
        ok_focus = fg0 == fg1
        _say(ok_color, "补丁确实显示到屏幕上", "抓回 %s，期望 (10,20,30)" % (got,))
        _say(ok_hit, "点击穿透（命中测试跳过本窗）", "hit=%s self=%s" % (hit, int(ov.hwnd)))
        _say(ok_focus, "不抢前台焦点", "fg %s -> %s" % (fg0, fg1))
        return ok_color and ok_hit and ok_focus
    except Exception as e:
        return _say(False, "窗口通路", repr(e))
    finally:
        if ov:
            try:
                ov.close()
            except Exception:
                pass


def t_cli():
    """回归：不带子命令时（双击 run.bat）Namespace 里没有 monitor/seconds，不能崩。"""
    from . import main as m

    p = m.build_parser()
    ns = p.parse_args([])
    ok1 = (getattr(ns, "monitor", None) is None and
           getattr(ns, "seconds", None) is None and
           getattr(ns, "func", None) is None)

    ns2 = p.parse_args(["--seconds", "3", "run", "--monitor", "1"])
    ok2 = ns2.seconds == 3 and ns2.monitor == 1

    ns3 = p.parse_args(["--seconds", "3", "run"])
    ok3 = getattr(ns3, "seconds", None) == 3

    return _say(ok1 and ok2 and ok3, "命令行默认路径不崩",
                "no-cmd / run+mon / 顶层seconds 不被覆盖")


def t_analyze():
    """分档分析的数学：由「点在哪一档消失」+ 先验 L 反解 k。"""
    from . import sampler

    def mk(chan, gray=None):
        s = [("gray", v, a) for v, a in (gray or [])]
        s += [("chan", v, a) for v, a in chan]
        return s

    r1 = sampler.analyze(mk([(0, "brighter"), (64, "brighter"), (128, "brighter"),
                             (192, "invisible"), (255, "darker")]), 1, 190.0, [])
    ok1 = abs(r1["k"] - 0.03) < 0.02 and abs(r1["L"] - 192) < 1 and "完全卡死" in r1["verdict"]

    r2 = sampler.analyze(mk([(0, "brighter"), (64, "brighter"), (128, "invisible")]),
                         1, 30.0, [])
    ok2 = 0.6 < r2["k"] < 0.85 and "可补偿" in r2["verdict"]

    r3 = sampler.analyze(mk([(0, "invisible")]), 1, 45.0, [])
    ok3 = r3["k"] > 0.95 and r3["L"] == 0

    r4 = sampler.analyze(mk([(0, "brighter"), (255, "brighter")]), 1, 200.0, [])
    ok4 = r4["k"] < 0.05 and r4["L"] == 200

    return _say(ok1 and ok2 and ok3 and ok4, "分档分析反解 k/L",
                "stuck=%.2f  partial=%.2f  mura=%.2f  none=%.2f"
                % (r1["k"], r2["k"], r3["k"], r4["k"]))


def t_gamma():
    """整屏 LUT：建表数学 + 写入/读回通路（测完还原原来的表）。"""
    from . import gamma

    r = gamma.build([1.0, 0.8, 1.0], [0, 0, 0], [1.0, 1.0, 1.0])
    ok1 = (abs(r[255] - 65535) < 12 and
           abs(r[256 + 255] - int(65535 * 0.8)) < 24 and
           abs(r[512 + 255] - 65535) < 12)

    mons = w32.list_monitors()
    if not mons:
        return _say(ok1, "整屏 LUT 建表", "无显示器，跳过写入")

    mon = mons[-1]
    orig = gamma.read(mon)
    ident = gamma.build([1, 1, 1], [0, 0, 0], [1, 1, 1])
    ok2, err = gamma.write(mon, ident)
    back = gamma.read(mon)
    ok3 = ok2 and back is not None and all(abs(back[i] - ident[i]) < 300
                                          for i in range(768))
    if orig is not None:
        gamma.write(mon, orig)      # 还原，别把用户的滤镜冲掉
    else:
        gamma.restore(mon)
    return _say(ok1 and ok3, "整屏 LUT 建表/写入/读回",
                "write=%s err=%s 还原=%s" % (ok2, err, orig is not None))


def t_fit():
    """颜色锚点 → 每通道曲线：能不能精确落到目标值，且保持单调。"""
    from . import colorfit

    params = {"gain": [1.0, 1.0, 1.0], "offset": [0.0, 0.0, 0.0],
              "gamma": [1.0, 1.0, 1.0]}
    anchors = [((100, 120, 80), (100, 90, 80))]
    res = colorfit.fit(anchors, params)
    r = res["ramp"]
    ok1 = r is not None and len(r) == 768
    got = r[256 + 120] / 65535.0 * 255.0
    ok2 = abs(got - 90) < 2
    mono = all(r[256 + i] <= r[256 + i + 1] for i in range(255))
    ok3 = colorfit.fit([], params)["ramp"] is None

    # 两个冲突锚点：同一 G=120 要变成 90 和 60，只能取折中
    res2 = colorfit.fit([((100, 120, 80), (100, 90, 80)),
                         ((200, 120, 200), (200, 60, 200))], params)
    mid = res2["ramp"][256 + 120] / 65535.0 * 255.0
    ok4 = 60 - 2 < mid < 90 + 2

    return _say(ok1 and ok2 and mono and ok3 and ok4, "颜色锚点拟合查表",
                "G120→%.1f(want 90) 单调=%s 冲突折中=%.1f" % (got, mono, mid))


def t_anchor():
    """单点增量：改一个颜色、只牵动附近一段、远端不动，且保持单调。"""
    from . import colorfit

    base = colorfit.curves_from_params({"gain": [1, 1, 1], "offset": [0, 0, 0],
                                        "gamma": [1, 1, 1]})
    new, aff = colorfit.apply_anchor(base, (100, 120, 80), (100, 90, 80))
    dv = new[1][120] - base[1][120]
    ok1 = abs(dv + 30) <= 2
    mono = all(new[1][i] <= new[1][i + 1] for i in range(255))
    lo, hi, _ = aff[1]
    ok2 = lo <= 120 <= hi and 2 < (hi - lo) < 250
    ok3 = abs(new[1][250] - base[1][250]) <= 2 and abs(new[1][4] - base[1][4]) <= 2
    return _say(ok1 and mono and ok2 and ok3, "单点增量 + 影响区间",
                "G120 %+d，牵动 %d–%d，端点不动=%s" % (dv, lo, hi, ok3))


def t_compose():
    """灰阶与映射串联：先 grey 再 map，等价于 map[grey[i]]。"""
    from . import gamma

    g = [[min(255, i + 10) for i in range(256)] for _ in range(3)]
    m = [[min(255, int(i * 0.9)) for i in range(256)] for _ in range(3)]
    c = gamma.compose_curves(g, m)
    ok = (c[0][0] == m[0][10] and c[1][100] == m[1][110]
          and c[2][255] == m[2][255])
    return _say(ok, "灰阶 ∘ 映射 复合", "0→%d, 100→%d" % (c[0][0], c[1][100]))


def t_stores():
    """两份配置分文件读写；没有 ramp 的映射不能算启用。"""
    import shutil
    import tempfile

    from . import stores

    d = tempfile.mkdtemp()
    try:
        gp = os.path.join(d, "g.json")
        mp = os.path.join(d, "m.json")
        raw = stores.load_gray(gp)
        stores.put(raw, "edid:x", {"enabled": True, "gain": [1.0, 0.8, 1.0]}, "T")
        stores.save_gray(raw, gp)

        got = stores.get_gray("edid:x", stores.load_gray(gp))
        ok1 = got["enabled"] and abs(got["gain"][1] - 0.8) < 1e-9

        ok2 = stores.get_map("edid:x", stores.load_map(mp))["enabled"] is False

        raw2 = stores.load_map(mp)
        stores.put(raw2, "edid:x", {"enabled": True, "ramp": [0] * 768,
                                    "anchors": [[[1, 2, 3], [1, 2, 2]]]}, "T")
        stores.save_map(raw2, mp)
        m = stores.get_map("edid:x", stores.load_map(mp))
        ok3 = m["enabled"] and len(m["anchors"]) == 1
        return _say(ok1 and ok2 and ok3, "配置分文件读写",
                    "gray=%s map=%s" % (ok1, ok3))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def run():
    _lines.append("ScreenEnlight selftest  %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    print("ScreenEnlight selftest", flush=True)
    results = [
        t_roundtrip(),
        t_stuck_forward(),
        t_ring_isolation(),
        t_solid_reconstruct(),
        t_alpha_bounds(),
        t_edge_safe(),
        t_perf(),
        t_analyze(),
        t_fit(),
        t_anchor(),
        t_compose(),
        t_stores(),
        t_gamma(),
        t_cli(),
        t_window(),
    ]
    ok = all(results)
    _lines.append("结果：%s（%d/%d）" % ("全部通过" if ok else "有失败项",
                                        sum(1 for r in results if r), len(results)))
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("\n".join(_lines) + "\n")
    print("\n" + _lines[-1], flush=True)
    return 0 if ok else 2
