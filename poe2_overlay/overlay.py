from __future__ import annotations

import ctypes
import logging
from dataclasses import replace

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QWidget

from poe2_overlay.config import OverlayConfig
from poe2_overlay.models import PriceTag

log = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040


class PriceOverlay(QWidget):
    def __init__(self, style: OverlayConfig) -> None:
        super().__init__()
        self._style = style
        self._tags: list[PriceTag] = []
        self._total: str | None = None
        self._debug: dict[str, tuple[int, int, int, int]] | None = None
        self._monitor: dict | None = None
        self._screen = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFont(QFont(style.font_family, style.font_size))

    def bind_monitor(self, monitor: dict, screen) -> None:
        self._monitor = monitor
        self._screen = screen
        self.setGeometry(screen.geometry())

    def update_style(
        self,
        font_size: int | None = None,
        font_family: str | None = None,
        text_color: str | None = None,
        background_color: str | None = None,
        border_color: str | None = None,
        pad_x: int | None = None,
        pad_y: int | None = None,
        show_total: bool | None = None,
    ) -> None:
        changes = {
            key: value
            for key, value in {
                "font_size": font_size,
                "font_family": font_family,
                "text_color": text_color,
                "background_color": background_color,
                "border_color": border_color,
                "pad_x": pad_x,
                "pad_y": pad_y,
                "show_total": show_total,
            }.items()
            if value is not None
        }
        if not changes:
            return
        self._style = replace(self._style, **changes)
        self.setFont(QFont(self._style.font_family, self._style.font_size))
        self.update()

    def set_debug_regions(self, regions: dict[str, tuple[int, int, int, int]] | None) -> None:
        """Zeichnet Such- und Optionsrahmen. Das Fenster bleibt klickdurchlässig."""
        cleaned: dict[str, tuple[int, int, int, int]] = {}
        for key, box in (regions or {}).items():
            if key in {"search", "options"} and box is not None:
                cleaned[key] = tuple(int(value) for value in box)
        self._debug = cleaned or None
        self._present()

    def set_tags(self, tags: list[PriceTag], total: str | None = None) -> None:
        new_tags = list(tags)
        new_total = (total or None) if new_tags else None
        if new_tags == self._tags and new_total == self._total:
            return
        self._tags = new_tags
        self._total = new_total
        self._present()

    def _present(self) -> None:
        if self._screen is not None:
            self.setGeometry(self._screen.geometry())
        if not self._tags and not self._debug:
            self.hide()
            return
        if not self.isVisible():
            self.show()
            apply_click_through(int(self.winId()))
        self.update()

    def paintEvent(self, _event) -> None:
        if self._monitor is None or self._screen is None:
            return
        if not self._tags and not self._debug:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dpr = self._screen.devicePixelRatio() or 1.0
        if self._debug:
            self._paint_debug(painter, dpr)
        if not self._tags:
            painter.end()
            return
        font = QFont(self._style.font_family, self._style.font_size)
        bg = _parse_color(self._style.background_color)
        border = _parse_color(self._style.border_color)
        text_color = _parse_color(self._style.text_color)
        accent = QColor(255, 214, 120)
        for tag in self._tags:
            label = f"★ {tag.price}" if tag.highlight else tag.price
            font.setBold(bool(tag.highlight))
            painter.setFont(font)
            metrics = painter.fontMetrics()
            local_x, local_y = self._to_local(tag.x, tag.y, dpr)
            line_h = max(1.0, tag.height / dpr)
            box_w = metrics.horizontalAdvance(label) + self._style.pad_x * 2
            box_h = max(line_h, metrics.height() + self._style.pad_y * 2)
            top = local_y + (line_h - box_h) / 2
            rect = QRectF(local_x, top, box_w, box_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QPen(accent if tag.highlight else border, 2.0 if tag.highlight else 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(accent if tag.highlight else text_color)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        total = self._total if self._style.show_total else None
        if total:
            self._paint_total(painter, dpr, total, bg, border, text_color)
        painter.end()

    def _paint_total(self, painter: QPainter, dpr: float, total: str, bg: QColor, border: QColor, text_color: QColor) -> None:
        font = QFont(self._style.font_family, self._style.font_size)
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        anchor_x = min(tag.x for tag in self._tags)
        last = max(self._tags, key=lambda tag: tag.y + tag.height)
        local_x, base_y = self._to_local(anchor_x, last.y + last.height, dpr)
        box_w = metrics.horizontalAdvance(total) + self._style.pad_x * 2
        box_h = metrics.height() + self._style.pad_y * 2
        top = base_y + max(4.0, 6.0 / max(dpr, 0.1))
        max_x = max(0.0, self.width() - box_w - 2)
        max_y = max(0.0, self.height() - box_h - 2)
        local_x = min(max(local_x, 0.0), max_x)
        top = min(max(top, 0.0), max_y)
        rect = QRectF(local_x, top, box_w, box_h)
        line_y = max(0.0, rect.top() - 3)
        painter.setPen(QPen(border, 1))
        painter.drawLine(int(rect.left()), int(line_y), int(rect.right()), int(line_y))
        fill = QColor(bg)
        fill.setAlpha(min(255, fill.alpha() + 24))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QPen(border, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(text_color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, total)

    def _paint_debug(self, painter: QPainter, dpr: float) -> None:
        styles = {
            "search": (QColor(200, 170, 110, 210), QColor(200, 170, 110, 36), "Suche"),
            "options": (QColor(120, 190, 150, 210), QColor(120, 190, 150, 28), "Optionen"),
        }
        for key, (pen_color, fill, label) in styles.items():
            box = self._debug.get(key) if self._debug else None
            if not box:
                continue
            x, y, width, height = box
            local_x, local_y = self._to_local(x, y, dpr)
            rect = QRectF(local_x, local_y, width / dpr, height / dpr)
            painter.setPen(QPen(pen_color, 2))
            painter.setBrush(fill)
            painter.drawRect(rect)
            painter.setPen(pen_color)
            painter.drawText(
                rect.adjusted(6, 4, -4, -4),
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                label,
            )

    def _to_local(self, phys_x: int, phys_y: int, dpr: float) -> tuple[float, float]:
        mon = self._monitor
        geo = self._screen.geometry()
        logical_x = geo.x() + (phys_x - int(mon["left"])) / dpr
        logical_y = geo.y() + (phys_y - int(mon["top"])) / dpr
        return logical_x - self.x(), logical_y - self.y()


def screen_for_monitor(app: QApplication, monitor: dict):
    for screen in app.screens():
        geo = screen.geometry()
        dpr = screen.devicePixelRatio() or 1.0
        phys_left = round(geo.x() * dpr)
        phys_top = round(geo.y() * dpr)
        phys_w = round(geo.width() * dpr)
        phys_h = round(geo.height() * dpr)
        if (
            abs(phys_left - int(monitor["left"])) <= 12
            and abs(phys_top - int(monitor["top"])) <= 12
            and abs(phys_w - int(monitor["width"])) <= 16
            and abs(phys_h - int(monitor["height"])) <= 16
        ):
            return screen
    log.warning("Kein Qt-Screen passt exakt auf den mss-Monitor, nutze den primären Screen")
    return app.primaryScreen()


def apply_click_through(hwnd: int) -> None:
    if not hwnd:
        return
    user32 = ctypes.windll.user32
    get_long = user32.GetWindowLongPtrW
    set_long = user32.SetWindowLongPtrW
    get_long.restype = ctypes.c_size_t
    get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
    set_long.restype = ctypes.c_size_t
    set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = ctypes.c_bool
    current = get_long(hwnd, GWL_EXSTYLE)
    set_long(
        hwnd,
        GWL_EXSTYLE,
        current
        | WS_EX_LAYERED
        | WS_EX_TRANSPARENT
        | WS_EX_TOPMOST
        | WS_EX_TOOLWINDOW
        | WS_EX_NOACTIVATE,
    )
    user32.SetWindowPos(
        hwnd,
        ctypes.c_void_p(HWND_TOPMOST),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
    )


def _parse_color(value: str) -> QColor:
    raw = value.strip().lstrip("#")
    if len(raw) == 6:
        return QColor(int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    if len(raw) == 8:
        return QColor(int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16), int(raw[6:8], 16))
    color = QColor(value)
    if not color.isValid():
        return QColor(243, 230, 197)
    return color
