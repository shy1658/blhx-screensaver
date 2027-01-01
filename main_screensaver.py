"""屏保入口。

Windows 屏保参数：
    /s          全屏运行
    /c          打开设置端
    /p <hwnd>   预览小窗（这里用独立小窗代替嵌入）
    /a          密码变更（忽略）

调试参数：
    --screenshot <png>   渲染一帧后截图退出
    --size WxH           配合 --screenshot 指定尺寸
    --data-dir <dir>     指定数据目录
    --ship <id> --skin <id>   指定显示的角色/换装
"""
from __future__ import annotations

import ctypes
import os
import sys

from PySide6.QtCore import QCoreApplication, Qt, QTimer

QCoreApplication.setAttribute(Qt.AA_UseDesktopOpenGL, True)

from PySide6.QtWidgets import QApplication  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import config as cfgmod  # noqa: E402
from app.library import Library  # noqa: E402
from app.screensaver import ScreensaverWindow  # noqa: E402


class _PRECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def parse_args(argv: list[str]) -> dict:
    o = {"mode": "run", "screenshot": None, "size": None, "data_dir": None,
         "ship": None, "skin": None, "model": None, "image": None,
         "art_scale": None, "art_offset_x": None, "art_offset_y": None,
         "clock_color": None, "clock_size": None, "preview_hwnd": None}
    i = 0
    while i < len(argv):
        a = argv[i]
        la = a.lower()
        if la in ("/s", "-s"):
            o["mode"] = "run"
        elif la in ("/c", "-c"):
            o["mode"] = "config"
        elif la in ("/p", "-p"):
            o["mode"] = "preview"
            if i + 1 < len(argv):
                o["preview_hwnd"] = argv[i + 1]
            i += 1
        elif la == "/a":
            o["mode"] = "run"
        elif a == "--screenshot" and i + 1 < len(argv):
            o["screenshot"] = argv[i + 1]
            i += 1
        elif a == "--size" and i + 1 < len(argv):
            o["size"] = argv[i + 1]
            i += 1
        elif a == "--data-dir" and i + 1 < len(argv):
            o["data_dir"] = argv[i + 1]
            i += 1
        elif a == "--ship" and i + 1 < len(argv):
            o["ship"] = argv[i + 1]
            i += 1
        elif a == "--skin" and i + 1 < len(argv):
            o["skin"] = argv[i + 1]
            i += 1
        elif a == "--model" and i + 1 < len(argv):
            o["model"] = argv[i + 1]
            i += 1
        elif a == "--image" and i + 1 < len(argv):
            o["image"] = argv[i + 1]
            i += 1
        elif a == "--art-scale" and i + 1 < len(argv):
            o["art_scale"] = argv[i + 1]
            i += 1
        elif a == "--art-offset-x" and i + 1 < len(argv):
            o["art_offset_x"] = argv[i + 1]
            i += 1
        elif a == "--art-offset-y" and i + 1 < len(argv):
            o["art_offset_y"] = argv[i + 1]
            i += 1
        elif a == "--clock-color" and i + 1 < len(argv):
            o["clock_color"] = argv[i + 1]
            i += 1
        elif a == "--clock-size" and i + 1 < len(argv):
            o["clock_size"] = argv[i + 1]
            i += 1
        i += 1
    return o


def main() -> int:
    opts = parse_args(sys.argv[1:])

    if opts["mode"] == "config":
        from app.settings_app import run_settings
        return run_settings([])

    cfg = cfgmod.load()
    if opts["data_dir"]:
        cfg["data_dir"] = opts["data_dir"]
    if opts["clock_color"]:
        cfg["clock_color"] = opts["clock_color"]
    if opts["clock_size"]:
        cfg["clock_size"] = int(opts["clock_size"])
    if opts["art_scale"]:
        cfg["art_scale"] = int(opts["art_scale"])
    if opts["art_offset_x"]:
        cfg["art_offset_x"] = int(opts["art_offset_x"])
    if opts["art_offset_y"]:
        cfg["art_offset_y"] = int(opts["art_offset_y"])
    data_dir = cfgmod.resolve_data_dir(cfg)
    lib = Library(data_dir) if data_dir else None

    specs = []
    if opts["model"]:
        from app.library import RenderSpec
        specs = [RenderSpec(kind="live2d", path=opts["model"],
                            background=opts["image"])]
    elif opts["image"]:
        from app.library import RenderSpec
        specs = [RenderSpec(kind="static", path=opts["image"])]
    elif lib is not None:
        if opts["ship"]:
            spec = lib.resolve(opts["ship"], opts["skin"])
            if spec:
                specs = [spec]
        else:
            specs = lib.resolve_roster(cfgmod.clean_roster(cfg))

    app = QApplication(sys.argv[:1])
    if opts["screenshot"]:
        win = ScreensaverWindow(specs, cfg, preview=False)
        win.setGeometry(app.primaryScreen().virtualGeometry())
        win.showFullScreen()
        win._keep_on_top()
        path = opts["screenshot"]

        def snap():
            # 注意：不能对含 QOpenGLWidget 的窗口调用 QWidget.grab()（会崩溃），改用屏幕抓取
            img = app.primaryScreen().grabWindow(0)
            img.save(path)
            err = getattr(win._live2d, "error", "") if win._live2d else ""
            print(f"[shot] {path} specs={[s.kind for s in specs]} "
                  f"data={data_dir} live2d_err={err!r}", flush=True)
            win._unhook()
            app.quit()

        QTimer.singleShot(2500, snap)
        return app.exec()

    preview = opts["mode"] == "preview"
    win = ScreensaverWindow(specs, cfg, preview=preview)
    if preview:
        hwnd = int(opts["preview_hwnd"]) if opts.get("preview_hwnd") else 0
        if not hwnd:
            return 0            # 没有宿主窗口：不弹独立小窗
        u32 = ctypes.windll.user32
        rect = _PRECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return 0
        w = max(64, rect.right - rect.left)
        h = max(48, rect.bottom - rect.top)
        win.resize(w, h)
        win.show()
        app.processEvents()
        native = int(win.winId())
        GWL_STYLE = -16
        WS_CHILD, WS_VISIBLE = 0x40000000, 0x10000000
        style = u32.GetWindowLongW(native, GWL_STYLE)
        # 去掉弹出/标题栏样式，改为控制面板预览框的子窗口
        u32.SetWindowLongW(native, GWL_STYLE,
                           (style & ~0x00C00000 & ~0x00800000
                            & ~0x00080000) | WS_CHILD | WS_VISIBLE)
        u32.SetParent(native, hwnd)
        u32.SetWindowPos(native, 0, 0, 0, w, h, 0x0040)   # SWP_FRAMECHANGED

        timer = QTimer(win)
        def _check_host():
            if not u32.IsWindow(hwnd):
                app.quit()
        timer.timeout.connect(_check_host)
        timer.start(1000)
        return app.exec()

    win.setGeometry(app.primaryScreen().virtualGeometry())
    win.showFullScreen()
    win._keep_on_top()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
