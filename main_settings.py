"""设置端入口（兼任屏保程序）。

    BLHXScreensaverSettings.exe          打开设置界面
    BLHXScreen.scr /s                    系统屏保调用：全屏屏保
    BLHXScreen.scr /p <hwnd>             控制面板预览：独立小窗
    BLHXScreen.scr /c                    控制面板"设置"按钮：打开设置界面
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QCoreApplication, Qt

QCoreApplication.setAttribute(Qt.AA_UseDesktopOpenGL, True)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_SAVER_FLAGS = {"/s", "-s", "/p", "-p", "/c", "-c", "/a", "-a"}


def main() -> int:
    argv = [a.lower() for a in sys.argv[1:]]
    if "--bake" in argv:
        # 隐藏参数：命令行烘焙。用法: exe --bake <skel...> <out> [fps]
        from app import spine_bake
        rest = sys.argv[2:]
        fps = 30
        if rest and rest[-1].isdigit():
            fps = int(rest[-1]); rest = rest[:-1]
        out = rest[-1] if rest else ""
        skels = rest[:-1]
        ok, msg = spine_bake.bake(skels, out, fps=fps)
        print("bake:", "OK " + msg if ok else "FAIL " + msg, flush=True)
        return 0 if ok else 1
    if "--install-sys" in argv:
        # 隐藏参数：安装系统屏保（等价于设置里点"保存"）。等待时长归 Windows 屏保设置。
        from app import sys_saver
        ok, err = sys_saver.install()
        print("install:", ("OK" if not err else "OK(fallback)") if ok
              else f"FAIL {err}", flush=True)
        return 0 if ok else 1
    if any(a in _SAVER_FLAGS for a in argv):
        # 屏保调用（系统到点触发 / 控制面板预览 / 设置按钮）——复用屏保逻辑
        import main_screensaver
        return main_screensaver.main()
    from app.settings_app import run_settings
    return run_settings(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
