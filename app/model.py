# -*- coding: utf-8 -*-
"""数据结构与 manifest 读写。"""

import json
import os
from dataclasses import dataclass, field, asdict

from . import paths

CONFIG_DIR = paths.CONFIG_DIR
CONFIG_PATH = paths.config("defects.json")

CLASSES = {
    "stuck_on":  "完全卡死（亮点）",
    "partial":   "部分卡死（还能响应）",
    "mura":      "弱漏色斑",
    "dead":      "暗点/死点",
    "flicker":   "闪烁点",
    "unknown":   "未判定",
}


def _f(v, lo, hi):
    return max(lo, min(hi, v))


@dataclass
class Defect(object):
    x: int                      # 显示器本地物理像素
    y: int
    cls: str = "unknown"
    k: list = field(default_factory=lambda: [1.0, 1.0, 1.0])   # 响应系数 r,g,b
    L: list = field(default_factory=lambda: [0.0, 0.0, 0.0])   # 泄漏电平 r,g,b
    kernel: str = "auto"        # auto | horiz | vert | median4 | bilinear
    patch: int = 5              # 补丁边长（奇数）
    theta: float = 0.25         # 晕圈强度
    enabled: bool = True
    note: str = ""

    def clamp(self):
        self.x, self.y = int(self.x), int(self.y)
        self.patch = int(self.patch)
        if self.patch % 2 == 0:
            self.patch += 1
        self.patch = int(_f(self.patch, 3, 31))
        self.theta = float(_f(self.theta, 0.0, 0.5))
        self.k = [float(_f(v, 0.0, 1.5)) for v in self.k]
        self.L = [float(_f(v, 0.0, 255.0)) for v in self.L]
        if self.cls not in CLASSES:
            self.cls = "unknown"
        return self

    def pack(self):
        return asdict(self)

    @staticmethod
    def unpack(d):
        obj = Defect(x=int(d.get("x", 0)), y=int(d.get("y", 0)))
        for k in ("cls", "kernel", "note"):
            if k in d:
                setattr(obj, k, d[k])
        for k in ("k", "L"):
            if k in d and isinstance(d[k], list) and len(d[k]) == 3:
                setattr(obj, k, [float(v) for v in d[k]])
        for k in ("patch", "theta"):
            if k in d:
                setattr(obj, k, d[k])
        obj.enabled = bool(d.get("enabled", True))
        return obj.clamp()


@dataclass
class Profile(object):
    uid: str = ""
    label: str = ""
    match: dict = field(default_factory=dict)
    native: dict = field(default_factory=dict)
    defects: list = field(default_factory=list)     # List[Defect]
    filter: dict = field(default_factory=lambda: {
        "enabled": False,
        "gain": [1.0, 1.0, 1.0],       # RGB
        "offset": [0.0, 0.0, 0.0],     # 0..255
        "gamma": [1.0, 1.0, 1.0],
    })

    def pack(self):
        return {
            "id": self.uid,
            "label": self.label,
            "match": self.match,
            "native": self.native,
            "filter": self.filter,
            "defects": [d.pack() for d in self.defects],
        }

    @staticmethod
    def unpack(d):
        p = Profile(uid=d.get("id", ""), label=d.get("label", ""),
                    match=d.get("match", {}), native=d.get("native", {}))
        p.defects = [Defect.unpack(x) for x in d.get("defects", [])]
        f = d.get("filter") or {}
        base = {"enabled": False, "gain": [1.0, 1.0, 1.0],
                "offset": [0.0, 0.0, 0.0], "gamma": [1.0, 1.0, 1.0]}
        base.update(f)
        for k, dflt in (("gain", [1.0, 1.0, 1.0]),
                        ("offset", [0.0, 0.0, 0.0]),
                        ("gamma", [1.0, 1.0, 1.0])):
            if not (isinstance(base.get(k), list) and len(base[k]) == 3):
                base[k] = list(dflt)
        p.filter = base
        return p


DEFAULT_RUNTIME = {
    "fps_cap": 75,
    "idle_after_ms": 400,
    "idle_fps": 8,
    "cluster_max": 256,
    "pause_on_fullscreen": True,
}


@dataclass
class Doc(object):
    schema: int = 1
    profiles: list = field(default_factory=list)
    runtime: dict = field(default_factory=lambda: dict(DEFAULT_RUNTIME))

    def find(self, mon):
        for p in self.profiles:
            if p.uid and p.uid == mon.uid:
                return p
        return None

    def upsert(self, profile):
        for i, p in enumerate(self.profiles):
            if p.uid == profile.uid:
                self.profiles[i] = profile
                return
        self.profiles.append(profile)

    def pack(self):
        return {
            "schema": self.schema,
            "app": "ScreenEnlight",
            "profiles": [p.pack() for p in self.profiles],
            "runtime": self.runtime,
        }


def load(path=None):
    path = path or CONFIG_PATH
    if not os.path.exists(path):
        return Doc()
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except Exception:
        return Doc()
    doc = Doc(schema=int(raw.get("schema", 1)))
    doc.runtime.update(raw.get("runtime", {}) or {})
    doc.profiles = [Profile.unpack(p) for p in raw.get("profiles", [])]
    return doc


def save(doc, path=None):
    path = path or CONFIG_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc.pack(), f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def profile_from_monitor(mon):
    return Profile(
        uid=mon.uid,
        label=mon.label,
        match={
            "edid_sha1": (mon.edid or {}).get("sha1", ""),
            "mfg": (mon.edid or {}).get("mfg", ""),
            "product": (mon.edid or {}).get("product", ""),
            "device_path": mon.device_id or "",
        },
        native={"w": mon.width, "h": mon.height, "hz": mon.hz},
    )
