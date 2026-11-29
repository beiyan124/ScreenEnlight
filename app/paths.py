# -*- coding: utf-8 -*-
"""
统一的路径解析。

PyInstaller 单文件模式下，__file__ 指向临时解包目录（_MEIPASS），
配置和日志如果跟着它走，程序一退出就没了。所以冻结后一律用 exe 所在目录。
"""

import os
import sys


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


APP_DIR = app_dir()
CONFIG_DIR = os.path.join(APP_DIR, "config")
LOG_DIR = os.path.join(APP_DIR, "logs")
ASSET_DIR = os.path.join(APP_DIR, "assets")


def config(name):
    return os.path.join(CONFIG_DIR, name)


def log(name):
    return os.path.join(LOG_DIR, name)


def ensure_dirs():
    for d in (CONFIG_DIR, LOG_DIR):
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
