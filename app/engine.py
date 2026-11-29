# -*- coding: utf-8 -*-
"""套用引擎：常驻循环，逐帧采样 → 重建 → 补偿 → 刷补丁窗。"""

import os
import threading
import time

from . import pixels, w32


def log_open(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fh = open(path, "a", encoding="utf-8")

    def _log(msg):
        line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
        try:
            print(line, flush=True)
        except Exception:
            pass
        fh.write(line + "\n")
        fh.flush()

    return _log, fh


def cluster(defects, max_box):
    """把坏点按空间邻近合并成若干抓取组。"""
    groups = []
    for d in sorted(defects, key=lambda d: (d.x, d.y)):
        rect = pixels.capture_rect(d)
        placed = False
        for g in groups:
            u = pixels.union_rect(g["rect"], rect)
            if u[2] <= max_box and u[3] <= max_box:
                g["defects"].append(d)
                g["rect"] = u
                placed = True
                break
        if not placed:
            groups.append({"rect": rect, "defects": [d]})
    return groups


class Engine(object):
    def __init__(self, mon, profile, runtime, log=print):
        self.mon = mon
        self.profile = profile
        self.rt = runtime
        self.log = log
        self.cap = None
        self.hk = None
        self.overlays = []
        self.groups = []
        self.theta_scale = 1.0
        self.visible = True
        self.running = False
        self._last_img = {}
        self._verified = False
        self.stats = {"frames": 0, "grabs": 0, "fail": 0, "skipped": 0}

    # -------------------------------------------------------------- 准备
    def prepare(self):
        defects = [d for d in self.profile.defects if d.enabled]
        if not defects:
            raise RuntimeError("manifest 里没有启用的坏点")
        inside = []
        for d in defects:
            if self.mon.contains(*self.mon.to_screen(d.x, d.y)):
                inside.append(d)
            else:
                self.log("跳过越界坏点 (%d,%d)" % (d.x, d.y))
        if not inside:
            raise RuntimeError("所有坏点坐标都不在该显示器范围内")

        self.groups = cluster(inside, int(self.rt.get("cluster_max", 256)))
        self.cap = w32.ScreenCapture()

        for d in inside:
            lx, ly, pw, ph = pixels.patch_rect(d)
            sx, sy = self.mon.to_screen(lx, ly)
            ov = w32.Overlay(sx, sy, pw, ph)
            ov.show()
            self.overlays.append((d, ov))

        self.hk = w32.HotkeyManager()
        if self.hk.failed:
            self.log("热键注册失败：%s（可能被其他程序占用）" % ", ".join(self.hk.failed))
        if self.hk.bound:
            desc = {"toggle": "显隐", "alpha_up": "晕圈增强",
                    "alpha_down": "晕圈减弱", "quit": "退出"}
            self.log("热键：" + " / ".join("%s %s" % (self.hk.bound[k], desc.get(k, k))
                                          for k in self.hk.bound))
        self.log("已就绪：%d 个坏点，%d 个抓取组，%d Hz"
                 % (len(inside), len(self.groups), self.mon.hz))

    # -------------------------------------------------------------- 主循环
    def run(self):
        fps = float(self.rt.get("fps_cap", self.mon.hz or 60))
        idle_fps = float(self.rt.get("idle_fps", 8))
        idle_after = float(self.rt.get("idle_after_ms", 400)) / 1000.0
        check_fs = bool(self.rt.get("pause_on_fullscreen", True))

        self.running = True
        w32.timer_precision(True)

        stop_after = self.rt.get("stop_after_s")
        deadline = time.perf_counter() + float(stop_after) if stop_after else None

        last_sig = {}
        last_change = time.perf_counter()
        rr = 0
        fs_timer = 0.0
        self._refresh()

        try:
            while self.running:
                if deadline and time.perf_counter() > deadline:
                    self.log("到达测试时限，退出")
                    break
                for action in self.hk.pump():
                    self._on_hotkey(action)

                if not self.running:
                    break

                now = time.perf_counter()
                if check_fs and now - fs_timer > 1.0:
                    fs_timer = now
                    if w32.foreground_covers(self.mon):
                        if self.visible:
                            self._set_visible(False, quiet=True)
                        w32.dwm_flush()
                        time.sleep(0.2)
                        continue
                    elif not self.visible:
                        self._set_visible(True, quiet=True)

                g = self.groups[rr % len(self.groups)]
                rr += 1
                lx, ly, gw, gh = g["rect"]
                sx, sy = self.mon.to_screen(lx, ly)

                t0 = time.perf_counter()
                buf, stride = self.cap.grab(sx, sy, gw, gh)
                self.stats["grabs"] += 1
                if buf is None:
                    self.stats["fail"] += 1
                    if self.stats["fail"] > 30:
                        self.log("连续抓屏失败，切静态模式")
                        break
                    time.sleep(0.05)
                    continue

                nbytes = stride * gh
                step = max(4, nbytes // 64)
                sig = 0
                for i in range(0, nbytes, step):
                    sig = (sig * 131 + buf[i]) & 0xFFFFFFFF
                changed = sig != last_sig.get(id(g))
                last_sig[id(g)] = sig
                if changed:
                    last_change = time.perf_counter()

                if changed or self.stats["frames"] < 4:
                    frame = pixels.Frame(buf, stride, lx, ly, gw, gh)
                    for d, ov in self.overlays:
                        if d not in g["defects"]:
                            continue
                        img = pixels.render(frame, d, self.theta_scale)
                        ov.update(img)
                        self._last_img[id(d)] = img
                    self.stats["frames"] += 1
                    if not self._verified:
                        self._verified = True
                        self._verify(frame, g)
                else:
                    self.stats["skipped"] += 1

                dt = time.perf_counter() - t0
                idle = (time.perf_counter() - last_change) > idle_after
                target = 1.0 / (idle_fps if idle else fps)
                if dt < target:
                    time.sleep(target - dt)
        finally:
            self.shutdown()

    # -------------------------------------------------------------- 控制
    def _verify(self, frame, group):
        """启动自检：断言补丁中心真的被画到了屏幕上（而不是只在内存里）。"""
        target = None
        for d, ov in self.overlays:
            if d in group["defects"]:
                target = d
                break
        if target is None:
            return
        w32.dwm_flush()
        half = target.patch // 2
        sx, sy = self.mon.to_screen(target.x - half, target.y - half)
        cap = w32.ScreenCapture()
        got = cap.pixel(sx + half, sy + half)
        cap.close()
        want = tuple(int(v) for v in pixels.analyze(frame, target)["drive"])
        ok = got is not None and all(abs(got[i] - want[i]) <= 6 for i in range(3))
        self.log("补丁自检：写入%s 抓回%s  %s"
                 % (want, got, "OK" if ok else "不一致（可能被独占全屏或 HDR 挡住）"))

    def _refresh(self):
        """只重新定位 + 重刷最后一帧图像（不产生黑块）。"""
        for d, ov in self.overlays:
            lx, ly, pw, ph = pixels.patch_rect(d)
            sx, sy = self.mon.to_screen(lx, ly)
            ov.move(sx, sy)
            img = self._last_img.get(id(d))
            if img is not None:
                ov.update(img)

    def _set_visible(self, on, quiet=False):
        self.visible = on
        for _, ov in self.overlays:
            if on:
                ov.show()
            else:
                ov.hide()
        if not quiet:
            self.log("补丁已%s" % ("显示" if on else "隐藏"))

    def _on_hotkey(self, action):
        if action == "toggle":
            self._set_visible(not self.visible)
            w32.beep("ok" if self.visible else "warn")
        elif action == "alpha_up":
            self.theta_scale = min(3.0, self.theta_scale + 0.15)
            self.log("晕圈强度 ×%.2f" % self.theta_scale)
            self._refresh()
            w32.beep("ok")
        elif action == "alpha_down":
            self.theta_scale = max(0.0, self.theta_scale - 0.15)
            self.log("晕圈强度 ×%.2f" % self.theta_scale)
            self._refresh()
            w32.beep("ok")
        elif action == "quit":
            self.log("收到退出热键")
            self.running = False

    def shutdown(self):
        self.running = False
        if self.hk:
            try:
                self.hk.close()
            except Exception:
                pass
            self.hk = None
        for _, ov in self.overlays:
            try:
                ov.close()
            except Exception:
                pass
        self.overlays = []
        if self.cap:
            try:
                self.cap.close()
            except Exception:
                pass
            self.cap = None
        try:
            w32.timer_precision(False)
        except Exception:
            pass
        self.log("引擎已停止 %s" % self.stats)


def run_profile(mon, profile, runtime, log=print):
    eng = Engine(mon, profile, runtime, log)
    eng.prepare()
    eng.run()
    return eng.stats


class EngineHandle(object):
    """
    把 Engine 放进后台线程，供 GUI 控制。

    注意：窗口必须由**运行主循环的那个线程**创建并收消息，
    所以 prepare() 也放在线程里，外面只等一个 ready 信号。
    """

    def __init__(self, mon, profile, runtime, log=print):
        self._log = log
        self.ready = threading.Event()
        self.error = None
        self.eng = Engine(mon, profile, runtime, log=self._safe)
        self.thread = threading.Thread(target=self._run, name="se-engine", daemon=True)

    def _safe(self, msg):
        try:
            self._log(msg)
        except Exception:
            pass

    def _run(self):
        try:
            self.eng.prepare()
            self.ready.set()
            self.eng.run()
        except Exception as e:          # 不让线程静默死掉
            self.error = e
            self._safe("引擎异常：%r" % (e,))
            self.ready.set()

    def start(self, timeout=6.0):
        self.thread.start()
        self.ready.wait(timeout)
        return self.error is None

    def stop(self):
        self.eng.running = False
        if self.thread.is_alive():
            self.thread.join(timeout=2.5)

    def alive(self):
        return self.thread.is_alive()

    def set_theta(self, v):
        self.eng.theta_scale = max(0.0, min(3.0, float(v)))

    def theta(self):
        return self.eng.theta_scale

    def set_visible(self, on):
        try:
            self.eng._set_visible(on)
        except Exception:
            pass

    def stats(self):
        return dict(self.eng.stats)
