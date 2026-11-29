# -*- coding: utf-8 -*-
"""
两份独立的配置：

    config/grayscale.json  灰阶曲线（gain / offset / gamma）—— 负责黑白灰是否中性
    config/mapping.json    颜色映射（anchors + 768 项 ramp）—— 负责特定颜色

分开存的原因：
  · 两者是不同阶段的工作，改一个不该动另一个
  · 可以单独启用/停用，方便 A/B 比较是哪一步起了作用
  · 出问题时能只回滚其中一份

运行时两者**串联**：先过灰阶，再过映射（都是 1D 曲线，可以复合）。
"""

import json
import os

from . import paths

CONFIG_DIR = paths.CONFIG_DIR
GRAY_PATH = paths.config("grayscale.json")
MAP_PATH = paths.config("mapping.json")

DEFAULT_GRAY = {"enabled": False, "gain": [1.0, 1.0, 1.0],
                "offset": [0.0, 0.0, 0.0], "gamma": [1.0, 1.0, 1.0]}
DEFAULT_MAP = {"enabled": False, "anchors": [], "ramp": None}


def _read(path):
    if not os.path.exists(path):
        return {"schema": 1, "displays": []}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
        if isinstance(raw.get("displays"), list):
            return raw
    except Exception:
        pass
    return {"schema": 1, "displays": []}


def _write(path, raw):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def _find(raw, uid):
    for d in raw["displays"]:
        if d.get("id") == uid:
            return d
    return None


def load_gray(path=None):
    return _read(path or GRAY_PATH)


def load_map(path=None):
    return _read(path or MAP_PATH)


def save_gray(raw, path=None):
    return _write(path or GRAY_PATH, raw)


def save_map(raw, path=None):
    return _write(path or MAP_PATH, raw)


def get_gray(uid, raw=None):
    raw = raw or load_gray()
    d = _find(raw, uid)
    out = dict(DEFAULT_GRAY)
    if d:
        for k in ("gain", "offset", "gamma"):
            if isinstance(d.get(k), list) and len(d[k]) == 3:
                out[k] = [float(v) for v in d[k]]
        out["enabled"] = bool(d.get("enabled", False))
        out["label"] = d.get("label", "")
    return out


def get_map(uid, raw=None):
    raw = raw or load_map()
    d = _find(raw, uid)
    out = dict(DEFAULT_MAP)
    out["anchors"] = []
    if d:
        out["enabled"] = bool(d.get("enabled", True))
        out["anchors"] = d.get("anchors") or []
        out["ramp"] = d.get("ramp")
        out["label"] = d.get("label", "")
    if not out.get("ramp"):
        out["enabled"] = False
    return out


def put(raw, uid, entry, label="", native=None):
    d = _find(raw, uid)
    if d is None:
        d = {"id": uid}
        raw["displays"].append(d)
    d.update(entry)
    if label:
        d["label"] = label
    if native:
        d["native"] = native
    return raw


def clear_entry(raw, uid):
    raw["displays"] = [d for d in raw["displays"] if d.get("id") != uid]
    return raw


def migrate_from_doc(doc):
    """
    旧版把 filter 塞在 defects.json 的 profile 里；这里拆成两份独立文件。
    只在目标文件还不存在时迁移，避免覆盖用户后来调好的东西。
    """
    if os.path.exists(GRAY_PATH) and os.path.exists(MAP_PATH):
        return False
    gray = load_gray()
    mapp = load_map()
    moved = False
    for p in getattr(doc, "profiles", []):
        f = getattr(p, "filter", None) or {}
        if not f:
            continue
        g = {"enabled": bool(f.get("enabled", True)),
             "gain": f.get("gain") or [1, 1, 1],
             "offset": f.get("offset") or [0, 0, 0],
             "gamma": f.get("gamma") or [1, 1, 1]}
        if _find(gray, p.uid) is None:
            put(gray, p.uid, g, p.label, p.native)
            moved = True
        if f.get("ramp"):
            m = {"enabled": bool(f.get("enabled", True)),
                 "ramp": f.get("ramp"),
                 "anchors": f.get("anchors") or []}
            if _find(mapp, p.uid) is None:
                put(mapp, p.uid, m, p.label, p.native)
                moved = True

    # 互斥：有映射就只启用映射（它已经包含灰阶的效果）
    for d in mapp["displays"]:
        if d.get("ramp") and d.get("enabled"):
            for gd in gray["displays"]:
                if gd.get("id") == d.get("id"):
                    gd["enabled"] = False
    if moved:
        save_gray(gray)
        save_map(mapp)
    return moved
