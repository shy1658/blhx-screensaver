"""屏保主窗口：全屏置顶、键盘任意键退出、鼠标不退出。

层次（自下而上）：窗口底色 → 背景图 → 角色（Live2D/静态）→ 时钟 → 自定义文字
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEventLoop, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QLabel, QStackedWidget, QWidget

from .background import make_background
from .clock import ClockOverlay
from .library import RenderSpec
from .render.static_view import StaticView

try:
    from .render.live2d_view import HAS_LIVE2D, Live2DView
except Exception:  # pragma: no cover
    HAS_LIVE2D = False
    Live2DView = None

try:
    from .render.spine_view import SpineView
    HAS_SPINE = True
except Exception:  # pragma: no cover
    SpineView = None
    HAS_SPINE = False

WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
WH_KEYBOARD_LL = 13
HWND_TOPMOST = -1
SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW = 0x0002, 0x0001, 0x0040

_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                               wintypes.WPARAM, wintypes.LPARAM)


class ScreensaverWindow(QWidget):
    closed = Signal()

    def __init__(self, specs: list[RenderSpec], cfg: dict, preview: bool = False,
                 parent=None, standalone: bool = True):
        super().__init__(parent)
        self.specs = list(specs or [])
        self.cfg = cfg
        self.preview = preview
        self.standalone = standalone
        self._idx = 0
        self._hook = None
        self._hook_proc = None
        self._quitting = False
        self._shown_key = None      # 当前已展示内容的指纹（重复显示时不重载模型）
        self._bg_cache_key = None   # 背景 pixmap 缓存键
        self._bg_cache_pm = None
        self._loading_active = False
        self._failed_key = None     # 加载失败过的内容指纹（避免 resize 等重复重试/闪加载提示）
        self._closed_emitted = False
        self._closing = False

        if not preview:
            self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
            self.setCursor(Qt.BlankCursor)
            self.setAttribute(Qt.WA_DeleteOnClose, True)

        # 背景层
        self._bg = QLabel(self)
        self._bg.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._bg.setScaledContents(True)

        # 角色层
        self._stack = QStackedWidget(self)
        self._stack.setAttribute(Qt.WA_NoSystemBackground, True)
        self._static = StaticView(self._stack)
        self._stack.addWidget(self._static)
        self._live2d = None
        if HAS_LIVE2D and Live2DView is not None:
            try:
                self._live2d = Live2DView(self._stack)
                self._live2d.load_failed.connect(self._on_live2d_failed)
                self._stack.addWidget(self._live2d)
            except Exception:
                self._live2d = None

        self._spine = None
        if HAS_SPINE and SpineView is not None:
            try:
                self._spine = SpineView(self._stack)
                self._spine.load_failed.connect(self._on_live2d_failed)
                self._spine.loaded.connect(self._on_spine_loaded)
                self._stack.addWidget(self._spine)
            except Exception:
                self._spine = None

        # 叠加层
        self._clock = ClockOverlay(self, show_battery=bool(cfg.get("show_battery", True)),
                                   use_24h=bool(cfg.get("clock_24h", False)),
                                   color=cfg.get("clock_color", "#FFFFFF") or "#FFFFFF",
                                   size_scale=float(cfg.get("clock_size", 100) or 100) / 100.0)
        # 加载提示覆盖层（首次/切换加载大缓存时短暂显示）
        self._loading = QLabel("加载中…", self)
        self._loading.setAlignment(Qt.AlignCenter)
        self._loading.setStyleSheet(
            "background: rgba(0, 0, 0, 140); color: #ffffff; font-size: 16px;")
        self._loading.hide()
        # 看门狗：任何路径下加载提示最多显示 8 秒（防止信号丢失导致光标/遮罩永久卡住）
        self._loading_timer = QTimer(self)
        self._loading_timer.setSingleShot(True)
        self._loading_timer.timeout.connect(self._end_loading)
        self._frame_timer = QTimer(self)
        self._frame_timer.timeout.connect(self._tick)
        self._frame_timer.start(max(1, int(1000 / max(1, int(cfg.get("fps", 30) or 30)))))

        if not preview:
            self._top_timer = QTimer(self)
            self._top_timer.timeout.connect(self._keep_on_top)
            self._top_timer.start(3000)
            self._install_hook()

    # ------------------------------------------------------------------ 布局
    def resizeEvent(self, e):
        r = self.rect()
        for w in (self._bg, self._stack, self._clock, self._loading):
            w.setGeometry(r)
        self._bg.lower()
        self._stack.raise_()
        self._clock.raise_()
        self._loading.raise_()
        if self.specs:
            self.show_spec(self.specs[self._idx])
        super().resizeEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(5, 8, 14))
        p.end()

    # ------------------------------------------------------------------ 显示
    def set_specs(self, specs: list[RenderSpec]):
        self.specs = list(specs or [])
        self._idx = 0
        self._failed_key = None          # 主动切换内容：允许重试此前失败过的缓存
        if self.specs:
            self.show_spec(self.specs[0])

    def _update_background(self, image_path: str | None, style: str):
        if style == "image":
            image_path = self.cfg.get("bg_image", "") or None
        w, h = max(1, self.width()), max(1, self.height())
        key = (w, h, style, image_path or "")
        if key != self._bg_cache_key or self._bg_cache_pm is None:
            self._bg_cache_pm = make_background(w, h, image_path, style)
            self._bg_cache_key = key
        pm = self._bg_cache_pm
        self._bg.setPixmap(pm)
        if self._spine is not None:
            self._spine.background.set_pixmap(pm)
        if self._live2d is not None:
            self._live2d.background.set_pixmap(pm)

    def apply_background(self):
        """按当前配置刷新背景（设置端改动后实时生效）。"""
        spec = getattr(self, "_current", None)
        style = self.cfg.get("bg_style", "dark")
        self._update_background(getattr(spec, "background", None), style)

    def _skin_adjust(self, spec) -> dict:
        """某换装的独立调整值；无记录时用全局默认。"""
        key = f"{getattr(spec, 'ship_id', '')}/{getattr(spec, 'skin_id', '')}"
        adj = self.cfg.get("skin_adjust", {}) or {}
        d = adj.get(key) or {}
        return {
            "art_scale": d.get("art_scale", self.cfg.get("art_scale", 100) or 100),
            "art_offset_x": d.get("art_offset_x", self.cfg.get("art_offset_x", 0) or 0),
            "art_offset_y": d.get("art_offset_y", self.cfg.get("art_offset_y", 0) or 0),
            "fit": d.get("fit", "cover"),
        }

    def apply_clock_style(self):
        """把配置里的时钟颜色/大小应用到时钟层（设置改动后立即生效）。"""
        self._clock.set_color(self.cfg.get("clock_color", "#FFFFFF") or "#FFFFFF")
        self._clock.set_size_scale(float(self.cfg.get("clock_size", 100) or 100) / 100.0)

    def apply_transform(self, spec=None):
        """把立绘缩放/偏移/fit 应用到当前视图（按换装独立记忆）。"""
        spec = spec or getattr(self, "_current", None)
        a = self._skin_adjust(spec) if spec is not None else {
            "art_scale": self.cfg.get("art_scale", 100) or 100,
            "art_offset_x": self.cfg.get("art_offset_x", 0) or 0,
            "art_offset_y": self.cfg.get("art_offset_y", 0) or 0,
            "fit": "cover",
        }
        scale = max(0.05, float(a["art_scale"]) / 100.0)
        off_x = float(a["art_offset_x"]) / 100.0
        off_y = float(a["art_offset_y"]) / 100.0
        fit = a.get("fit", "cover")
        if self._live2d is not None:
            self._live2d.set_transform(scale, off_x, off_y)
        if self._spine is not None:
            self._spine.set_transform(scale, off_x, off_y, fit=fit)
        self._static.set_transform(scale, off_x, off_y, fit=fit)

    @staticmethod
    def _spec_key(spec: RenderSpec) -> tuple:
        """内容指纹：kind + 资源路径。用于判断是否需要真正重新加载模型。"""
        extra = spec.extra or {}
        return (spec.kind, spec.path or "",
                str(extra.get("cache") or extra.get("model") or ""),
                spec.background or "")

    def _begin_loading(self):
        if self._loading_active:
            return
        self._loading_active = True
        try:
            self._loading.setGeometry(self.rect())
            self._loading.show()
            self._loading.raise_()
            QApplication.setOverrideCursor(Qt.WaitCursor)
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            self._loading_timer.start(8000)
        except Exception:
            pass

    def _end_loading(self):
        if not self._loading_active:
            return
        self._loading_active = False
        try:
            self._loading_timer.stop()
            self._loading.hide()
            QApplication.restoreOverrideCursor()
        except Exception:
            pass

    def _on_spine_loaded(self, _ok: bool):
        self._end_loading()

    def show_spec(self, spec: RenderSpec):
        key = self._spec_key(spec)
        self._current = spec
        style = self.cfg.get("bg_style", "dark")
        self.apply_transform(spec)
        if key == self._shown_key:
            # 同一内容重复显示（上移下移触发的选中、resize 等）：只同步背景，不重载模型
            self._update_background(spec.background, style)
            return
        if key == self._failed_key:
            # 同一内容此前加载失败过（坏缓存 / GL 不可用）：直接显示静态，
            # 不再每次 resize 都重试并闪一下加载提示；用户主动重选（set_specs）才会重试
            self._show_static(spec)
            return
        self._shown_key = key
        if spec.kind == "live2d" and self._live2d is not None:
            self._begin_loading()
            try:
                self._update_background(spec.background, style)
                self._stack.setCurrentWidget(self._live2d)
                self._live2d.load_model(spec.path)   # 失败会通过 load_failed 回退
            finally:
                self._end_loading()
            return
        if spec.kind == "spine" and self._spine is not None and spec.extra.get("cache"):
            self._begin_loading()
            self._update_background(spec.background, style)
            self._stack.setCurrentWidget(self._spine)
            # 后台线程解析缓存，完成后 loaded 信号里结束加载提示
            self._spine.load(spec.extra["cache"], spec.extra["dir"])
            return
        self._show_static(spec)

    def _show_static(self, spec: RenderSpec):
        static_path = spec.path if spec.kind == "static" else spec.background
        self._update_background(spec.background, self.cfg.get("bg_style", "dark"))
        if static_path:
            self._static.set_image(static_path)
        else:
            self._static.clear()
        self._stack.setCurrentWidget(self._static)

    def _on_live2d_failed(self, _err: str):
        self._failed_key = self._shown_key   # 记住失败内容，resize 等不重复重试
        self._shown_key = None               # 允许用户主动重选时重试
        spec = getattr(self, "_current", None)
        if spec is not None:
            self._show_static(spec)

    def _tick(self):
        if not self.isVisible():
            return                      # 隐藏/最小化/切到别的页签时不空转渲染
        cur = self._stack.currentWidget()
        if cur is not None:
            cur.update()

    # ------------------------------------------------------------------ 置顶
    def _keep_on_top(self):
        if self.preview:
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                                0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            self.raise_()
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        if not self.preview:
            self._keep_on_top()
            self.activateWindow()
            self.setFocus()

    # ------------------------------------------------------------------ 键盘
    def _install_hook(self):
        try:
            user32 = ctypes.windll.user32
            user32.SetWindowsHookExW.restype = ctypes.c_void_p
            user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC,
                                                 ctypes.c_void_p, wintypes.DWORD]
            user32.CallNextHookEx.restype = ctypes.c_ssize_t
            user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                              wintypes.WPARAM, wintypes.LPARAM]
            user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]

            def proc(nCode, wParam, lParam):
                if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    if not self._quitting:
                        self._quitting = True
                        QTimer.singleShot(0, self._quit)
                return user32.CallNextHookEx(None, nCode, wParam, lParam)

            self._hook_proc = _HOOKPROC(proc)
            self._hook = user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, self._hook_proc,
                ctypes.windll.kernel32.GetModuleHandleW(None), 0)
        except Exception:
            self._hook = None

    def keyPressEvent(self, e):
        if not self.preview:
            self._quit()
        else:
            super().keyPressEvent(e)

    def _unhook(self):
        if self._hook:
            try:
                ctypes.windll.user32.UnhookWindowsHookEx(ctypes.c_void_p(self._hook))
            except Exception:
                pass
            self._hook = None

    def _quit(self):
        self._quitting = True
        self._unhook()
        self.close()
        if self.standalone:
            app = QApplication.instance()
            if app is not None:
                app.quit()
        elif not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()

    def closeEvent(self, e):
        self._unhook()
        super().closeEvent(e)
        if not self.standalone and not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()
