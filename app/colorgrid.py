# -*- coding: utf-8 -*-
"""
颜色标定 · 多色盘网格。

三个色盘（三个切面族），每个 16 层，每层 32×20 = 640 个色块：
    色盘1（按 1）：R × G 平面，B 固定 —— 找"偏绿的中间调"
    色盘2（按 2）：G × B 平面，R 固定 —— 找"暗部发绿"
    色盘3（按 3）：R × B 平面，G 固定 —— 找"高亮发绿"

共 48 页、30720 个采样位置；配合 Shift 精调可覆盖到单级。

操作：
    方向键        移动光标
    Shift+方向键  当前格两个轴各 ±1
    PgUp / PgDn   换层（±1）      Shift 版不加速（层已经是 17 级）
    1 / 2 / 3     切换色盘
    Enter         标记原色 → 再 Enter 确认目标色（立即拟合 + 立即生效）
    Backspace     撤销上一次标记（曲线一起回退）
    Esc           完成（已做的修改保留）

每标记一次，会立刻：
    ① 重新拟合并写进显卡查表（整屏立刻变化）
    ② 弹出"改前 / 改后"对比块，并把影响区间写出来
"""

import tkinter as tk

from . import colorfit, gamma

FONT = ("Microsoft YaHei UI", 12)
FONT_S = ("Microsoft YaHei UI", 10)
FONT_T = ("Microsoft YaHei UI", 15, "bold")
FONT_BIG = ("Microsoft YaHei UI", 18, "bold")

NCOL, NROW = 32, 20
NSLICE = 16
TOP_H = 108
BOT_H = 170

MODES = [
    ("R × G", "B 固定"),
    ("G × B", "R 固定"),
    ("R × B", "G 固定"),
]


def _clamp(v):
    return 0 if v < 0 else (255 if v > 255 else v)


def _lvl(i, n):
    return int(round(i * 255.0 / (n - 1)))


class ColorGrid(object):
    def __init__(self, mon, params, master=None):
        self.mon = mon
        self.params = params
        base = colorfit.curves_from_ramp(params.get("ramp"))
        if base is None:
            base = colorfit.curves_from_params(params)
        self.stack = [base]
        self.anchors = []
        self.prev_curves = None
        self.last_report = None

        self.mode = 0
        self.slice = 8
        self.cx, self.cy = NCOL // 2, NROW // 2
        self.fa = self.fb = self.fs = 0
        self.stage = "browse"
        self.pending = None
        self.done = False

        self.root = tk.Toplevel(master) if master is not None else tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry("%dx%d+%d+%d" % (mon.width, mon.height,
                                            mon.rect[0], mon.rect[1]))
        self.canvas = tk.Canvas(self.root, bg="#000000", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        gw = mon.width
        gh = mon.height - TOP_H - BOT_H
        self.cell_w = gw / float(NCOL)
        self.cell_h = gh / float(NROW)

        self._draw_chrome()
        self._draw_grid()
        self._refresh()

        for k, d in (("<Left>", (-1, 0)), ("<Right>", (1, 0)),
                     ("<Up>", (0, -1)), ("<Down>", (0, 1))):
            self.root.bind(k, lambda e, d=d: self._move(*d))
            self.root.bind("<Shift-" + k[1:], lambda e, d=d: self._fine(*d))
        self.root.bind("<Prior>", lambda e: self._slice(+1))
        self.root.bind("<Next>", lambda e: self._slice(-1))
        for i, k in enumerate("123"):
            self.root.bind(k, lambda e, i=i: self._set_mode(i))
        self.root.bind("<Return>", self._enter)
        self.root.bind("<Escape>", self._finish)
        self.root.bind("<BackSpace>", self._undo)
        self.root.focus_force()
        self.root.after(60, self.root.focus_force)

    # ------------------------------------------------------------ 取值
    @property
    def curves(self):
        return self.stack[-1]

    def slice_val(self):
        return _clamp(_lvl(self.slice, NSLICE) + self.fs)

    def cell_rgb(self, i, j):
        a = _clamp(_lvl(i, NCOL))
        b = _clamp(_lvl(j, NROW))
        s = _clamp(_lvl(self.slice, NSLICE))
        if self.mode == 0:
            return (a, b, s)
        if self.mode == 1:
            return (s, a, b)
        return (a, s, b)

    def cur_rgb(self):
        a = _clamp(_lvl(self.cx, NCOL) + self.fa)
        b = _clamp(_lvl(self.cy, NROW) + self.fb)
        s = self.slice_val()
        if self.mode == 0:
            return (a, b, s)
        if self.mode == 1:
            return (s, a, b)
        return (a, s, b)

    @staticmethod
    def _hex(c):
        return "#%02x%02x%02x" % tuple(_clamp(v) for v in c)

    @staticmethod
    def _inv(curve, y):
        """在单调曲线上反查：想显示 y，应该送多少。"""
        for x in range(256):
            if curve[x] >= y:
                return x
        return 255

    # ------------------------------------------------------------ 绘制
    def _draw_chrome(self):
        w = self.mon.width
        c = self.canvas
        c.create_rectangle(0, 0, w, TOP_H, fill="#101010", outline="")
        self.t_title = c.create_text(24, 10, anchor="nw", text="", fill="#ffffff",
                                     font=FONT_T)
        self.t_rgb = c.create_text(24, 48, anchor="nw", text="", fill="#ffffff",
                                   font=FONT_BIG)
        self.t_slice = c.create_text(w - 24, 12, anchor="ne", text="", fill="#9a9a9a",
                                     font=FONT_S)
        self.t_state = c.create_text(w - 24, 50, anchor="ne", text="", fill="#c9a227",
                                     font=FONT)

        y0 = self.mon.height - BOT_H
        c.create_rectangle(0, y0, w, self.mon.height, fill="#101010", outline="")
        c.create_rectangle(24, y0 + 14, 144, y0 + 86, outline="#3a3a3a", tags="sw_src")
        c.create_text(158, y0 + 16, anchor="nw", text="原色", fill="#9a9a9a",
                      font=FONT_S)
        self.t_src = c.create_text(158, y0 + 40, anchor="nw", text="", fill="#e8e8e8",
                                   font=FONT)

        c.create_rectangle(340, y0 + 14, 460, y0 + 86, outline="#3a3a3a", tags="sw_dst")
        c.create_text(474, y0 + 16, anchor="nw", text="目标色", fill="#9a9a9a",
                      font=FONT_S)
        self.t_dst = c.create_text(474, y0 + 40, anchor="nw", text="", fill="#e8e8e8",
                                   font=FONT)

        self.t_info = c.create_text(660, y0 + 18, anchor="nw", text="", fill="#b9b9b9",
                                    font=FONT)
        self.t_count = c.create_text(w - 24, y0 + 18, anchor="ne", text="",
                                     fill="#9a9a9a", font=FONT_S)
        c.create_text(24, y0 + 112, anchor="nw", fill="#8a8a8a", font=FONT_S,
                      text="方向键移动 · Shift+方向键 ±1 · PgUp/PgDn 换层 · "
                           "1/2/3 换色盘 · Enter 标记/确认 · Backspace 撤销 · Esc 完成")
        c.create_text(w - 24, y0 + 142, anchor="ne", fill="#6f6f6f", font=FONT_S,
                      text="每次标记都会立即生效；显卡查表是每通道一条曲线，"
                           "同一通道值的其它颜色也会被轻微牵动")

    def _draw_grid(self):
        c = self.canvas
        c.delete("cell")
        for j in range(NROW):
            y0 = TOP_H + j * self.cell_h
            for i in range(NCOL):
                x0 = i * self.cell_w
                c.create_rectangle(x0, y0, x0 + self.cell_w + 1,
                                   y0 + self.cell_h + 1,
                                   fill=self._hex(self.cell_rgb(i, j)),
                                   outline="", tags="cell")
        c.tag_lower("cell")
        c.tag_raise("cur")

    def _draw_cursor(self):
        c = self.canvas
        c.delete("cur")
        x0 = self.cx * self.cell_w
        y0 = TOP_H + self.cy * self.cell_h
        c.create_rectangle(x0, y0, x0 + self.cell_w, y0 + self.cell_h,
                           outline="#000000", width=1, tags="cur")
        c.create_rectangle(x0 + 2, y0 + 2, x0 + self.cell_w - 2,
                           y0 + self.cell_h - 2,
                           outline="#ffffff", width=3, tags="cur")
        if self.stage == "target" and self.pending:
            pi, pj = self._find_cell(self.pending)
            if pi is not None:
                px = pi * self.cell_w
                py = TOP_H + pj * self.cell_h
                c.create_rectangle(px + 5, py + 5, px + self.cell_w - 5,
                                   py + self.cell_h - 5,
                                   outline="#ffd166", width=2, dash=(4, 3), tags="cur")

    def _find_cell(self, rgb):
        for j in range(NROW):
            for i in range(NCOL):
                if self.cell_rgb(i, j) == tuple(rgb):
                    return i, j
        return None, None

    def _refresh(self):
        rgb = self.cur_rgb()
        name, fixed = MODES[self.mode]
        self.canvas.itemconfig(self.t_title,
                               text="颜色标定 · 色盘%d（%s，%s = %d）"
                                    % (self.mode + 1, name, fixed[0], self.slice_val()))
        self.canvas.itemconfig(self.t_rgb, text="R %3d   G %3d   B %3d" % rgb)
        self.canvas.itemconfig(
            self.t_slice,
            text="层 %d/%d  ·  本页 %d 色  ·  1/2/3 换色盘"
                 % (self.slice + 1, NSLICE, NCOL * NROW))
        self.canvas.itemconfig(
            self.t_state,
            text="选目标色：挑一个「看起来对」的色块，Enter 确认"
                 if self.stage == "target" else "Enter 标记当前颜色")

        y0 = self.mon.height - BOT_H
        c = self.canvas
        c.delete("swfill")
        src = tuple(self.pending) if self.pending else rgb
        c.create_rectangle(25, y0 + 15, 143, y0 + 85, fill=self._hex(src),
                           outline="", tags="swfill")
        if self.stage == "target":
            c.create_rectangle(341, y0 + 15, 459, y0 + 85, fill=self._hex(rgb),
                               outline="", tags="swfill")
        c.tag_raise("swfill")
        c.tag_raise("sw_src")
        c.tag_raise("sw_dst")

        self.canvas.itemconfig(self.t_src, text="(%d, %d, %d)" % src)
        self.canvas.itemconfig(
            self.t_dst,
            text="(%d, %d, %d)" % rgb if self.stage == "target" else "—")
        self.canvas.itemconfig(self.t_count,
                               text="已修 %d 处 · 曲线%s"
                                    % (len(self.anchors),
                                       "已改动" if len(self.stack) > 1 else "未改动"))
        self._draw_cursor()

    # ------------------------------------------------------------ 操作
    def _move(self, dx, dy):
        self.cx = max(0, min(NCOL - 1, self.cx + dx))
        self.cy = max(0, min(NROW - 1, self.cy + dy))
        self.fa = self.fb = 0
        self._refresh()

    def _fine(self, dx, dy):
        if dx:
            self.fa = max(-8, min(8, self.fa + dx))
        if dy:
            self.fb = max(-8, min(8, self.fb + dy))
        self._refresh()

    def _slice(self, dv):
        self.slice = max(0, min(NSLICE - 1, self.slice + dv))
        self.fs = 0
        self._draw_grid()
        self._refresh()

    def _set_mode(self, m):
        if 0 <= m <= 2 and m != self.mode:
            self.mode = m
            self._draw_grid()
            self._refresh()

    def _enter(self, _e=None):
        if self.stage == "browse":
            self.pending = self.cur_rgb()
            self.stage = "target"
            self._refresh()
            return

        src, dst = self.pending, self.cur_rgb()
        new, affected = colorfit.apply_anchor(self.curves, src, dst)
        self.prev_curves = self.curves
        self.stack.append(new)
        self.anchors.append((src, dst))
        ramp = colorfit.ramp_from_curves(new)
        gamma.apply_params(self.mon, {"ramp": ramp})

        self.pending = None
        self.stage = "browse"
        self._refresh()
        self._flash(src, dst, self.prev_curves, new, affected)

    def _flash(self, src, dst, old_curves, new_curves, affected):
        """改前 / 改后 对比块 + 曲线前后对比图。"""
        c = self.canvas
        c.delete("flash")
        w, hgt = self.mon.width, self.mon.height
        bw, bh = 980, 268
        x0, y0 = (w - bw) // 2, (hgt - bh) // 2
        c.create_rectangle(x0, y0, x0 + bw, y0 + bh, fill="#141414",
                           outline="#4a4a4a", width=2, tags="flash")

        before = []
        for ch in range(3):
            out_old = old_curves[ch][_clamp(round(src[ch]))]
            before.append(self._inv(new_curves[ch], out_old))

        for i, (lab, col, ox) in enumerate((("改前", before, x0 + 28),
                                            ("改后", list(src), x0 + 224))):
            c.create_text(ox, y0 + 26, anchor="nw", text=lab, fill="#9a9a9a",
                          font=FONT_S, tags="flash")
            c.create_rectangle(ox, y0 + 50, ox + 170, y0 + 170,
                               fill=self._hex(col), outline="#3a3a3a", tags="flash")

        parts = []
        for ch, name in enumerate("RGB"):
            lo, hi, dv = affected[ch]
            if abs(dv) >= 2:
                parts.append("%s %d→%d（%+d）  牵动 %d–%d"
                             % (name, src[ch], dst[ch], dv, lo, hi))
        c.create_text(x0 + 418, y0 + 50, anchor="nw", fill="#e8e8e8", font=FONT,
                      width=264, text="\n".join(parts) or "几乎没变化：目标色选得太接近",
                      tags="flash")

        ch = max(range(3), key=lambda i: abs(affected[i][2]))
        bx, by, bw2, bh2 = x0 + 700, y0 + 50, 250, 128
        c.create_rectangle(bx, by, bx + bw2, by + bh2, outline="#333333",
                           tags="flash")
        for curve, col, wd in ((old_curves[ch], "#7a7a7a", 2),
                               (new_curves[ch], "#ffffff", 2)):
            pts = []
            for i in range(0, 256, 4):
                pts.append(bx + i / 255.0 * bw2)
                pts.append(by + bh2 - curve[i] / 255.0 * bh2)
            c.create_line(*pts, fill=col, width=wd, tags="flash")
        c.create_text(bx - 6, by + bh2, anchor="se", text="0", fill="#6f6f6f",
                      font=FONT_S, tags="flash")
        c.create_text(bx - 6, by + 12, anchor="se", text="255", fill="#6f6f6f",
                      font=FONT_S, tags="flash")
        c.create_text(bx + bw2 / 2, by - 8, anchor="s", fill="#9a9a9a", font=FONT_S,
                      text="%s 通道曲线：灰=改前，白=改后" % "RGB"[ch], tags="flash")

        c.create_text(x0 + 28, y0 + 196, anchor="nw", fill="#7a7a7a", font=FONT_S,
                      text="这就是「改了哪里、牵动了哪里」。曲线越陡的地方说明被压缩得越厉害；"
                           "不满意就按 Backspace 撤销。", tags="flash")
        c.tag_raise("flash")
        self.root.after(2400, lambda: self.canvas.delete("flash"))

    def _undo(self, _e=None):
        if len(self.stack) > 1:
            self.stack.pop()
            self.anchors.pop()
            gamma.apply_params(self.mon, {"ramp": colorfit.ramp_from_curves(self.curves)})
            self._refresh()

    def _finish(self, _e=None):
        if self.stage == "target":
            self.pending = None
            self.stage = "browse"
            self._refresh()
            return
        self.done = True
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        if isinstance(self.root, tk.Toplevel):
            self.root.wait_window()
        else:
            self.root.mainloop()
        if not self.done:
            return None
        return {
            "anchors": self.anchors,
            "ramp": colorfit.ramp_from_curves(self.curves),
            "curves": self.curves,
        }
