"""背景生成：深色渐变 / 模糊压暗的立绘原图 / 用户自定义图片。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap


def _gradient(w: int, h: int) -> QPixmap:
    pm = QPixmap(w, h)
    pm.fill(QColor(8, 12, 20))
    p = QPainter(pm)
    g = QLinearGradient(0, 0, 0, h)
    g.setColorAt(0.0, QColor(16, 24, 40))
    g.setColorAt(0.55, QColor(10, 15, 26))
    g.setColorAt(1.0, QColor(5, 8, 14))
    p.fillRect(0, 0, w, h, g)
    p.end()
    return pm


def _cover_pil(w: int, h: int, path: str, blur: float = 0, brightness: float = 1.0,
               saturation: float = 1.0) -> QPixmap | None:
    """用 PIL 把图片按覆盖式缩放裁剪成 w×h，可选模糊/压暗/降饱和。失败返回 None。"""
    try:
        from PIL import Image, ImageEnhance, ImageFilter
        img = Image.open(path).convert("RGB")
        scale = max(w / img.width, h / img.height)
        nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
        img = img.resize((nw, nh), Image.LANCZOS)
        left = (nw - w) // 2
        top = (nh - h) // 2
        img = img.crop((left, top, left + w, top + h))
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(radius=blur))
        if brightness != 1.0:
            img = ImageEnhance.Brightness(img).enhance(brightness)
        if saturation != 1.0:
            img = ImageEnhance.Color(img).enhance(saturation)
        data = img.tobytes("raw", "RGB")
        from PySide6.QtGui import QImage
        qimg = QImage(data, w, h, w * 3, QImage.Format_RGB888).copy()
        return QPixmap.fromImage(qimg)
    except Exception:
        return None


def make_background(w: int, h: int, image_path: str | None = None,
                    style: str = "dark") -> QPixmap:
    """style:
    dark    = 纯深色渐变
    painting= 用立绘原图模糊压暗作背景
    image   = 用户自定义背景图（image_path），原样铺满
    """
    if style == "image" and image_path:
        pm = _cover_pil(w, h, image_path)
        if pm is not None:
            return pm
        return _gradient(w, h)
    if style == "painting" and image_path:
        pm = _cover_pil(w, h, image_path, blur=max(8, w // 45),
                        brightness=0.55, saturation=0.85)
        if pm is not None:
            return pm
    return _gradient(w, h)
