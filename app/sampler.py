# -*- coding: utf-8 -*-
"""
分色阶取样 + 邻域分析。

界面（全屏，副屏上）：
  ┌───────────────────────────────────────────────────────┐
  │ 分色阶取样 · 绿色通道 · 4/10        当前 128     Esc  │
  │  R ██████████████████████████████████████████████     │
  │  G ██████████████████████████████████████████████  ▮  │
  │  B ██████████████████████████████████████████████     │
  │  灰 █████████████████████████████████████████████     │
  │  实测邻域 (128,128,128) · 均匀度 好                    │
  │  [1] 看不见   [2] 比背景亮   [3] 比背景暗   [4] 偏色  │
  └───────────────────────────────────────────────────────┘
  背景整屏 = 当前档位色（坏点就在里面，靠肉眼判断）

关键：坏点的位置是固定的，所以"换档"必须换**整屏底色**，
      色阶条只作为参照与进度显示，不是拿来点的。
"""

try:
    import tkinter as tk
except Exception:           # 精简版 Python 可能没带 tkinter
    tk = None

from . import w32

FONT = ("Microsoft YaHei UI", 12)
FONT_S = ("Microsoft YaHei UI", 10)
FONT_T = ("Microsoft YaHei UI", 13, "bold")
FONT_BIG = ("Microsoft YaHei UI", 16)

GRAY_LEVELS = [0, 64, 128, 192, 255]
CHAN_LEVELS = [0, 64, 128, 192, 255]

CH_NAME = {0: "蓝色", 1: "绿色", 2: "红色", None: "三色（白点）"}
CH_HEX = {0: "B", 1: "G", 2: "R", None: "灰"}

ANSWERS = [("1", "看不见", "invisible"), ("2", "比背景亮", "brighter"),
           ("3", "比背景暗", "darker"), ("4", "偏色", "tint")]

STRIP_H = 196
PAD = 24
BAR_X0 = 64
BAR_H = 20
BAR_Y0 = 52
BAR_GAP = 9


def bgr_hex(c):
    b, g, r = c
    return "#%02x%02x%02x" % (int(r), int(g), int(b))


def luma(c):
    b, g, r = c
    return 0.114 * b + 0.587 * g + 0.299 * r


class RampSampler(object):
    def __init__(self, mon, x, y, channel, prior_L, master=None):
        if tk is None:
            raise RuntimeError("当前 Python 没有 tkinter，无法启动取样界面")
        self.mon = mon
        self.dx, self.dy = x, y
        self.channel = channel          # 0=B 1=G 2=R None=三色
        self.prior_L = prior_L
        self.samples = []
        self.warnings = []
        self.run_now = False
        self.saved = False
        self._aborted = False

        self.steps = []
        for v in GRAY_LEVELS:
            self.steps.append(("gray", v, (v, v, v)))
        for v in CHAN_LEVELS:
            c = [0, 0, 0]
            if channel is None:
                c = [v, v, v]
            else:
                c[channel] = v
            self.steps.append(("chan", v, tuple(c)))
        self.i = 0

        self.root = tk.Toplevel(master) if master is not None else tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry("%dx%d+%d+%d" % (mon.width, mon.height,
                                            mon.rect[0], mon.rect[1]))
        self.canvas = tk.Canvas(self.root, bg="#000000", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        for k in "1234":
            self.root.bind(k, self._on_answer)
        self.root.bind("<Left>", lambda e: self._back())
        self.root.bind("<BackSpace>", lambda e: self._back())
        self.root.bind("<Escape>", self._on_abort)
        self.root.focus_force()
        self.root.after(60, self.root.focus_force)

        self._draw_strip_once()
        self._apply_step()

    # ------------------------------------------------------------ 布局
    def _strip_top(self):
        if self.dy > self.mon.height * 0.6:
            return 0
        return self.mon.height - STRIP_H

    def _draw_strip_once(self):
        y0 = self._strip_top()
        w = self.mon.width
        c = self.canvas
        c.create_rectangle(0, y0, w, y0 + STRIP_H, fill="#101010", outline="", tags="ui")
        c.create_text(PAD, y0 + 14, anchor="nw", fill="#f0f0f0", font=FONT_T,
                      text="分色阶取样", tags="ui")

        bars = [("R", lambda t: (0, 0, int(t * 255))),
                ("G", lambda t: (0, int(t * 255), 0)),
                ("B", lambda t: (int(t * 255), 0, 0)),
                ("灰", lambda t: (int(t * 255),) * 3)]
        x1 = w - PAD
        n = 64
        seg = (x1 - BAR_X0) / float(n)
        for bi, (label, fn) in enumerate(bars):
            by = y0 + BAR_Y0 + bi * (BAR_H + BAR_GAP)
            c.create_text(PAD, by + BAR_H // 2, anchor="w", fill="#b9b9b9",
                          font=FONT_S, text=label, tags="ui")
            for s in range(n):
                col = bgr_hex(fn(s / float(n - 1)))
                c.create_rectangle(BAR_X0 + s * seg, by,
                                   BAR_X0 + (s + 1) * seg + 1, by + BAR_H,
                                   fill=col, outline="", tags="ui")
            c.create_rectangle(BAR_X0, by, x1, by + BAR_H, outline="#2a2a2a",
                               tags="ui")

        oy = y0 + STRIP_H - 26
        ox = PAD
        for key, label, _ in ANSWERS:
            c.create_rectangle(ox, oy - 13, ox + 22, oy + 9, outline="#4a4a4a", tags="ui")
            c.create_text(ox + 11, oy - 2, text=key, fill="#e8e8e8",
                          font=FONT_S, tags="ui")
            c.create_text(ox + 30, oy - 2, anchor="w", text=label, fill="#cfcfcf",
                          font=FONT_S, tags="ui")
            ox += 150

        self._txt_prog = c.create_text(w - PAD, y0 + 16, anchor="ne", fill="#9a9a9a",
                                       font=FONT_S, text="", tags="ui")
        self._txt_meas = c.create_text(PAD, y0 + STRIP_H - 58, anchor="nw",
                                       fill="#8a8a8a", font=FONT_S, text="", tags="ui")

    def _marker(self, kind, v):
        self.canvas.delete("mark")
        y0 = self._strip_top()
        if kind == "gray":
            bi = 3
        else:
            bi = {0: 2, 1: 1, 2: 0}.get(self.channel, 3)
        by = y0 + BAR_Y0 + bi * (BAR_H + BAR_GAP)
        x1 = self.mon.width - PAD
        t = v / 255.0
        x = BAR_X0 + t * (x1 - BAR_X0)
        self.canvas.create_line(x, by - 5, x, by + BAR_H + 5, fill="#ffffff",
                                width=2, tags="mark")
        self.canvas.create_text(x, by - 14, text=str(v), fill="#ffffff",
                                font=FONT_S, tags="mark")

    # ------------------------------------------------------------ 步进
    def _apply_step(self):
        self._cancel_pending()
        kind, v, color = self.steps[self.i]
        self.canvas.configure(bg=bgr_hex(color))
        self._marker(kind, v)
        label = "灰度" if kind == "gray" else CH_NAME[self.channel]
        self.canvas.itemconfig(
            self._txt_prog,
            text="%s · 第 %d/%d 档 · 当前 %d · Esc 取消"
                 % (label, self.i + 1, len(self.steps), v))
        self.canvas.itemconfig(self._txt_meas, text="邻域分析中…")
        # 先让窗口真正画到屏上，再抓屏；否则抓到的是身后的桌面
        self._pending = self.root.after(120, self._measure)

    def _cancel_pending(self):
        if getattr(self, "_pending", None):
            try:
                self.root.after_cancel(self._pending)
            except Exception:
                pass
            self._pending = None

    def _measure(self):
        self._pending = None
        kind, v, color = self.steps[self.i]
        mean, spread = self._ring()
        self._last_ring = (mean, spread)
        if mean is None:
            self.canvas.itemconfig(self._txt_meas, text="邻域取样失败（抓屏被挡）")
            return
        mb, mg, mr = [int(round(x)) for x in mean]
        uniform = "好" if spread <= 12 else "差（该区域有别的窗口/图案）"
        self.canvas.itemconfig(
            self._txt_meas,
            text="实测邻域 R%d G%d B%d · 均匀度 %s" % (mr, mg, mb, uniform))
        expect = color
        dev = max(abs(mean[0] - expect[0]), abs(mean[1] - expect[1]),
                  abs(mean[2] - expect[2]))
        if dev > 14:
            msg = "第 %d 档测到的背景与设定值差 %d，可能被遮挡" % (v, int(dev))
            if msg not in self.warnings:
                self.warnings.append(msg)
        if spread > 12:
            msg = "第 %d 档背景不纯净（spread=%d）" % (v, spread)
            if msg not in self.warnings:
                self.warnings.append(msg)

    def _ring(self):
        """临近分析：取坏点外围 6~7 像素的环，算均值与均匀度。"""
        cap = w32.ScreenCapture()
        try:
            sx, sy = self.mon.to_screen(self.dx - 7, self.dy - 7)
            buf, stride = cap.grab(sx, sy, 15, 15)
            if buf is None:
                return None, 0
            vals = []
            for j in range(15):
                for i in range(15):
                    if max(abs(i - 7), abs(j - 7)) >= 6:
                        o = j * stride + i * 4
                        vals.append((buf[o], buf[o + 1], buf[o + 2]))
        finally:
            cap.close()
        n = len(vals)
        mean = tuple(sum(v[k] for v in vals) / float(n) for k in range(3))
        spread = max(max(v[k] for v in vals) - min(v[k] for v in vals)
                     for k in range(3))
        return mean, spread

    def _on_answer(self, e):
        if self.i >= len(self.steps):      # 已经到结果页，忽略残留的数字键
            return
        self._cancel_pending()
        kind, v, color = self.steps[self.i]
        ans = dict((k, a) for k, _, a in ANSWERS)[e.char]
        if self.i >= len(self.samples):
            self.samples.append((kind, v, ans))
        else:
            self.samples[self.i] = (kind, v, ans)
        self.i += 1
        if self.i >= len(self.steps):
            self._finish_sampling()
            return
        self._apply_step()

    def _back(self):
        if self.i > 0:
            self._cancel_pending()
            self.i -= 1
            if len(self.samples) > self.i:
                self.samples.pop()
            self._apply_step()

    def _on_abort(self, _e=None):
        self._cancel_pending()
        self._aborted = True
        self.root.destroy()

    # ------------------------------------------------------------ 收尾
    def _finish_sampling(self):
        self._cancel_pending()
        result = analyze(self.samples, self.channel, self.prior_L, self.warnings)
        self.result = result
        self._draw_summary(result)

    def _draw_summary(self, r):
        for k in "1234":
            try:
                self.root.unbind(k)
            except Exception:
                pass
        for k in ("<Left>", "<BackSpace>"):
            try:
                self.root.unbind(k)
            except Exception:
                pass
        c = self.canvas
        c.delete("all")
        c.configure(bg="#0d0d0d")
        w = self.mon.width
        lines = [
            ("分析结果", FONT_BIG, "#ffffff", 90),
            ("", FONT_S, "#888888", 34),
            ("位置            (%d, %d)" % (self.dx, self.dy), FONT, "#d0d0d0", 34),
            ("通道            %s" % CH_NAME[self.channel], FONT, "#d0d0d0", 34),
            ("消失档位        %s" % ("未出现" if r["v_star"] is None else str(r["v_star"])),
             FONT, "#d0d0d0", 34),
            ("响应系数 k      %.2f" % r["k"], FONT, "#d0d0d0", 34),
            ("泄漏电平 L      %.0f" % r["L"], FONT, "#d0d0d0", 34),
            ("", FONT_S, "#888888", 34),
            (r["verdict"], FONT_T, r["color"], 40),
            ("", FONT_S, "#888888", 34),
            ("可完全消除的内容亮度：≥ %.0f" % r["L"], FONT, "#d0d0d0", 34),
            ("可用的修复方式：%s" % r["mode_text"], FONT, "#d0d0d0", 34),
            ("", FONT_S, "#888888", 34),
        ]
        y = 100
        for text, font, fill, dy in lines:
            if text:
                c.create_text(90, y, anchor="w", text=text, font=font, fill=fill)
            y += dy

        if self.warnings:
            c.create_text(90, y + 6, anchor="w", fill="#c9a227", font=FONT_S,
                          text="※ " + "；".join(self.warnings[:3]))

        c.create_text(90, self.mon.height - 90, anchor="w", fill="#ffffff", font=FONT_T,
                      text="[回车] 保存并开始套用    [S] 只保存    [Esc] 放弃")
        c.create_text(w - 90, self.mon.height - 90, anchor="e", fill="#6a6a6a",
                      font=FONT_S, text="副屏 · %s" % self.mon.label)

        self.root.bind("<Return>", lambda e: self._close(True, True))
        self.root.bind("s", lambda e: self._close(True, False))
        self.root.bind("S", lambda e: self._close(True, False))
        self.root.bind("<Escape>", lambda e: self._close(False, False))

    def _close(self, save, run_now):
        self.saved = save
        self.run_now = run_now
        self.root.destroy()

    def run(self):
        if isinstance(self.root, tk.Toplevel):
            self.root.wait_window()
        else:
            self.root.mainloop()
        if self._aborted or not getattr(self, "result", None):
            return None
        if not self.saved:
            return None
        return self.result


def analyze(samples, channel, prior_L, warnings):
    """由分档观察反推 k / L，并给出结论。"""
    chan = [(v, a) for (kind, v, a) in samples if kind == "chan"]
    gray = [(v, a) for (kind, v, a) in samples if kind == "gray"]

    def vanish(lst):
        for v, a in sorted(lst):
            if a in ("invisible", "darker"):
                return v
        return None

    v_star = vanish(chan)
    if v_star is None:
        v_star = vanish(gray)

    if v_star is None:
        k = 0.02
        L = max(prior_L, 200.0)
    elif v_star <= 0:
        k = 1.0
        L = 0.0
    else:
        k = 1.0 - prior_L / float(v_star)
        if k < 0.03:
            k = 0.03
            L = float(v_star)          # 信任分档结果，推翻先验
        else:
            L = prior_L
    k = max(0.02, min(1.0, k))
    L = max(0.0, min(255.0, L))

    if k < 0.15:
        verdict = "完全卡死：这个像素对驱动几乎没有响应，软件改不了它"
        color = "#e2725b"
        mode_text = "掩蔽（把边缘摊平，不能消除）"
    elif k < 0.5:
        verdict = "部分卡死：能补偿一部分，暗背景上仍有残留"
        color = "#d9a441"
        mode_text = "预补偿 + 掩蔽"
    else:
        verdict = "基本可补偿：大部分内容下能真正还原"
        color = "#7fb069"
        mode_text = "预补偿"

    return {"k": k, "L": L, "v_star": v_star, "verdict": verdict,
            "color": color, "mode_text": mode_text,
            "warnings": warnings, "channel": channel}
