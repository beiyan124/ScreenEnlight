# -*- coding: utf-8 -*-
"""
整屏滤镜调色台。

用法：副屏全屏显示五条灰阶，用键盘现场压绿/抬红蓝，边调边看。
因为 LUT 作用在扫描输出前，屏幕上看到的已经是"修正后"的结果——
包括这个调色界面本身。

按键：
  R / G / B      选通道
  ↑ ↓            该通道增益 ±0.02（Shift 加速到 ±0.10）
  [ ]            该通道黑位 ±1（0..64）
  0              重置为中性
  O              对照：临时旁路 LUT
  Enter          保存      Esc  取消（还原进来时的 LUT）
"""

import copy

import tkinter as tk

from . import gamma

FONT = ("Microsoft YaHei UI", 12)
FONT_S = ("Microsoft YaHei UI", 10)
FONT_T = ("Microsoft YaHei UI", 14, "bold")

BANDS = [0, 64, 128, 192, 255]
BAND_LABEL = ["0%", "25%", "50%", "75%", "100%"]
PANEL_H = 168
CH = ["R", "G", "B"]
CH_COLOR = ["#ff6b6b", "#6bd97a", "#6ba8ff"]


class FilterCalibrator(object):
    def __init__(self, mon, params, master=None):
        self.mon = mon
        self.p = copy.deepcopy(params)
        self.p["enabled"] = True
        self.sel = 1                      # 默认选绿通道（偏绿最常见）
        self.bypass = False
        self.saved = False
        self._orig = gamma.read(mon)

        self.root = tk.Toplevel(master) if master is not None else tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry("%dx%d+%d+%d" % (mon.width, mon.height,
                                            mon.rect[0], mon.rect[1]))
        self.canvas = tk.Canvas(self.root, bg="#000000", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        self._draw_bands()
        self._draw_panel()
        self._apply()

        for k in "rgbRGB":
            self.root.bind(k, self._sel_ch)
        self.root.bind("<Up>", lambda e: self._gain(+0.02))
        self.root.bind("<Down>", lambda e: self._gain(-0.02))
        self.root.bind("<Shift-Up>", lambda e: self._gain(+0.10))
        self.root.bind("<Shift-Down>", lambda e: self._gain(-0.10))
        self.root.bind("[", lambda e: self._bump_off(-1))
        self.root.bind("]", lambda e: self._bump_off(+1))
        self.root.bind("0", lambda e: self._reset())
        self.root.bind("o", lambda e: self._toggle_bypass())
        self.root.bind("O", lambda e: self._toggle_bypass())
        self.root.bind("<Return>", lambda e: self._close(True))
        self.root.bind("<Escape>", lambda e: self._close(False))
        self.root.focus_force()
        self.root.after(60, self.root.focus_force)

    # ------------------------------------------------------------- 绘制
    def _draw_bands(self):
        w, h = self.mon.width, self.mon.height
        top = h - PANEL_H
        bh = top / float(len(BANDS))
        for i, v in enumerate(BANDS):
            y0 = i * bh
            g = "#%02x%02x%02x" % (v, v, v)
            self.canvas.create_rectangle(0, y0, w, y0 + bh + 1, fill=g, outline="")
            fg = "#111111" if v > 120 else "#bbbbbb"
            self.canvas.create_text(24, y0 + 18, anchor="nw", text=BAND_LABEL[i],
                                    fill=fg, font=FONT_S)

    def _draw_panel(self):
        w, h = self.mon.width, self.mon.height
        y0 = h - PANEL_H
        c = self.canvas
        c.create_rectangle(0, y0, w, h, fill="#111111", outline="")
        c.create_text(28, y0 + 16, anchor="nw", fill="#ffffff", font=FONT_T,
                      text="整屏滤镜 · 调色")
        c.create_text(w - 28, y0 + 18, anchor="ne", fill="#8a8a8a", font=FONT_S,
                      text="目标：五条灰阶都变成「没有绿味」的中性灰")

        self._v_items = []
        x = 28
        card_w, gap = 380, 20
        for i in range(3):
            c.create_rectangle(x, y0 + 54, x + card_w, y0 + 96, outline="#333333",
                               fill="#1b1b1b", tags="sel%d" % i)
            c.create_text(x + 14, y0 + 64, anchor="nw", text=CH[i], fill=CH_COLOR[i],
                          font=FONT_T)
            it = c.create_text(x + 46, y0 + 66, anchor="nw", text="", fill="#e8e8e8",
                               font=FONT)
            self._v_items.append(it)
            x += card_w + gap

        c.create_text(28, y0 + 112, anchor="nw", fill="#9a9a9a", font=FONT_S,
                      text="① 暗部发绿 → 选 R、B，按 ] 抬黑位　"
                           "② 亮部发绿 → 选 G，按 ↓ 降增益　"
                           "③ R/G/B 选通道 · ↑↓ 增益 · [ ] 黑位 · 0 重置 · "
                           "O 对照 · Enter 保存 · Esc 取消")
        self._hint = c.create_text(w - 28, y0 + 112, anchor="ne", fill="#c9a227",
                                   font=FONT_S, text="")
        self._refresh_text()

    def _refresh_text(self):
        for i, it in enumerate(self._v_items):
            self.canvas.itemconfig(
                it, text="增益 %.2f    黑位 +%d"
                         % (self.p["gain"][i], int(round(self.p["offset"][i]))))
            self.canvas.itemconfig("sel%d" % i,
                                   outline="#ffffff" if i == self.sel else "#333333",
                                   width=2 if i == self.sel else 1)
        self.canvas.itemconfig(
            self._hint, text="已旁路（看到的是原始画面）" if self.bypass else "")

    # ------------------------------------------------------------- 动作
    def _sel_ch(self, e):
        self.sel = "rgb".index(e.char.lower())
        self._refresh_text()

    def _gain(self, dv):
        self.p["gain"][self.sel] = max(0.20, min(1.50,
                                                self.p["gain"][self.sel] + dv))
        self._refresh_text()
        self._apply()

    def _bump_off(self, dv):
        self.p["offset"][self.sel] = max(0.0, min(64.0,
                                                 self.p["offset"][self.sel] + dv))
        self._refresh_text()
        self._apply()

    def _reset(self):
        self.p["gain"] = [1.0, 1.0, 1.0]
        self.p["offset"] = [0.0, 0.0, 0.0]
        self._refresh_text()
        self._apply()

    def _toggle_bypass(self):
        self.bypass = not self.bypass
        if self.bypass:
            gamma.restore(self.mon)
        else:
            self._apply()
        self._refresh_text()

    def _apply(self):
        if self.bypass:
            return
        ok, err = gamma.apply_params(self.mon, self.p)
        if not ok:
            self.canvas.itemconfig(self._hint,
                                   text="写入 LUT 失败 err=%s（可能被驱动限制）" % err)

    def _close(self, save):
        self.saved = save
        if save:
            self.p["enabled"] = True
            gamma.apply_params(self.mon, self.p)
        else:
            if self._orig is not None:
                gamma.write(self.mon, self._orig)
            else:
                gamma.restore(self.mon)
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        if isinstance(self.root, tk.Toplevel):
            self.root.wait_window()
        else:
            self.root.mainloop()
        return self.p if self.saved else None
