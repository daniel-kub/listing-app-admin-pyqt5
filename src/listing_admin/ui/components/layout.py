"""Frames, columns and rows shared by the screens."""

from __future__ import annotations

from collections.abc import Callable

from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QBoxLayout, QFrame, QHBoxLayout, QLayout, QLayoutItem, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import theme
from .basic import Label, TextBlock


def column(parent: QWidget | None = None, spacing: int = 10, margins: tuple[int, int, int, int] = (0, 0, 0, 0)) -> QVBoxLayout:
    layout = QVBoxLayout() if parent is None else QVBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


def row(parent: QWidget | None = None, spacing: int = 8, margins: tuple[int, int, int, int] = (0, 0, 0, 0)) -> QHBoxLayout:
    layout = QHBoxLayout() if parent is None else QHBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


class Frame(QWidget):
    """A rounded background. Colours are functions, so they follow the theme."""

    def __init__(
        self, background: Callable[[], QColor], border: Callable[[], QColor] | None = None, radius: int = 8,
    ) -> None:
        super().__init__()
        self._background, self._border, self._radius = background, border, radius
        theme.theme.changed.connect(self.update)

    def set_colors(self, background: Callable[[], QColor], border: Callable[[], QColor] | None) -> None:
        self._background, self._border = background, border
        self.update()

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(self._border(), 1) if self._border else Qt.NoPen)
        painter.setBrush(self._background())
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self._radius, self._radius)


class Panel(Frame):
    """A titled group of information or controls. Add content to `body`."""

    def __init__(self, title: str) -> None:
        super().__init__(theme.panel_background, theme.border, theme.RADIUS)
        self.body = column(self, 10, (theme.SPACING,) * 4)
        self.body.addWidget(Label(title, role="heading"))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)


class Divider(QWidget):
    def __init__(self, vertical: bool = False) -> None:
        super().__init__()
        self.setFixedWidth(1) if vertical else self.setFixedHeight(1)
        theme.theme.changed.connect(self.update)

    def paintEvent(self, event: QEvent) -> None:
        QPainter(self).fillRect(self.rect(), theme.border())


class InfoLine(QWidget):
    """A label on the left and any widget on the right."""

    def __init__(self, label: str, value: QWidget, long_label: bool = False) -> None:
        super().__init__()
        layout = row(self, 12)
        # Names of filters come from the server and may be long; fixed labels are always short.
        name = TextBlock(label, tone="muted") if long_label else Label(label, tone="muted")
        layout.addWidget(name, 1 if long_label else 0, Qt.Alignment() if long_label else Qt.AlignTop)
        if isinstance(value, TextBlock):
            layout.addWidget(value, 1)
        else:
            layout.addStretch(1)
            layout.addWidget(value, 100)


class InfoRow(InfoLine):
    """A label with selectable text."""

    def __init__(self, label: str, value: str | None = None, long_label: bool = False) -> None:
        self._value = TextBlock(align=Qt.AlignRight)
        super().__init__(label, self._value, long_label)
        self._value.setAccessibleDescription(label)
        self.set_value(value)

    def set_value(self, value: str | None) -> None:
        self._value.set_text("—" if value is None else value)


class ScrollPage(QScrollArea):
    """A vertically scrolled page with centred content of a limited width."""

    def __init__(self, max_width: int, margin: int = 24, spacing: int = 20) -> None:
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        outer = QWidget()
        outer_layout = column(outer, 0, (margin,) * 4)
        content = QWidget()
        content.setMaximumWidth(max_width)
        self.body = column(content, spacing)
        outer_layout.addWidget(content)
        outer_layout.addStretch(1)
        self.setWidget(outer)
        # The page shows the window's own background.
        self.viewport().setAutoFillBackground(False)
        outer.setAutoFillBackground(False)

    def minimumSizeHint(self) -> QSize:
        return QSize(200, 100)

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        self.widget().setMaximumWidth(self.viewport().width())


class Columns(QWidget):
    """A main column with a side one; stacked when narrow. Only the direction changes, so widgets and
    the text typed into them stay."""

    STACK_BELOW = 720
    SIDE_WIDTH = 340

    def __init__(self) -> None:
        super().__init__()
        self._layout = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(20)
        self._side = QWidget()
        main = QWidget()
        self.main = column(main, 20)
        self.side = column(self._side, 20)
        self._layout.addWidget(main, 1, Qt.AlignTop)
        self._layout.addWidget(self._side, 0, Qt.AlignTop)
        self._side.setFixedWidth(self.SIDE_WIDTH)

    @property
    def is_stacked(self) -> bool:
        return self._layout.direction() == QBoxLayout.TopToBottom

    def minimumSizeHint(self) -> QSize:
        return QSize(200, super().minimumSizeHint().height())

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        is_narrow = self.width() < self.STACK_BELOW
        if is_narrow == self.is_stacked:
            return
        self._layout.setDirection(QBoxLayout.TopToBottom if is_narrow else QBoxLayout.LeftToRight)
        self._side.setMinimumWidth(0 if is_narrow else self.SIDE_WIDTH)
        self._side.setMaximumWidth(16777215 if is_narrow else self.SIDE_WIDTH)
        self.updateGeometry()


class FlowLayout(QLayout):
    """Places widgets in a row and wraps them when there is no more room."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 10) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._gap = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientations:
        return Qt.Orientations(Qt.Horizontal)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:
        sizes = [item.sizeHint() for item in self._items if not item.isEmpty()]
        width = sum(size.width() + self._gap for size in sizes) - self._gap
        return QSize(max(width, 0), max((size.height() for size in sizes), default=0))

    def minimumSize(self) -> QSize:
        sizes = [item.minimumSize() for item in self._items if not item.isEmpty()]
        return QSize(max((size.width() for size in sizes), default=0), max((size.height() for size in sizes), default=0))

    def _arrange(self, rect: QRect, move: bool) -> int:
        """Returns the height it takes."""
        lines: list[list[tuple[QLayoutItem, QSize]]] = [[]]
        x = 0
        for item in self._items:
            if item.isEmpty():
                continue
            size = item.sizeHint().expandedTo(item.minimumSize()).boundedTo(QSize(max(rect.width(), 1), 10_000))
            if lines[-1] and x + size.width() > rect.width():
                lines.append([])
                x = 0
            lines[-1].append((item, size))
            x += size.width() + self._gap
        y = rect.y()
        for line in lines:
            height = max((size.height() for _, size in line), default=0)
            x = rect.x()
            for item, size in line:
                if move:
                    item.setGeometry(QRect(QPoint(x, y + (height - size.height()) // 2), size))
                x += size.width() + self._gap
            y += height + self._gap
        return max(0, y - self._gap - rect.y())


def flow(spacing: int = 10) -> tuple[QWidget, FlowLayout]:
    widget = QWidget()
    policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
    policy.setHeightForWidth(True)
    widget.setSizePolicy(policy)
    return widget, FlowLayout(widget, spacing)


def labeled(text: str, field: QWidget) -> QWidget:
    """A caption on the left of a compact control."""
    widget = QWidget()
    layout = row(widget, 6)
    caption = Label(text)
    caption.setBuddy(field)
    layout.addWidget(caption)
    layout.addWidget(field)
    return widget
