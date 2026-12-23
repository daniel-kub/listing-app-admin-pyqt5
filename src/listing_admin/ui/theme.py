"""Colours, fonts and icons. Everything follows `QPalette`, so it works in light and dark mode."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

import qtawesome
from PyQt5.QtCore import QObject, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPalette
from PyQt5.QtWidgets import QApplication

Tone = Literal["text", "muted", "brand", "orange", "green", "red", "blue", "gray"]
FontRole = Literal["body", "small", "medium", "heading", "subtitle", "title", "number", "big_number"]

RADIUS = 10
SPACING = 16

_LIGHT = {"brand": "#4f46e5", "orange": "#b45309", "green": "#15803d", "red": "#c62828", "blue": "#1d63c4"}
_DARK = {"brand": "#818cf8", "orange": "#fdba74", "green": "#6ee7a0", "red": "#ff8a80", "blue": "#7ab8ff"}


class _Theme(QObject):
    """Tells widgets to compute their colours again."""

    changed = pyqtSignal()


theme = _Theme()


def install(app: QApplication) -> None:
    app.paletteChanged.connect(lambda _: theme.changed.emit())


def mix(first: QColor, second: QColor, amount: float) -> QColor:
    """`amount` of the second colour, 0–1."""
    def channel(a: int, b: int) -> int:
        return round(a + (b - a) * amount)

    return QColor(
        channel(first.red(), second.red()), channel(first.green(), second.green()), channel(first.blue(), second.blue())
    )


def _palette(role: QPalette.ColorRole) -> QColor:
    return QApplication.palette().color(QPalette.Active, role)


def is_dark() -> bool:
    return _palette(QPalette.Window).lightness() < _palette(QPalette.WindowText).lightness()


def color(tone: Tone) -> QColor:
    if tone == "text":
        return _palette(QPalette.WindowText)
    if tone in ("muted", "gray"):
        return mix(opaque_text(), _palette(QPalette.Window), 0.35)
    return QColor((_DARK if is_dark() else _LIGHT)[tone])


def opaque_text() -> QColor:
    """macOS uses translucent text colours; blended here, so that they can be mixed further."""
    text = _palette(QPalette.WindowText)
    return mix(_palette(QPalette.Window), QColor(text.red(), text.green(), text.blue()), text.alphaF())


def panel_background() -> QColor:
    if is_dark():
        return mix(_palette(QPalette.Window), QColor("white"), 0.05)
    return _palette(QPalette.Base)


def border() -> QColor:
    return mix(_palette(QPalette.Window), opaque_text(), 0.2)


def soft_background() -> QColor:
    """A quiet fill for placeholders and neutral messages."""
    return mix(panel_background(), opaque_text(), 0.08)


def tint(tone: Tone, amount: float = 0.14) -> QColor:
    return mix(panel_background(), color(tone), amount)


def font(role: FontRole) -> QFont:
    scale, weight = {
        "body": (1.0, QFont.Normal),
        "small": (0.88, QFont.Normal),
        "medium": (0.95, QFont.DemiBold),
        "heading": (1.08, QFont.DemiBold),
        "subtitle": (1.25, QFont.DemiBold),
        "title": (1.6, QFont.Bold),
        "number": (2.0, QFont.DemiBold),
        "big_number": (3.0, QFont.DemiBold),
    }[role]
    result = QFont(QApplication.font())
    result.setPointSizeF(result.pointSizeF() * scale)
    result.setWeight(weight)
    return result


def text_width(metrics: QFontMetrics, text: str) -> int:
    return metrics.horizontalAdvance(text) + 1


# Icons

_NO_PROFILE = "no-profile"


@lru_cache(maxsize=512)
def _icon(name: str, rgb: str) -> QIcon:
    if name == _NO_PROFILE:  # a dashed outline of a person
        return qtawesome.icon(
            "ph.circle-dashed", "mdi6.account", options=[{"color": rgb}, {"color": rgb, "scale_factor": 0.55}]
        )
    return qtawesome.icon(f"mdi6.{name}", color=rgb)


def icon(name: str, tone: Tone = "text") -> QIcon:
    return _icon(name, _icon_color(tone).name())


def colored_icon(name: str, value: QColor) -> QIcon:
    return _icon(name, value.name())


def _icon_color(tone: Tone) -> QColor:
    return opaque_text() if tone == "text" else color(tone)


def paint_icon(painter: QPainter, rect: QRectF, name: str, tone: Tone) -> None:
    icon(name, tone).paint(painter, rect.toRect(), Qt.AlignCenter)
