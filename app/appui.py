# -*- coding: utf-8 -*-
"""
ScreenEnlight 控制台。

页签：
  整屏滤镜  —— 灰阶曲线 / 颜色映射，两份配置分开存，两个按钮分别应用
  单点修补  —— 个别像素卡死（微型覆盖窗）

约定：
  · 灰阶与映射**互斥**（映射是在灰阶基础上做出来的，同时开会双重校正）
  · 映射曲线是绝对曲线：从 identity 到最终值，已包含当时的灰阶效果
"""

import os
import queue
import time
import tkinter as tk
from tkinter import ttk

from . import (calib, colorfit, colorgrid, engine, filterui, gamma, model,
               paths, stores, tray, w32)

LOG_PATH = paths.log("ui.log")

FONT = ("Microsoft YaHei UI", 10)
FONT_S = ("Microsoft YaHei UI", 9)
FONT_B = ("Microsoft YaHei UI", 11, "bold")
FONT_T = ("Microsoft YaHei UI", 15, "bold")

CLS_TEXT = {
    "stuck_on": "完全卡死（亮点）",
    "partial": "部分卡死",
    "mura": "弱漏/色斑",
    "dead": "暗点",
    "flicker": "闪烁点",
    "unknown": "未判定",
}

IDENTITY = [[i for i in range(256)] for _ in range(3)]


def verdict_of(d):
    k = min(d.k) if d.k else 1.0
    if k < 0.15:
        return "完全卡死：改不了这个像素，只能掩蔽", "#b3402f"
    if k < 0.5:
        return "部分卡死：能补偿一部分，暗背景仍有残留", "#a06a10"
    return "基本可补偿：大部分内容下能真正还原", "#2f6b3a"


class App(object):
    def __init__(self):
        self.doc = model.load()
        self.mons = []
        self.mon = None
        self.prof = None
        self.handle = None
        self.q = queue.Queue()
        self.cmdq = queue.Queue()
        self.tray = None
        self._last_theta = None
        self._in_calib = False
        self._peek_off = False
        self._filter_peek = False
        self._filter_warned = False
        self._closing = False
        self._tick_id = None
        self._fs_timer = 0.0
        self._fh = None
        try:
            os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
            self._fh = open(LOG_PATH, "a", encoding="utf-8")
        except Exception:
            self._fh = None

        if stores.migrate_from_doc(self.doc):
            self.q.put("已把旧的 filter 配置拆成 grayscale.json / mapping.json")

        self.root = tk.Tk()
        self.root.title("ScreenEnlight · 副屏修复")
        self.root.geometry("640x870+120+40")
        self.root.minsize(620, 820)
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_tray)

        self._build()
        self.reload()
        self._restore_at_start()
        self._start_tray()
        self._tick()

    # ---------------------------------------------------------------- 布局
    def _build(self):
        root = self.root
        root.columnconfigure(0, weight=1)

        head = ttk.Frame(root, padding=(18, 12, 18, 4))
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        ttk.Label(head, text="ScreenEnlight", font=FONT_T).grid(row=0, column=0, sticky="w")
        self.pill = tk.Label(head, text="未启用", font=FONT_S, fg="#ffffff",
                             bg="#8a8a8a", padx=10, pady=3)
        self.pill.grid(row=0, column=1, sticky="e")
        ttk.Label(head, text="副屏修复 · 整屏滤镜 / 单点修补",
                  font=FONT_S, foreground="#666").grid(row=1, column=0, sticky="w",
                                                       pady=(2, 0))

        nb = ttk.Notebook(root)
        nb.grid(row=1, column=0, sticky="nsew", padx=18, pady=(6, 4))
        root.rowconfigure(1, weight=1)
        self.nb = nb
        self.tab_f = ttk.Frame(nb, padding=12)
        self.tab_p = ttk.Frame(nb, padding=12)
        nb.add(self.tab_f, text="  整屏滤镜  ")
        nb.add(self.tab_p, text="  单点修补  ")
        self._build_filter_tab()
        self._build_pixel_tab()

        lg = ttk.LabelFrame(root, text=" 运行日志 ", padding=6)
        lg.grid(row=2, column=0, sticky="ew", padx=18, pady=(2, 12))
        lg.columnconfigure(0, weight=1)
        self.log = tk.Text(lg, height=6, font=("Consolas", 9), wrap="word",
                           relief="flat", bg="#fbfbfb", fg="#333")
        self.log.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(lg, command=self.log.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=sb.set, state="disabled")

    def _build_filter_tab(self):
        f = self.tab_f
        f.columnconfigure(0, weight=1)

        self.l_fstate = ttk.Label(f, text="整屏滤镜未启用", font=FONT_B)
        self.l_fstate.grid(row=0, column=0, sticky="w")
        ttk.Label(f, foreground="#666", font=FONT_S, wraplength=560, justify="left",
                  text="改的是显卡输出前的查表：让偏色回到中性。它收不回已经发出的光——"
                       "黑场本身发绿时，黑位会留一点绿。\n"
                       "顺序：先调灰阶，再用「按颜色…」处理仍发绿的具体颜色。两者互斥。"
                  ).grid(row=1, column=0, sticky="w", pady=(6, 8))

        g = ttk.LabelFrame(f, text=" ① 灰阶曲线 · grayscale.json ", padding=10)
        g.grid(row=2, column=0, sticky="ew")
        g.columnconfigure(0, weight=1)
        self.l_gray = ttk.Label(g, text="—", font=FONT_B, wraplength=380,
                                justify="left")
        self.l_gray.grid(row=0, column=0, sticky="w")
        self.b_gray = ttk.Button(g, text="应用灰阶", width=12,
                                 command=lambda: self.set_mode("gray", toggle=True))
        self.b_gray.grid(row=0, column=1, rowspan=2, sticky="e", padx=(8, 0))

        m = ttk.LabelFrame(f, text=" ② 颜色映射 · mapping.json ", padding=10)
        m.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        m.columnconfigure(0, weight=1)
        self.l_map = ttk.Label(m, text="—", font=FONT_B, wraplength=380,
                               justify="left")
        self.l_map.grid(row=0, column=0, sticky="w")
        self.b_map = ttk.Button(m, text="应用映射", width=12,
                                command=lambda: self.set_mode("map", toggle=True))
        self.b_map.grid(row=0, column=1, rowspan=2, sticky="e", padx=(8, 0))

        self.l_mode = ttk.Label(f, text="", font=FONT, foreground="#666")
        self.l_mode.grid(row=4, column=0, sticky="w", pady=(8, 0))

        row = ttk.Frame(f)
        row.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        for i in range(4):
            row.columnconfigure(i, weight=1)
        ttk.Button(row, text="灰阶调色…", command=self.on_gray_calibrate
                   ).grid(row=0, column=0, sticky="ew", padx=(0, 3), ipady=4)
        ttk.Button(row, text="按颜色…", command=self.on_map_grid
                   ).grid(row=0, column=1, sticky="ew", padx=3, ipady=4)
        self.b_fpeek = ttk.Button(row, text="对照", command=self.on_filter_peek,
                                  state="disabled")
        self.b_fpeek.grid(row=0, column=2, sticky="ew", padx=3, ipady=4)
        self.b_clear = ttk.Button(row, text="清除映射", command=self.on_clear_map,
                                  state="disabled")
        self.b_clear.grid(row=0, column=3, sticky="ew", padx=(3, 0), ipady=4)

    def _build_pixel_tab(self):
        p = self.tab_p
        p.columnconfigure(0, weight=1)

        card = ttk.LabelFrame(p, text=" 目标显示器 ", padding=10)
        card.grid(row=0, column=0, sticky="ew")
        card.columnconfigure(0, weight=1)
        self.l_mon = ttk.Label(card, text="—", font=FONT_B, wraplength=540,
                               justify="left")
        self.l_mon.grid(row=0, column=0, sticky="w")
        self.l_def = ttk.Label(card, text="—", font=FONT, wraplength=540,
                               justify="left")
        self.l_def.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.l_verdict = ttk.Label(card, text="—", font=FONT, wraplength=540,
                                   justify="left")
        self.l_verdict.grid(row=2, column=0, sticky="w", pady=(4, 0))

        act = ttk.Frame(p)
        act.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        act.columnconfigure(0, weight=1)
        self.l_tip = ttk.Label(act, text="", font=FONT_S, foreground="#666",
                               wraplength=560, justify="left")
        self.l_tip.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.b_main = ttk.Button(act, text="开始引导（定位 → 采样）",
                                 command=self.on_main)
        self.b_main.grid(row=1, column=0, sticky="ew", ipady=5)
        self.b_stop = ttk.Button(act, text="停止", command=self.on_stop,
                                 state="disabled")
        self.b_stop.grid(row=1, column=1, sticky="e", padx=(8, 0), ipady=5)

        row = ttk.Frame(p)
        row.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        for i in range(4):
            row.columnconfigure(i, weight=1)
        self.b_cal = ttk.Button(row, text="重新采样", command=self.on_calibrate)
        self.b_cal.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.b_wake = ttk.Button(row, text="唤醒 20 分钟", command=self.on_wake)
        self.b_wake.grid(row=0, column=1, sticky="ew", padx=4)
        self.b_peek = ttk.Button(row, text="隐藏补丁", command=self.on_peek,
                                 state="disabled")
        self.b_peek.grid(row=0, column=2, sticky="ew", padx=4)
        self.b_ref = ttk.Button(row, text="刷新", command=self.reload)
        self.b_ref.grid(row=0, column=3, sticky="ew", padx=(4, 0))

        th = ttk.LabelFrame(p, text=" 晕圈强度 ", padding=8)
        th.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        th.columnconfigure(1, weight=1)
        ttk.Button(th, text=" − ", width=3, command=lambda: self.bump_theta(-0.02)
                   ).grid(row=0, column=0)
        self.l_theta = ttk.Label(th, text="0.22", font=FONT_B, anchor="center")
        self.l_theta.grid(row=0, column=1, sticky="ew")
        ttk.Button(th, text=" + ", width=3, command=lambda: self.bump_theta(+0.02)
                   ).grid(row=0, column=2)

    # ---------------------------------------------------------------- 数据
    def _pick(self):
        for m in self.mons:
            p = self.doc.find(m)
            if p and any(d.enabled for d in p.defects):
                return m, p
        cands = [m for m in self.mons if not m.primary]
        m = cands[0] if cands else (self.mons[0] if self.mons else None)
        return m, (self.doc.find(m) if m else None)

    def reload(self):
        self.doc = model.load()
        self.mons = w32.list_monitors()
        self.mon, _ = self._pick()
        self.prof = self.doc.find(self.mon) if self.mon else None
        if not self.mons:
            self.q.put("没有检测到显示器")

        self.l_mon.configure(text=self.mon.label if self.mon else "未检测到显示器")
        self._refresh_filter()
        self._refresh_pixel()
        self._update_pill()

    def _uid(self):
        return self.mon.uid if self.mon else ""

    def _effective_curves(self):
        m = stores.get_map(self._uid())
        if m.get("enabled") and m.get("ramp"):
            c = colorfit.curves_from_ramp(m["ramp"])
            if c:
                return c, "map"
        g = stores.get_gray(self._uid())
        if g.get("enabled"):
            return colorfit.curves_from_params(g), "gray"
        return IDENTITY, "none"

    def _refresh_filter(self):
        g = stores.get_gray(self._uid())
        m = stores.get_map(self._uid())
        on_g, on_m = bool(g.get("enabled")), bool(m.get("enabled"))

        self.l_gray.configure(
            text="R %.2f  G %.2f  B %.2f     黑位 +%d / +%d / +%d"
                 % (g["gain"][0], g["gain"][1], g["gain"][2],
                    g["offset"][0], g["offset"][1], g["offset"][2])
                 if any(abs(v - 1) > 1e-6 for v in g["gain"]) or
                 any(abs(v) > 1e-6 for v in g["offset"])
                 else "未调整（默认中性）")
        self.b_gray.configure(text="停用灰阶" if on_g else "应用灰阶")

        if m.get("ramp"):
            self.l_map.configure(text="%d 处颜色修正" % len(m.get("anchors") or []))
        else:
            self.l_map.configure(text="还没有做颜色映射")
        self.b_map.configure(text="停用映射" if on_m else "应用映射",
                             state="normal" if m.get("ramp") else "disabled")
        self.b_clear.configure(state="normal" if m.get("ramp") else "disabled")
        self.b_fpeek.configure(state="normal" if (on_g or on_m) else "disabled")

        if on_m:
            mode = "当前生效：颜色映射（已包含灰阶的校正）"
        elif on_g:
            mode = "当前生效：灰阶曲线"
        else:
            mode = "当前生效：无（屏幕是原始输出）"
        self.l_mode.configure(text=mode)
        self.l_fstate.configure(
            text="整屏滤镜 · %s" % (self.mon.label if self.mon else "—"))

    def _refresh_pixel(self):
        d = self._first_defect()
        if d is None:
            self.l_def.configure(text="还没有采样记录")
            self.l_verdict.configure(text="点下面的大按钮开始", foreground="#666")
            self.b_main.configure(text="开始引导（定位 → 采样）")
            self.b_wake.configure(state="disabled")
            self.l_tip.configure(
                text="单点修补只对个别坏点有用。整屏偏色请用左边那个页签。")
            return
        self.l_def.configure(text="坏点：%s · 本地坐标 (%d, %d)"
                                 % (CLS_TEXT.get(d.cls, d.cls), d.x, d.y))
        v, color = verdict_of(d)
        self.l_verdict.configure(text="k=%.2f  L=%.0f  ·  %s" % (min(d.k), max(d.L), v),
                                 foreground=color)
        self.b_main.configure(text="开启遮盖")
        self.b_wake.configure(state="normal")
        self.l_theta.configure(text="%.2f" % d.theta)
        running = bool(self.handle and self.handle.alive())
        self.l_tip.configure(
            text="开着的时候你看不出变化是正常的——它本来就是把缺陷藏起来。"
                 "点『隐藏补丁』对照一下。"
                 if running else
                 "点『开启遮盖』开始。开了以后可以点『隐藏补丁』对比开/没开。")

    def _first_defect(self):
        if not self.prof:
            return None
        for d in self.prof.defects:
            if d.enabled:
                return d
        return None

    def _update_pill(self):
        parts = []
        _, mode = self._effective_curves()
        if mode == "map":
            parts.append("映射")
        elif mode == "gray":
            parts.append("灰阶")
        if self.handle and self.handle.alive():
            parts.append("遮盖")
        if parts:
            self.pill.configure(text=" + ".join(parts), bg="#2f6b3a")
        else:
            self.pill.configure(text="未启用", bg="#8a8a8a")

    # ---------------------------------------------------------------- 应用
    def _apply_effective(self):
        if not self.mon:
            return
        curves, mode = self._effective_curves()
        if mode == "none":
            gamma.restore(self.mon)
            return
        gamma.apply_params(self.mon, {"ramp": colorfit.ramp_from_curves(curves)})

    def set_mode(self, mode, toggle=False):
        """
        mode: 'gray' | 'map' | 'none'
        toggle=False（托盘菜单）：强制切到该模式
        toggle=True （界面按钮）：已经在这个模式就关掉
        """
        if not self.mon:
            return
        uid = self._uid()
        gray_raw = stores.load_gray()
        map_raw = stores.load_map()
        g = stores.get_gray(uid, gray_raw)
        m = stores.get_map(uid, map_raw)

        if mode == "gray":
            if toggle and g.get("enabled"):
                g["enabled"] = False
            else:
                g["enabled"] = True
                m["enabled"] = False
        elif mode == "map":
            if not m.get("ramp"):
                self.q.put("还没做颜色映射，先点『按颜色…』")
                return
            if toggle and m.get("enabled"):
                m["enabled"] = False
            else:
                m["enabled"] = True
                g["enabled"] = False
        else:
            g["enabled"] = False
            m["enabled"] = False

        stores.put(gray_raw, uid, {"enabled": g["enabled"]}, self.mon.label)
        stores.put(map_raw, uid, {"enabled": m["enabled"]}, self.mon.label)
        stores.save_gray(gray_raw)
        stores.save_map(map_raw)

        self._apply_effective()
        self._refresh_filter()
        self._update_pill()
        _, cur = self._effective_curves()
        self.q.put("当前：%s" % {"gray": "灰阶曲线", "map": "颜色映射",
                                "none": "无（原始输出）"}[cur])

    def _restore_at_start(self):
        if not self.mon:
            return
        uid = self._uid()
        g = stores.get_gray(uid)
        m = stores.get_map(uid)
        if g.get("enabled") and m.get("enabled"):
            # 互斥：映射是在灰阶基础上做的，两个一起开会双重校正
            raw = stores.load_gray()
            stores.put(raw, uid, {"enabled": False}, self.mon.label)
            stores.save_gray(raw)
            self.q.put("检测到灰阶与映射同时启用，已自动关闭灰阶（映射已包含它）")
            self._refresh_filter()

        curves, mode = self._effective_curves()
        if mode == "none":
            return
        ok, err = gamma.apply_params(self.mon, {"ramp": colorfit.ramp_from_curves(curves)})
        self.q.put("已恢复%s" % ("颜色映射" if mode == "map" else "灰阶曲线")
                   if ok else "恢复失败 err=%s" % err)

    def on_filter_peek(self):
        if not self.mon:
            return
        self._filter_peek = not self._filter_peek
        if self._filter_peek:
            gamma.restore(self.mon)
            self.b_fpeek.configure(text="恢复")
            self.q.put("对照：暂时旁路滤镜")
        else:
            self._apply_effective()
            self.b_fpeek.configure(text="对照")
            self.q.put("对照：滤镜已恢复")

    # ---------------------------------------------------------------- 灰阶
    def on_gray_calibrate(self):
        if not self.mon:
            self.q.put("没有可用显示器")
            return
        g = stores.get_gray(self._uid())
        self._in_calib = True
        try:
            out = filterui.FilterCalibrator(self.mon, g, master=self.root).run()
        finally:
            self._in_calib = False
        if not out:
            self.q.put("灰阶调色已取消")
            self._apply_effective()
            return

        raw = stores.load_gray()
        entry = {"enabled": True,
                 "gain": out["gain"], "offset": out["offset"], "gamma": out["gamma"]}
        stores.put(raw, self._uid(), entry, self.mon.label,
                   {"w": self.mon.width, "h": self.mon.height, "hz": self.mon.hz})
        stores.save_gray(raw)

        map_raw = stores.load_map()
        stores.put(map_raw, self._uid(), {"enabled": False}, self.mon.label)
        stores.save_map(map_raw)

        self._apply_effective()
        self._refresh_filter()
        self._update_pill()
        self.q.put("灰阶已保存到 grayscale.json 并应用")

    # ---------------------------------------------------------------- 映射
    def on_map_grid(self):
        if not self.mon:
            self.q.put("没有可用显示器")
            return
        curves, _ = self._effective_curves()
        params = {"ramp": colorfit.ramp_from_curves(curves)}
        self._in_calib = True
        try:
            res = colorgrid.ColorGrid(self.mon, params, master=self.root).run()
        finally:
            self._in_calib = False
        if res is None:
            self.q.put("颜色映射已取消")
            self._apply_effective()
            return

        raw = stores.load_map()
        if res["anchors"]:
            stores.put(raw, self._uid(),
                       {"enabled": True,
                        "ramp": res["ramp"],
                        "anchors": [[list(a), list(b)] for a, b in res["anchors"]]},
                       self.mon.label,
                       {"w": self.mon.width, "h": self.mon.height, "hz": self.mon.hz})
            g_raw = stores.load_gray()
            stores.put(g_raw, self._uid(), {"enabled": False}, self.mon.label)
            stores.save_gray(g_raw)
            self.q.put("颜色映射 %d 处 → mapping.json，已应用"
                       % len(res["anchors"]))
        else:
            stores.put(raw, self._uid(), {"enabled": False, "ramp": None,
                                         "anchors": []}, self.mon.label)
            self.q.put("没有标记任何颜色，映射已清空")
        stores.save_map(raw)

        self._apply_effective()
        self._refresh_filter()
        self._update_pill()

    def on_clear_map(self):
        if not self.mon:
            return
        raw = stores.load_map()
        stores.clear_entry(raw, self._uid())
        stores.save_map(raw)
        self._apply_effective()
        self._refresh_filter()
        self._update_pill()
        self.q.put("已清除颜色映射（灰阶不受影响）")

    # ---------------------------------------------------------------- 单点
    def on_main(self):
        if self.handle and self.handle.alive():
            self.on_stop()
            return
        if self._first_defect() is None:
            self.on_calibrate(run_after=True)
            return
        self.start_engine()

    def start_engine(self):
        d = self._first_defect()
        if not self.mon or d is None:
            return
        self.handle = engine.EngineHandle(self.mon, self.prof, self.doc.runtime,
                                          log=lambda m: self.q.put(m))
        if not self.handle.start():
            self.q.put("启动失败：%r" % (self.handle.error,))
            self.handle = None
            self._update_pill()
            return
        self.q.put("遮盖已开启")
        self.b_main.configure(text="关闭遮盖")
        self.b_stop.configure(state="normal")
        self.b_peek.configure(state="normal", text="隐藏补丁")
        self._peek_off = False
        self.l_theta.configure(text="%.2f" % d.theta)
        self.l_tip.configure(
            text="开着的时候你看不出变化是正常的——它本来就是把缺陷藏起来。"
                 "点『隐藏补丁』对照一下。")
        self._update_pill()

    def on_stop(self):
        if not self.handle:
            return
        d = self._first_defect()
        scale = self.handle.theta()
        self.handle.stop()
        self.handle = None
        if d:
            d.theta = max(0.0, min(0.5, d.theta * scale))
            model.save(self.doc)
        self.q.put("遮盖已停止" + ("（晕圈强度已保存 %.2f）" % d.theta if d else ""))
        self.b_main.configure(text="开启遮盖")
        self.b_stop.configure(state="disabled")
        self.b_peek.configure(state="disabled", text="隐藏补丁")
        self._peek_off = False
        if d:
            self.l_theta.configure(text="%.2f" % d.theta)
        self._update_pill()

    def on_peek(self):
        if not (self.handle and self.handle.alive()):
            return
        self._peek_off = not self._peek_off
        self.handle.set_visible(not self._peek_off)
        self.b_peek.configure(text="显示补丁" if self._peek_off else "隐藏补丁")
        self.q.put("对照：补丁已%s" % ("隐藏（现在看到的是原始画面）"
                                    if self._peek_off else "显示"))

    def on_calibrate(self, run_after=False):
        if self.handle:
            self.on_stop()
        self.q.put("开始采样：定位 → 颜色 → 亮度 → 分色阶取样")
        self.root.update_idletasks()
        self._in_calib = True
        try:
            out = calib.calibrate(self.mons, self.doc, master=self.root)
        except RuntimeError as e:
            self.q.put(str(e).replace("\n", " "))
            return
        finally:
            self._in_calib = False
        if not out:
            self.q.put("采样已取消")
            return
        self.doc = out["doc"]
        self.reload()
        d = self._first_defect()
        if d:
            self.q.put("采样完成：k=%.2f L=%.0f（%s）"
                       % (min(d.k), max(d.L), verdict_of(d)[0]))
        if run_after or out.get("run_now"):
            self.start_engine()

    def on_wake(self):
        d = self._first_defect()
        if not d or not self.mon:
            return
        if self.handle:
            self.on_stop()
        self.q.put("像素唤醒开始，Esc 可提前结束")
        self._in_calib = True
        try:
            calib.strobe(self.mon, [d], 20, master=self.root)
        except RuntimeError as e:
            self.q.put(str(e).replace("\n", " "))
        finally:
            self._in_calib = False
        self.q.put("像素唤醒结束。如果点变淡了，重新采样一次")

    def bump_theta(self, dv):
        d = self._first_defect()
        if not d:
            return
        cur = self._effective_theta()
        new = max(0.0, min(0.5, cur + dv))
        if self.handle and d.theta > 1e-6:
            self.handle.set_theta(new / d.theta)
        else:
            d.theta = new
            model.save(self.doc)
        self.l_theta.configure(text="%.2f" % new)

    def _effective_theta(self):
        d = self._first_defect()
        if not d:
            return 0.0
        if self.handle:
            return d.theta * self.handle.theta()
        return d.theta

    # ---------------------------------------------------------------- 状态
    def _tick(self):
        if self._closing:
            return
        self._drain()
        while True:
            try:
                cmd = self.cmdq.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_cmd(cmd)
            except Exception as e:
                self.q.put("托盘命令执行失败：%r" % (e,))

        if self.handle and not self.handle.alive():
            err = self.handle.error
            self.handle = None
            self.b_main.configure(text="开启遮盖")
            self.b_stop.configure(state="disabled")
            self.b_peek.configure(state="disabled", text="隐藏补丁")
            self._peek_off = False
            if err:
                self.q.put("引擎退出：%r" % (err,))
            self._update_pill()
        elif self.handle:
            cur = self._effective_theta()
            if abs(cur - (self._last_theta or -1)) > 1e-3:
                self._last_theta = cur
                self.l_theta.configure(text="%.2f" % cur)

        now = time.perf_counter()
        if (self.mon and not self._in_calib and not self._filter_peek
                and now - self._fs_timer > 3.0):
            self._fs_timer = now
            curves, mode = self._effective_curves()
            if mode != "none":
                want = colorfit.ramp_from_curves(curves)
                cur = gamma.read(self.mon)
                ok = cur is not None and all(
                    abs(cur[i] - want[i]) <= 300 for i in range(768))
                if not ok:
                    r = gamma.apply_params(self.mon, {"ramp": want})
                    if r[0] is False and not self._filter_warned:
                        self._filter_warned = True
                        self.q.put("滤镜被系统重置且补不回去，请重新点应用")

        self._tick_id = self.root.after(300, self._tick)

    def _drain(self):
        while True:
            try:
                msg = self.q.get_nowait()
            except queue.Empty:
                break
            self.log.configure(state="normal")
            self.log.insert("end", "%s  %s\n" % (time.strftime("%H:%M:%S"), msg))
            self.log.see("end")
            self.log.configure(state="disabled")
            if self._fh:
                try:
                    self._fh.write("%s  %s\n"
                                   % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
                    self._fh.flush()
                except Exception:
                    pass

    # ---------------------------------------------------------------- 托盘
    def _start_tray(self):
        try:
            self.tray = tray.TrayIcon(
                "ScreenEnlight · 副屏修复",
                on_command=self.cmdq.put,
                on_left_click=lambda: self.cmdq.put(1))
            if self.tray.start_tray():
                self.q.put("托盘图标已就绪（图标%s）：关闭窗口会隐藏到这里，右键有菜单"
                           % ("OK" if self.tray.icon_ok else "使用默认"))
            else:
                self.q.put("托盘图标创建失败，关闭窗口将直接退出")
                self.tray = None
        except Exception as e:
            self.q.put("托盘初始化异常：%r" % (e,))
            self.tray = None
        if not self.tray:
            self.root.protocol("WM_DELETE_WINDOW", self.quit_app)

    def _handle_cmd(self, cmd):
        if cmd == 1:
            self._toggle_window()
        elif cmd == 2:
            self.set_mode("gray")
        elif cmd == 3:
            self.set_mode("map")
        elif cmd == 4:
            self.set_mode("none")
        elif cmd == 5:
            self.quit_app()

    def _toggle_window(self):
        try:
            if self.root.state() == "withdrawn":
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            else:
                self.root.withdraw()
        except Exception:
            pass

    def _hide_to_tray(self):
        if not self.tray:
            self.quit_app()
            return
        try:
            self.root.withdraw()
        except Exception:
            pass
        self.q.put("已隐藏到托盘（双击托盘图标恢复，右键有菜单）")

    def quit_app(self):
        self._closing = True
        if self._tick_id:
            try:
                self.root.after_cancel(self._tick_id)
            except Exception:
                pass
            self._tick_id = None
        if self.handle:
            self.handle.stop()
            self.handle = None
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        if self._fh:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None
        try:
            self.root.destroy()
        except Exception:
            pass

    on_close = quit_app

    def run(self, minimized=False):
        if minimized:
            try:
                self.root.withdraw()
                self.q.put("已从后台启动，双击托盘图标打开窗口")
            except Exception:
                pass
        self.root.mainloop()


def run(minimized=False):
    App().run(minimized)
    return 0
