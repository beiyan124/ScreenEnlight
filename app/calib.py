# -*- coding: utf-8 -*-
"""
规则采集：选屏 → 黑场定位 → 选颜色 → 估亮度 → 分色阶取样 → 保存配置。

为什么是这个顺序：
  1. 定位只能靠人眼（软件看不到坏点，见 docs/04）
  2. 亮度是分档分析必需的先验 L（否则 k 与 L 无法解耦）
  3. 分色阶取样找出"点在哪一档消失"，结合 L 反解 k（见 sampler.analyze）
"""

try:
    import tkinter as tk
    _TK_ERR = None
except Exception as e:      # 精简版 Python 可能没带 tkinter
    tk = None
    _TK_ERR = str(e)

from . import model, sampler, w32

NO_TK_MSG = ("当前 Python 没有 tkinter，无法启动图形标定。\n"
             "请改用带 tkinter 的 Python（python.org 官方安装包默认包含），"
             "或运行：python -m app.main run 使用已有配置。")

FONT = ("Microsoft YaHei UI", 12)
FONT_S = ("Microsoft YaHei UI", 10)
FONT_B = ("Microsoft YaHei UI", 20, "bold")

LEVELS = {1: 45, 2: 90, 3: 140, 4: 190, 5: 235}
LEVEL_TEXT = {1: "很暗", 2: "偏暗", 3: "中等", 4: "很亮", 5: "刺眼"}

# 注意：颜色掩码是 **BGR** 顺序，必须和 pixels.py 的通道顺序一致，
# 否则红/蓝两个通道的 k/L 会被写反（绿是唯一碰巧能对上的）。
COLORS = {1: ("绿", (0, 1, 0)), 2: ("红", (0, 0, 1)),
          3: ("蓝", (1, 0, 0)), 4: ("白 / 三色都亮", (1, 1, 1))}


def _require_tk():
    if tk is None:
        raise RuntimeError(NO_TK_MSG)


def _new_window(master):
    """有 master 时开 Toplevel（嵌进已有 GUI），否则独立 Tk。"""
    return tk.Toplevel(master) if master is not None else tk.Tk()


def _wait(win):
    if isinstance(win, tk.Toplevel):
        win.wait_window()
    else:
        win.mainloop()


def choose_monitor(mons, default=None, master=None):
    _require_tk()
    if default is None:
        cands = [m for m in mons if not m.primary]
        default = mons.index(cands[0]) if cands else 0

    picked = {"i": None}
    root = _new_window(master)
    root.title("ScreenEnlight · 选择标定目标")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    root.geometry("+160+140")
    if master is not None:
        root.transient(master)
        root.grab_set()

    tk.Label(root, text="在哪块屏上标定坏点？", font=FONT).pack(padx=20, pady=(16, 4))
    tk.Label(root, text="建议选副屏；标定期间请保持这块屏可见",
             font=FONT_S, fg="#666").pack(padx=20, pady=(0, 10))

    def close(i=None):
        picked["i"] = i
        try:
            root.destroy()
        except Exception:
            pass

    for i, m in enumerate(mons):
        mark = "  ← 推荐" if i == default else ""
        tk.Button(root, text="%d. %s%s" % (i + 1, m.label, mark), font=FONT,
                  anchor="w", width=42,
                  command=lambda i=i: close(i)).pack(padx=20, pady=3, fill="x")

    tk.Button(root, text="取消", font=FONT_S,
              command=lambda: close(None)).pack(padx=20, pady=(10, 16), fill="x")
    _wait(root)
    return picked["i"]


class Locator(object):
    """全屏黑场 + 空心取景框。注意：不能用放大镜，坏点不在抓屏内容里。"""

    def __init__(self, mon, master=None):
        _require_tk()
        self.mon = mon
        self.pt = None
        self.level = None
        self.color = None
        self.stage = "locate"
        self.cx = mon.width // 2
        self.cy = mon.height // 2

        self.root = _new_window(master)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        # 注意：Tk 的几何串里 "-1920" 表示「距右边缘 1920」，不是坐标 -1920。
        # 要放到负坐标的副屏上，必须写成 "+-1920"（即 "+%d" % 负值）。
        geo = "%dx%d+%d+%d" % (mon.width, mon.height, mon.rect[0], mon.rect[1])
        self.root.geometry(geo)
        self.canvas = tk.Canvas(self.root, bg="#000000", highlightthickness=0,
                                cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)

        self.frame_id = None
        self.hint_id = None
        self._draw_frame()
        self._draw_hint()

        self.canvas.bind("<Motion>", self._on_motion)
        for k in ("<Left>", "<Right>", "<Up>", "<Down>"):
            self.root.bind(k, self._on_arrow)
            self.root.bind("<Shift-" + k[1:], self._on_arrow_big)
        self.root.bind("<Return>", self._on_enter)
        self.root.bind("<space>", self._on_enter)
        self.root.bind("<Escape>", lambda e: self._finish(None))
        for d in "12345":
            self.root.bind(d, self._on_key)
        self.root.focus_force()
        self.root.lift()
        self.root.after(60, self.root.focus_force)

    # ---------------------------------------------------------- 绘制
    def _draw_frame(self):
        if self.frame_id:
            self.canvas.delete(self.frame_id)
        s = 12
        self.frame_id = self.canvas.create_rectangle(
            self.cx - s, self.cy - s, self.cx + s, self.cy + s,
            outline="#ffffff", width=1)

    def _draw_hint(self):
        if self.hint_id:
            self.canvas.delete(self.hint_id)
        self.hint_id = self.canvas.create_text(
            20, 20, anchor="nw", fill="#9a9a9a", font=FONT_S, justify="left",
            text=("第 1 步 / 定位：把那个点框在方框正中\n"
                  "鼠标移动 · 方向键微调 1px · Shift+方向键 10px\n"
                  "回车确认 · Esc 取消"))

    # ---------------------------------------------------------- 事件
    def _on_motion(self, e):
        if self.stage != "locate":
            return
        self.cx, self.cy = int(e.x), int(e.y)
        self._draw_frame()

    def _nudge(self, dx, dy):
        self.cx = max(0, min(self.mon.width - 1, self.cx + dx))
        self.cy = max(0, min(self.mon.height - 1, self.cy + dy))
        self._draw_frame()

    def _on_arrow(self, e):
        if self.stage != "locate":
            return
        step = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}[e.keysym]
        self._nudge(*step)

    def _on_arrow_big(self, e):
        if self.stage != "locate":
            return
        step = {"Left": (-10, 0), "Right": (10, 0),
                "Up": (0, -10), "Down": (0, 10)}[e.keysym]
        self._nudge(*step)

    def _on_enter(self, e=None):
        if self.stage == "locate":
            self.pt = (self.cx, self.cy)
            self.stage = "color"
            self._ask_color()
        elif self.stage == "color":
            self._pick_color(1)
        elif self.stage == "level":
            self._pick_level(3)

    def _on_key(self, e):
        n = int(e.char)
        if self.stage == "color":
            self._pick_color(n)
        elif self.stage == "level":
            self._pick_level(n)

    # ---------------------------------------------------------- 提问
    def _panel_origin(self):
        """把提问面板放到离坏点最远的角落，别挡住那个点。"""
        w, h = 400, 200
        x = 40 if self.pt[0] > self.mon.width // 2 else self.mon.width - w - 40
        y = 40 if self.pt[1] > self.mon.height // 2 else self.mon.height - h - 40
        return x, y, w, h

    def _draw_panel(self, step, title, options):
        self.canvas.delete("panel")
        x, y, w, h = self._panel_origin()
        self.canvas.create_rectangle(x, y, x + w, y + h, fill="#141414",
                                     outline="#3a3a3a", tags="panel")
        self.canvas.create_text(x + 18, y + 16, anchor="nw", text=step,
                                fill="#777777", font=FONT_S, tags="panel")
        self.canvas.create_text(x + 18, y + 42, anchor="nw", text=title,
                                fill="#f0f0f0", font=FONT, tags="panel")
        yy = y + 84
        for key, label in options:
            self.canvas.create_rectangle(x + 18, yy, x + 46, yy + 26,
                                         outline="#565656", tags="panel")
            self.canvas.create_text(x + 32, yy + 13, text=str(key),
                                    fill="#f0f0f0", font=FONT_S, tags="panel")
            self.canvas.create_text(x + 58, yy + 13, anchor="w", text=label,
                                    fill="#cfcfcf", font=FONT_S, tags="panel")
            yy += 32

    def _ask_color(self):
        self._draw_panel("第 2 步 / 4", "这个点是什么颜色？",
                         [(k, "%s" % v[0]) for k, v in COLORS.items()])

    def _ask_level(self):
        self._draw_panel("第 3 步 / 4", "在纯黑背景上，这个点有多亮？",
                         [(k, v) for k, v in LEVEL_TEXT.items()])

    def _pick_color(self, n):
        if n not in COLORS:
            return
        self.color = n
        self.stage = "level"
        self._ask_level()

    def _pick_level(self, n):
        if n not in LEVELS:
            return
        self.level = n
        self._finish(True)

    def _finish(self, ok):
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        _wait(self.root)
        if self.pt is None or self.level is None or self.color is None:
            return None
        return self.pt, self.color, self.level


def build_defect(pt, res):
    """把分档分析结果写成 Defect（通道顺序 BGR）。"""
    channel = res["channel"]
    chans = [0, 1, 2] if channel is None else [channel]
    k = [1.0, 1.0, 1.0]
    L = [0.0, 0.0, 0.0]
    for c in chans:
        k[c] = res["k"]
        L[c] = res["L"]

    if res["k"] < 0.15:
        cls, theta = "stuck_on", 0.22
    elif res["k"] < 0.5:
        cls, theta = "partial", 0.16
    else:
        cls, theta = "mura", 0.10

    return model.Defect(x=pt[0], y=pt[1], cls=cls, k=k, L=L,
                        kernel="auto", patch=5, theta=theta).clamp()


def calibrate(mons=None, doc=None, default_index=None, master=None):
    """返回 dict(profile, doc, run_now, defect)；取消返回 None。"""
    mons = mons or w32.list_monitors()
    doc = doc or model.load()
    if not mons:
        print("没有检测到显示器")
        return None

    idx = default_index
    if idx is None:
        idx = choose_monitor(mons, master=master)
    if idx is None:
        return None
    mon = mons[idx]

    print("标定目标：%s" % mon.label)
    print("第 1 步：全屏黑场里把那个点框在方框正中，回车确认。")

    res = Locator(mon, master=master).run()
    if res is None:
        print("已取消")
        return None

    pt, color, level = res
    mask = COLORS[color][1]
    channel = None if mask == (1, 1, 1) else mask.index(1)
    prior_L = float(LEVELS[level])

    print("第 2 步：分色阶取样（灰度 5 档 + %s 5 档），每档按 1~4 回答。"
          % sampler.CH_NAME[channel])

    s = sampler.RampSampler(mon, pt[0], pt[1], channel, prior_L, master=master)
    out = s.run()
    if out is None:
        print("已放弃（未保存）")
        return None

    d = build_defect(pt, out)
    prof = doc.find(mon) or model.profile_from_monitor(mon)
    prof.label = mon.label
    prof.native = {"w": mon.width, "h": mon.height, "hz": mon.hz}

    replaced = False
    for i, old in enumerate(prof.defects):
        if abs(old.x - d.x) <= 2 and abs(old.y - d.y) <= 2:
            prof.defects[i] = d
            replaced = True
            break
    if not replaced:
        prof.defects.append(d)

    doc.upsert(prof)
    path = model.save(doc)

    print("分析：%s" % out["verdict"])
    print("  k=%.2f  L=%.0f  消失档位=%s  →  %s"
          % (out["k"], out["L"], out["v_star"], out["mode_text"]))
    print("已%s (%d, %d)  →  %s"
          % ("替换" if replaced else "记录", d.x, d.y, path))
    if out["warnings"]:
        print("注意：%s" % "；".join(out["warnings"]))

    return {"profile": prof, "doc": doc, "run_now": s.run_now, "defect": d}


def strobe(mon, defects, minutes=15, master=None):
    """
    像素唤醒：在坏点位置以约 14Hz 循环刷 R/G/B/W/K。
    卡在中间态的液晶分子有机会被重新驱动回来，成本极低，应该先试。
    """
    _require_tk()
    import time as _t

    root = _new_window(master)
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry("%dx%d+%d+%d" % (mon.width, mon.height, mon.rect[0], mon.rect[1]))
    canvas = tk.Canvas(root, bg="#000000", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    colors = ["#ff0000", "#00ff00", "#0000ff", "#ffffff", "#000000"]
    ids = []
    for d in defects:
        ids.append(canvas.create_rectangle(d.x - 20, d.y - 20, d.x + 20, d.y + 20,
                                           fill="#000000", outline=""))
    tip = canvas.create_text(24, 24, anchor="nw", fill="#777", font=FONT_S,
                             text="像素唤醒中…  Esc 退出")

    state = {"i": 0, "t": _t.time()}

    def tick():
        try:
            if not canvas.winfo_exists():
                return
        except Exception:
            return
        col = colors[state["i"] % len(colors)]
        state["i"] += 1
        for i in ids:
            canvas.itemconfig(i, fill=col)
        left = minutes * 60 - (_t.time() - state["t"])
        if left <= 0:
            root.destroy()
            return
        canvas.itemconfig(tip, text="像素唤醒中… 剩 %d:%02d   Esc 退出"
                          % (int(left) // 60, int(left) % 60))
        root.after(70, tick)

    root.bind("<Escape>", lambda e: root.destroy())
    root.focus_force()
    root.after(60, root.focus_force)
    tick()
    _wait(root)


def uitest(mon):
    """不开人工交互，验证全屏窗能否正确落在目标屏（尤其是负坐标的副屏）。"""
    _require_tk()
    import time as _t
    loc = Locator(mon)
    geo1 = loc.root.winfo_geometry()
    loc.cx, loc.cy = loc.mon.width // 3, loc.mon.height // 3
    loc.pt = (loc.cx, loc.cy)
    loc._draw_frame()
    loc.root.update()
    loc._ask_color()
    loc.root.update()
    loc.stage = "level"
    loc._ask_level()
    loc.root.update()
    _t.sleep(0.15)
    loc.root.update()
    loc.root.destroy()

    s = sampler.RampSampler(mon, mon.width // 3, mon.height // 3, 1, 190.0)
    s._apply_step()
    s.root.update()
    geo2 = s.root.winfo_geometry()
    _t.sleep(0.30)              # 等窗口真正上屏 + 邻域测量定时器到期
    s.root.update()
    ring_dark = getattr(s, "_last_ring", (None, 0))

    class _Ev(object):
        char = "1"

    s._on_answer(_Ev())
    s.root.update()
    s._on_answer(_Ev())         # 进到第 3 档（灰度 128）
    s.root.update()
    _t.sleep(0.30)
    s.root.update()
    ring_mid = getattr(s, "_last_ring", (None, 0))

    s._on_answer(_Ev())
    s.root.update()
    _t.sleep(0.12)
    s.root.update()
    s.root.destroy()

    # 走完全部档位，验证汇总页与结果对象（全部回答"更亮" → 应判完全卡死）
    s2 = sampler.RampSampler(mon, mon.width // 3, mon.height // 3, 1, 190.0)

    class _Ev2(object):
        char = "2"

    for _ in range(len(s2.steps)):
        s2.root.update()
        s2._on_answer(_Ev2())
    s2.root.update()
    flow = getattr(s2, "result", None)
    s2._close(True, False)
    try:
        s2.root.update()
        s2.root.destroy()
    except Exception:
        pass

    return {"locator": geo1, "sampler": geo2,
            "ring_dark": ring_dark, "ring_mid": ring_mid,
            "flow": flow}
