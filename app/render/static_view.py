"""静态立绘渲染：把立绘按屏幕等比缩放（contain）居中显示，控件本身透明。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget


class StaticView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._pixmap: QPixmap | None = None
        self._path: str | None = None
        self._scale = 1.0
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._fit = "cover"

    def set_image(self, path: str) -> bool:
        pm = QPixmap(path)
        if pm.isNull():
            self._pixmap = None
            self._path = None
            self.update()
            return False
        self._pixmap = pm
        self._path = path
        self.update()
        return True

    def set_transform(self, scale: float = 1.0, offset_x: float = 0.0,
                      offset_y: float = 0.0, fit: str = "cover"):
        self._scale = max(0.05, float(scale))
        self._offset_x = float(offset_x)
        self._offset_y = float(offset_y)
        self._fit = fit if fit in ("cover", "contain") else "cover"
        self.update()

    def clear(self):
        self._pixmap = None
        self._path = None
        self.update()

    def paintEvent(self, _event):
        pm = self._pixmap
        if pm is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()
        if self._fit == "contain":
            scale = min(w / pm.width(), h / pm.height()) * self._scale
        else:
            scale = max(w / pm.width(), h / pm.height()) * self._scale
        dw, dh = int(pm.width() * scale), int(pm.height() * scale)
        # 锚点 = 画面中心：缩放时中心不动；偏移按屏幕比例叠加（y 正值向上）
        x = (w - dw) // 2 + int(self._offset_x * w)
        y = (h - dh) // 2 - int(self._offset_y * h)
        p.drawPixmap(x, y, dw, dh, pm)
        p.end()
