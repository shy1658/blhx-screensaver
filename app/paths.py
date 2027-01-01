"""路径与常量。"""
from __future__ import annotations

import os
import sys

APP_NAME = "BLHXScreensaver"
APP_TITLE = "碧蓝航线屏保"
APP_VERSION = "V0.1.0"
APP_AUTHOR_GITHUB = "shy1658"


def appdata_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


CONFIG_PATH = os.path.join(appdata_dir(), "config.json")
LOG_PATH = os.path.join(appdata_dir(), "screensaver.log")


def default_data_dirs() -> list[str]:
    """按优先级探测数据目录。"""
    cands = [
        r"D:\BLHX",
        os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), APP_NAME, "assets"),
        os.path.join(appdata_dir(), "assets"),
    ]
    return cands


def resource_path(rel: str) -> str:
    """兼容 PyInstaller 打包后的资源路径。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, rel)


def exe_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
