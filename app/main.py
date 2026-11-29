# -*- coding: utf-8 -*-
"""ScreenEnlight 入口。

用法：
    python -m app.main list          列出显示器
    python -m app.main calibrate     标定坏点（可选 --monitor N）
    python -m app.main run           常驻套用
    python -m app.main selftest      无副屏也能跑的合成帧自检
    python -m app.main               有 manifest 就 run，没有就 calibrate
"""

import argparse
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    __package__ = "app"

from app import engine, model, paths, w32

LOG_PATH = paths.log("engine.log")


def _safe_console():
    for name in ("stdout", "stderr"):
        s = getattr(sys, name, None)
        if s is None:            # pythonw 下 stdout/stderr 是 None，print 会直接炸
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            continue
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def cmd_list(_args):
    mons = w32.list_monitors()
    print("检测到 %d 块屏：" % len(mons))
    for i, m in enumerate(mons):
        print("  [%d] %s" % (i, m.label))
        print("      gdi=%s  区域=%s  适配器=%s" % (m.gdi, m.rect, m.adapter))
        print("      uid=%s" % m.uid)
        if m.edid:
            print("      EDID=%s %s (%s年%s周)  hash=%s"
                  % (m.edid.get("mfg"), m.edid.get("product"),
                     m.edid.get("year"), m.edid.get("week"),
                     m.edid.get("sha1", "")[:16]))
    doc = model.load()
    print()
    if doc.profiles:
        print("已有 manifest：")
        for p in doc.profiles:
            print("  %s  %d 个坏点" % (p.label or p.uid, len(p.defects)))
    else:
        print("还没有 manifest，先跑 calibrate")


def _pick_profile(doc, mons, index=None):
    if index is not None:
        mon = w32.find_monitor(index=index)
        if not mon:
            print("显示器序号 %s 不存在" % index)
            return None, None
        prof = doc.find(mon)
        if not prof:
            print("%s 还没有标定记录" % mon.label)
        return mon, prof

    for m in mons:
        p = doc.find(m)
        if p and any(d.enabled for d in p.defects):
            return m, p
    return None, None


def _start_engine(mon, prof, runtime, seconds=None):
    log, fh = engine.log_open(LOG_PATH)
    if seconds:
        runtime["stop_after_s"] = seconds
    log("启动：%s  坏点 %d 个" % (mon.label, len(prof.defects)))
    try:
        engine.run_profile(mon, prof, runtime, log)
    except KeyboardInterrupt:
        log("用户中断")
    finally:
        fh.close()


def cmd_calibrate(args):
    from app import calib
    mons = w32.list_monitors()
    doc = model.load()
    try:
        out = calib.calibrate(mons, doc, default_index=args.monitor)
    except RuntimeError as e:
        print(e)
        return 3
    if not out:
        return 1
    if out.get("run_now"):
        mon = w32.find_monitor(uid=out["profile"].uid)
        if mon:
            _start_engine(mon, out["profile"], out["doc"].runtime)
    return 0


def cmd_run(args):
    from app import calib
    mons = w32.list_monitors()
    doc = model.load()
    # 默认路径（不带子命令）下 Namespace 里没有 monitor / seconds，必须用 getattr 兜住
    mon_idx = getattr(args, "monitor", None)
    seconds = getattr(args, "seconds", None)
    mon, prof = _pick_profile(doc, mons, mon_idx)

    if mon is None:
        print("没有找到已标定的显示器，先进入标定流程。")
        try:
            out = calib.calibrate(mons, doc, default_index=mon_idx)
        except RuntimeError as e:
            print(e)
            return 3
        if not out:
            return 1
        prof, doc = out["profile"], out["doc"]
        mon = w32.find_monitor(uid=prof.uid)
        if mon is None:
            print("标定后找不到对应显示器")
            return 1

    _start_engine(mon, prof, doc.runtime, seconds)
    return 0


def cmd_exercise(args):
    from app import calib
    mons = w32.list_monitors()
    doc = model.load()
    mon, prof = _pick_profile(doc, mons, args.monitor)
    if not prof:
        print("还没有标定记录，先跑 calibrate")
        return 1
    defects = [d for d in prof.defects if d.enabled]
    if not defects:
        print("没有启用的坏点")
        return 1
    print("像素唤醒：%s，约 %.0f 分钟，Esc 退出" % (mon.label, args.minutes))
    try:
        calib.strobe(mon, defects, args.minutes)
    except RuntimeError as e:
        print(e)
        return 3
    print("结束。重新跑 calibrate 可以复查亮度有没有变化。")
    return 0


def cmd_uitest(args):
    from app import calib
    mons = w32.list_monitors()
    if not mons:
        print("没有显示器")
        return 1
    idx = args.monitor if args.monitor is not None else (1 if len(mons) > 1 else 0)
    try:
        info = calib.uitest(mons[idx])
    except RuntimeError as e:
        print(e)
        return 3
    print("目标屏：%s" % mons[idx].label)
    print("定位窗几何：%s" % info["locator"])
    print("取样窗几何：%s" % info["sampler"])
    print("期望：      %dx%d%+d%+d"
          % (mons[idx].width, mons[idx].height,
             mons[idx].rect[0], mons[idx].rect[1]))
    for key, want in (("ring_dark", 0), ("ring_mid", 128)):
        mean, spread = info[key]
        if mean:
            print("%s：R%d G%d B%d  spread=%d  （期望 ≈%d）"
                  % (key, mean[2], mean[1], mean[0], spread, want))
        else:
            print("%s：取样失败" % key)
    flow = info.get("flow")
    if flow:
        print("全流程模拟：k=%.2f L=%.0f 消失档位=%s → %s"
              % (flow["k"], flow["L"], flow["v_star"], flow["verdict"]))
    else:
        print("全流程模拟：失败（没有拿到结果对象）")
        return 1
    return 0


def cmd_gui(args):
    from app import appui
    return appui.run(minimized=getattr(args, "minimized", False))


def cmd_selftest(_args):
    from app import selftest
    return selftest.run()


def build_parser():
    parser = argparse.ArgumentParser(prog="ScreenEnlight", add_help=True)
    parser.add_argument("--config", default=None, help="指定 manifest 路径（调试用）")
    parser.add_argument("--seconds", type=float, default=None,
                        help="跑多少秒后自动退出（调试用，等价于 run --seconds）")
    parser.add_argument("--minimized", action="store_true",
                        help="启动后只留在托盘，不显示窗口")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("gui", help="打开控制台窗口（默认）")
    p.set_defaults(func=cmd_gui)

    p = sub.add_parser("list", help="列出显示器与已有配置")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("calibrate", help="标定坏点")
    p.add_argument("--monitor", type=int, default=None, help="显示器序号（见 list）")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("run", help="常驻套用")
    p.add_argument("--monitor", type=int, default=None)
    # SUPPRESS：子命令没写 --seconds 时不要用 None 覆盖顶层已给的值
    p.add_argument("--seconds", type=float, default=argparse.SUPPRESS,
                   help="跑多少秒后自动退出（调试用）")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("selftest", help="合成帧自检")
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser("uitest", help="标定窗落位自检（不进入交互）")
    p.add_argument("--monitor", type=int, default=None)
    p.set_defaults(func=cmd_uitest)

    p = sub.add_parser("exercise", help="像素唤醒（RGB 频闪）")
    p.add_argument("--monitor", type=int, default=None)
    p.add_argument("--minutes", type=float, default=15)
    p.set_defaults(func=cmd_exercise)
    return parser


def main(argv=None):
    _safe_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    w32.dpi_aware()          # 必须在任何窗口之前
    if getattr(args, "config", None):
        model.CONFIG_PATH = os.path.abspath(args.config)
    if not getattr(args, "func", None):
        return cmd_gui(args)
    return args.func(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        tb = traceback.format_exc()
        try:
            os.makedirs(paths.LOG_DIR, exist_ok=True)
            with open(os.path.join(paths.LOG_DIR, "crash.txt"), "a",
                      encoding="utf-8") as f:
                f.write(tb + "\n")
        except Exception:
            pass
        try:
            import tkinter.messagebox as mb
            mb.showerror("ScreenEnlight 出错了",
                         tb[-1500:] + "\n\n完整堆栈已写入 logs/crash.txt")
        except Exception:
            pass
        sys.exit(1)
