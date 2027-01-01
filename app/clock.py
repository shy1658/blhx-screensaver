"""时钟叠加层 —— 版式参照游戏内待机屏保（右下角）：

        01:14 PM
   ─────────────────
   🔋81%    SUNDAY / MAY / 26 / 2024
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

FONT_CANDIDATES = ["Segoe UI Light", "Bahnschrift Light", "Microsoft YaHei UI Light",
                   "Segoe UI", "Microsoft YaHei UI"]


def pick_font_family() -> str:
    from PySide6.QtGui import QFontDatabase
    families = set(QFontDatabase.families())
    for f in FONT_CANDIDATES:
        if f in families:
            return f
    return "Segoe UI"


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", wintypes.BYTE),
        ("BatteryFlag", wintypes.BYTE),
        ("BatteryLifePercent", wintypes.BYTE),
        ("SystemStatusFlag", wintypes.BYTE),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def battery_percent() -> int | None:
    """返回电量百分比；台式机/无电池返回 None。"""
    try:
        st = _SYSTEM_POWER_STATUS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            return None
        if st.BatteryFlag & 128:          # 无系统电池
            return None
        if st.BatteryLifePercent == 255:  # 未知
            return None
        return int(st.BatteryLifePercent)
    except Exception:
        return None


class ClockOverlay(QWidget):
    def __init__(self, parent=None, show_battery: bool = True, use_24h: bool = False,
                 color: str = "#FFFFFF", size_scale: float = 1.0):
        super().__init__(parent)
        self.show_battery = show_battery
        self.use_24h = use_24h
        self._color = QColor(color)
        self._size_scale = float(size_scale)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._family = pick_font_family()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._timer.start(1000)

    # ------------------------------------------------------------------
    def set_color(self, color: str):
        c = QColor(color)
        if c.isValid():
            self._color = c
            self.update()

    def set_size_scale(self, scale: float):
        self._size_scale = max(0.2, float(scale))
        self.update()

    def color_hex(self) -> str:
        return self._color.name()

    def _font(self, px: int) -> QFont:
        f = QFont(self._family)
        f.setPixelSize(max(8, px))
        f.setWeight(QFont.Light)
        return f

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w, h = self.width(), self.height()
        now = datetime.now()
        if self.use_24h:
            time_str, ampm = now.strftime("%H:%M"), ""
        else:
            time_str, ampm = now.strftime("%I:%M"), now.strftime("%p").upper()
        date_str = f"{now.strftime('%A').upper()} / {now.strftime('%B').upper()} / {now.day} / {now.year}"

        time_px = max(26, int(h * 0.092 * self._size_scale))
        ampm_px = max(12, int(time_px * 0.40))
        small_px = max(11, int(time_px * 0.155))

        f_time, f_ampm, f_small = self._font(time_px), self._font(ampm_px), self._font(small_px)
        fm_time, fm_ampm, fm_small = (QFontMetrics(f) for f in (f_time, f_ampm, f_small))

        time_w = fm_time.horizontalAdvance(time_str)
        ampm_w = fm_ampm.horizontalAdvance(ampm) if ampm else 0
        gap = int(time_px * 0.06) if ampm else 0
        block_w = time_w + gap + ampm_w

        date_w = fm_small.horizontalAdvance(date_str)
        batt = battery_percent() if self.show_battery else None
        batt_text = f"{batt}%" if batt is not None else ""
        batt_w = (fm_small.horizontalAdvance(batt_text) + int(small_px * 2.0)) if batt is not None else 0
        block_w = max(block_w, date_w + (batt_w + int(small_px * 1.2) if batt_w else 0))

        time_h = fm_time.height()
        row_h = fm_small.height()
        line_gap = int(time_px * 0.10)
        row_gap = int(time_px * 0.16)
        total_h = time_h + line_gap + 2 + row_gap + row_h

        margin_r = int(w * 0.045)
        margin_b = int(h * 0.075)
        right = w - margin_r
        left = right - block_w
        top = h - margin_b - total_h

        main_color = QColor(self._color)
        main_color.setAlpha(240)

        def draw_text(text: str, x: int, baseline: int, font: QFont, align_right=False):
            if align_right:
                x = x - QFontMetrics(font).horizontalAdvance(text)
            p.setFont(font)
            p.setPen(QColor(0, 0, 0, 110))
            p.drawText(x + 2, baseline + 2, text)
            p.setPen(main_color)
            p.drawText(x, baseline, text)

        base_time = top + fm_time.ascent()
        draw_text(time_str, left, base_time, f_time)
        if ampm:
            draw_text(ampm, left + time_w + gap, base_time, f_ampm)

        # 分隔线
        line_y = top + time_h + line_gap
        p.setPen(QPen(QColor(0, 0, 0, 90), 2))
        p.drawLine(left + 1, line_y + 2, right + 1, line_y + 2)
        line_color = QColor(self._color)
        line_color.setAlpha(215)
        p.setPen(QPen(line_color, 2))
        p.drawLine(left, line_y, right, line_y)

        # 底部行：左电量，右日期
        base_row = line_y + 2 + row_gap + fm_small.ascent()
        draw_text(date_str, right, base_row, f_small, align_right=True)
        if batt is not None:
            bx = left
            bw = int(small_px * 1.45)
            bh = int(small_px * 0.72)
            by = base_row - fm_small.ascent() + (fm_small.height() - bh) // 2
            batt_color = QColor(self._color)
            batt_color.setAlpha(235)
            pen = QPen(batt_color, max(1, small_px // 12))
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(bx, by, bw, bh, 2, 2)
            nub_w = max(2, small_px // 8)
            p.drawRect(bx + bw + 1, by + bh // 4, nub_w, bh // 2)
            fill_w = int((bw - 4) * batt / 100)
            p.setPen(Qt.NoPen)
            p.setBrush(batt_color)
            if fill_w > 0:
                p.drawRect(bx + 2, by + 2, fill_w, bh - 4)
            draw_text(batt_text, bx + bw + nub_w + int(small_px * 0.35), base_row, f_small)
        p.end()
