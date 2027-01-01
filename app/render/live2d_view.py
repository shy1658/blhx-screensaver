"""Live2D 渲染（live2d-py + QOpenGLWidget）。

- 透明 GL 控件（WA_TranslucentBackground + clearBuffer 透明），叠在背景之上
- 默认只循环 idle 待机动作；点击角色可触发触摸动作
- 鼠标移动让角色视线跟随（不影响退出逻辑）
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from .glbg import GLBackground

try:
    import live2d
    HAS_LIVE2D = True
except Exception:  # pragma: no cover
    live2d = None
    HAS_LIVE2D = False

IDLE_GROUP = "idle"
TOUCH_GROUPS = ["touch_head", "touch_body", "touch_special", "main_1", "main_2", "main_3"]

DEBUG = os.environ.get("BLHX_L2D_DEBUG") == "1"
OPAQUE = os.environ.get("BLHX_L2D_OPAQUE") == "1"


class Live2DView(QOpenGLWidget):
    load_failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        if not OPAQUE:
            self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.background = GLBackground()
        self._model = None
        self._path: str | None = None
        self._groups: dict[str, int] = {}
        self._ready = False
        self._pending_path: str | None = None
        self._scale = 1.0
        self._offset = (0.0, 0.0)
        self._frames = 0
        self.error: str = ""

    # ------------------------------------------------------------------ GL
    def initializeGL(self):
        if not HAS_LIVE2D:
            self.error = "live2d-py 未安装"
            return
        try:
            live2d.init()          # 平台管理器，必须先于 glInit
            live2d.glInit()
            self._ready = True
            if DEBUG:
                print("[l2d] glInit ok", flush=True)
        except Exception as e:
            self.error = f"OpenGL 初始化失败: {e}"
            self._ready = False
        if self._pending_path:
            p, self._pending_path = self._pending_path, None
            self._load_now(p)

    def resizeGL(self, w: int, h: int):
        if self._model is not None:
            try:
                self._model.Resize(w, h)
                self._apply_transform()
                if DEBUG:
                    print(f"[l2d] resize {w}x{h}", flush=True)
            except Exception as e:
                if DEBUG:
                    print("[l2d] resize err:", e, flush=True)

    def paintGL(self):
        if self._pending_path and self._ready:
            p, self._pending_path = self._pending_path, None
            self._load_now(p)
        if OPAQUE:
            live2d.clearBuffer(0.10, 0.11, 0.16, 1.0)
        else:
            live2d.clearBuffer()          # 透明清屏
        self.background.draw()            # 背景画进 GL（时钟等控件仍在其上）
        m = self._model
        if m is None:
            return
        try:
            m.Update()
            if m.IsMotionFinished():
                self._start_idle()
            m.Draw()
            self._frames += 1
            if DEBUG and self._frames % 30 == 1:
                print(f"[l2d] frame {self._frames} canvas={m.GetCanvasSize()} "
                      f"ppu={m.GetPixelsPerUnit()}", flush=True)
        except Exception as e:
            self.error = f"绘制失败: {e}"
            if DEBUG:
                print("[l2d] draw err:", e, flush=True)

    # ------------------------------------------------------------------ 模型
    def load_model(self, path: str) -> bool:
        """请求加载模型。GL 上下文未就绪时推迟到首次绘制，返回 True 表示已受理。"""
        self._path = path
        if not self._ready:
            self._pending_path = path
            return True
        self.makeCurrent()
        try:
            return self._load_now(path)
        finally:
            self.doneCurrent()

    def _load_now(self, path: str) -> bool:
        """在当前 GL 上下文中真正加载模型。"""
        try:
            m = live2d.Model()
            m.LoadModelJson(path)
            m.Resize(max(1, self.width()), max(1, self.height()))
            m.SetAutoBreath(True)
            m.SetAutoBlink(True)
            self._groups = dict(m.GetMotionGroups() or {})
            self._model = m
            self._apply_transform()
            self._start_idle()
            self.error = ""
            if DEBUG:
                print(f"[l2d] loaded {path} groups={self._groups} "
                      f"canvas={m.GetCanvasSize()} ppu={m.GetPixelsPerUnit()}", flush=True)
            return True
        except Exception as e:
            self.error = f"模型加载失败: {e}"
            self._model = None
            if DEBUG:
                print("[l2d] load err:", e, flush=True)
            self.load_failed.emit(self.error)
            return False

    def unload(self):
        self._model = None
        self._groups = {}
        self.update()

    def set_transform(self, scale: float = 1.0, offset_x: float = 0.0,
                      offset_y: float = 0.0):
        self._scale = scale
        self._offset = (offset_x, offset_y)
        self._apply_transform()
        self.update()

    def _apply_transform(self):
        m = self._model
        if m is None:
            return
        try:
            m.SetScale(self._scale)
            # SetOffset 的单位是「画布单位」，这里把「屏幕宽高比例」换算过去，
            # 与静态立绘 / Spine 的偏移语义保持一致（正值向上/向右）
            cw, ch = m.GetCanvasSize()
            w, h = max(1, self.width()), max(1, self.height())
            ppu = min(w / cw, h / ch) if cw and ch else 1.0
            dx = self._offset[0] * w / ppu
            dy = self._offset[1] * h / ppu
            m.SetOffset(dx, dy)
        except Exception:
            pass

    # ------------------------------------------------------------------ 动作
    def _start_idle(self):
        m = self._model
        if m is None or not self._groups:
            return
        group = IDLE_GROUP if IDLE_GROUP in self._groups else next(iter(self._groups))
        try:
            m.StartRandomMotion(group, live2d.MotionPriority.IDLE)
        except Exception:
            pass

    def trigger_touch(self) -> bool:
        m = self._model
        if m is None:
            return False
        cands = [g for g in TOUCH_GROUPS if g in self._groups]
        if not cands:
            return False
        import random
        try:
            m.StartRandomMotion(random.choice(cands), live2d.MotionPriority.NORMAL)
            return True
        except Exception:
            return False

    def motion_groups(self) -> dict[str, int]:
        return dict(self._groups)

    # ------------------------------------------------------------------ 交互
    def mouseMoveEvent(self, e):
        m = self._model
        if m is not None:
            try:
                m.Drag(e.position().x(), e.position().y())
            except Exception:
                pass

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.trigger_touch()
