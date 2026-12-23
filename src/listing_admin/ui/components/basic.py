"""Text, buttons and other small building blocks."""

from __future__ import annotations

import html

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFocusEvent, QFontMetrics, QKeyEvent, QPainter, QPalette, QPen, QTextDocument, QTextOption
from PyQt5.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit,
    QPlainTextEdit, QPushButton, QSizePolicy, QTextEdit, QWidget,
)

from .. import theme
from ..theme import FontRole, Tone


def tooltip(text: str) -> str:
    """Tooltips detect rich text on their own, so data has to be escaped and marked as HTML."""
    return f"<span>{html.escape(text)}</span>" if text else ""


def button_text(text: str) -> str:
    """A single `&` would become a keyboard mnemonic."""
    return text.replace("&", "&&")


def clear_layout(layout: QLayout) -> None:
    while (item := layout.takeAt(0)) is not None:
        if widget := item.widget():
            widget.hide()
            widget.deleteLater()
        elif inner := item.layout():
            clear_layout(inner)


class Label(QLabel):
    """Short text, always shown literally."""

    def __init__(
        self, text: str = "", tone: Tone = "text", role: FontRole = "body", wrap: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setText(text)
        self.setFont(theme.font(role))
        self.setWordWrap(wrap)
        self._tone: Tone = tone
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)

    def set_tone(self, tone: Tone) -> None:
        if tone != self._tone:
            self._tone = tone
            self._apply_theme()

    def _apply_theme(self) -> None:
        palette = QPalette()
        if self._tone != "text":
            palette.setColor(QPalette.WindowText, theme.color(self._tone))
        self.setPalette(palette)


class ElidedLabel(QWidget):
    """One line that ends with "…" when it does not fit; the tooltip then shows all of it."""

    def __init__(self, text: str = "", tone: Tone = "text", role: FontRole = "body") -> None:
        super().__init__()
        self._text = ""
        self._tone: Tone = tone
        self.setFont(theme.font(role))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        theme.theme.changed.connect(self.update)
        self.set_text(text)

    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> None:
        # Line breaks would otherwise be drawn as boxes.
        text = " ".join(text.split())
        if text != self._text:
            self._text = text
            self.setAccessibleName(text)
            self.updateGeometry()
            self._update_tooltip()
            self.update()

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(self.font())
        return QSize(theme.text_width(metrics, self._text), metrics.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(min(24, self.sizeHint().width()), self.sizeHint().height())

    def _update_tooltip(self) -> None:
        self.setToolTip(tooltip(self._text) if self.sizeHint().width() > self.width() else "")

    def resizeEvent(self, event: QEvent) -> None:
        self._update_tooltip()

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setPen(theme.color(self._tone))
        text = QFontMetrics(self.font()).elidedText(self._text, Qt.ElideRight, self.width())
        painter.drawText(self.rect(), int(Qt.AlignVCenter | Qt.AlignLeft | Qt.TextSingleLine), text)


class TextBlock(QTextEdit):
    """Selectable text of any length, wrapped even inside very long words. Never interpreted as HTML."""

    def __init__(
        self, text: str = "", tone: Tone = "text", role: FontRole = "body",
        align: Qt.AlignmentFlag = Qt.AlignLeft,
    ) -> None:
        super().__init__()
        self._tone: Tone = tone
        option = QTextOption(align)
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        # A copy used only for measuring, so that asking for the height never disturbs the visible text.
        self._measure = QTextDocument(self)
        for document in (self.document(), self._measure):
            document.setDocumentMargin(0)
            document.setDefaultTextOption(option)
            document.setDefaultFont(theme.font(role))
        self.setFont(theme.font(role))
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setUndoRedoEnabled(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setFocusPolicy(Qt.ClickFocus)
        self.viewport().setAutoFillBackground(False)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)
        self.set_text(text)

    def text(self) -> str:
        return self._measure.toPlainText()

    def set_text(self, text: str) -> None:
        if text != self._measure.toPlainText():
            self.setPlainText(text)
            self._measure.setPlainText(text)
            self.setAccessibleName(text)
            self.updateGeometry()

    def _apply_theme(self) -> None:
        palette = QPalette()
        palette.setColor(QPalette.Text, theme.color(self._tone))
        palette.setColor(QPalette.Base, QColor(0, 0, 0, 0))
        self.setPalette(palette)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        self._measure.setTextWidth(max(width, 1))
        return int(self._measure.size().height()) + 1

    def sizeHint(self) -> QSize:
        self._measure.setTextWidth(-1)
        width = min(int(self._measure.idealWidth()) + 2, 480)
        return QSize(width, self.heightForWidth(self.width() if self.width() > 40 else width))

    def minimumSizeHint(self) -> QSize:
        return QSize(40, QFontMetrics(self.font()).height())

    def wheelEvent(self, event: QEvent) -> None:
        event.ignore()  # the surrounding page scrolls

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        if event.reason() != Qt.PopupFocusReason:
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)


class IconLabel(QWidget):
    def __init__(self, name: str, tone: Tone = "text", size: int = 18) -> None:
        super().__init__()
        self._name = name
        self._tone: Tone = tone
        self.setFixedSize(size, size)
        theme.theme.changed.connect(self.update)

    def set_icon(self, name: str, tone: Tone) -> None:
        self._name, self._tone = name, tone
        self.update()

    def paintEvent(self, event: QEvent) -> None:
        theme.paint_icon(QPainter(self), QRectF(self.rect()), self._name, self._tone)


class Spinner(QWidget):
    def __init__(self, size: int = 18, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAccessibleName("Ładowanie…")
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._advance)

    def _advance(self) -> None:
        self._angle = (self._angle + 24) % 360
        self.update()

    def showEvent(self, event: QEvent) -> None:
        self._timer.start()

    def hideEvent(self, event: QEvent) -> None:
        self._timer.stop()

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width = max(2.0, self.width() / 9)
        area = QRectF(self.rect()).adjusted(width, width, -width, -width)
        painter.setPen(QPen(theme.color("muted"), width, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(area, -self._angle * 16, 270 * 16)


class Button(QPushButton):
    """A push button: "primary" in the brand colour, "danger" in red, "plain" or "icon"."""

    def __init__(self, text: str, kind: str = "plain", icon: str | None = None, large: bool = False) -> None:
        super().__init__(button_text(text) if kind != "icon" else "")
        self._kind, self._icon_name, self._large = kind, icon, large
        self._spinner: Spinner | None = None
        self.setAccessibleName(text)
        # Explicit, because macOS would otherwise leave buttons out of the Tab order.
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAutoDefault(False)
        if kind == "icon":
            self.setToolTip(tooltip(text))
        if large:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)

    def set_text(self, text: str) -> None:
        self.setText(button_text(text))
        self.setAccessibleName(text)

    def set_busy(self, is_busy: bool) -> None:
        """Shows a progress indicator next to the text."""
        if is_busy and self._spinner is None:
            self._spinner = Spinner(16, self)
        if self._spinner is not None:
            self._spinner.setVisible(is_busy)
            self._place_spinner()

    def _place_spinner(self) -> None:
        if self._spinner is not None:
            self._spinner.move(8, (self.height() - self._spinner.height()) // 2)

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        self._place_spinner()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def _apply_theme(self) -> None:
        text, brand, dark = theme.opaque_text(), theme.color("brand"), theme.is_dark()
        vertical, horizontal = (4, 4) if self._kind == "icon" else ((7, 14) if self._large else (4, 12))
        clear = "transparent"
        surface = theme.panel_background()
        if self._kind in ("primary", "danger"):
            base = brand if self._kind == "primary" else QColor("#d1453b" if dark else "#c62828")
            ink = QColor("#12102e") if dark and self._kind == "primary" else QColor("white")
            fill = edge = base.name()
            focus = theme.mix(base, text, 0.65)
        elif self._kind == "icon":
            base, ink, fill, edge, focus = surface, text, clear, clear, brand
        else:
            base, ink, focus = theme.mix(surface, text, 0.12 if dark else 0), text, brand
            fill, edge = base.name(), theme.border().name()
        disabled_ink = theme.mix(text, surface, 0.6).name()
        disabled_fill = clear if self._kind == "icon" else theme.mix(surface, text, 0.07).name()
        # The thicker focus border takes its extra pixel from the padding, so nothing moves.
        self.setStyleSheet(f"""
            QPushButton {{ background: {fill}; color: {ink.name()}; border: 1px solid {edge};
                border-radius: 7px; padding: {vertical + 1}px {horizontal + 1}px; }}
            QPushButton:hover {{ background: {theme.mix(base, text, 0.1).name()}; }}
            QPushButton:pressed {{ background: {theme.mix(base, text, 0.2).name()}; }}
            QPushButton:focus {{ border: 2px solid {focus.name()}; padding: {vertical}px {horizontal}px; }}
            QPushButton:disabled {{ background: {disabled_fill}; color: {disabled_ink}; border-color: {disabled_fill}; }}
        """)
        if self._icon_name:
            self.setIcon(theme.colored_icon(self._icon_name, ink))
            self.setIconSize(QSize(18, 18))


def field_style(kind: str, vertical: int, horizontal: int) -> str:
    """A visible frame in both themes; the native one disappears on a white background."""
    base = theme.mix(theme.panel_background(), QColor("black"), 0.25) if theme.is_dark() else theme.panel_background()
    disabled = theme.mix(base, theme.opaque_text(), 0.06).name()
    edge = theme.mix(theme.border(), theme.opaque_text(), 0.15).name()
    return f"""
        {kind} {{ background: {base.name()}; border: 1px solid {edge}; border-radius: 6px;
            padding: {vertical + 1}px {horizontal + 1}px; }}
        {kind}:focus {{ border: 2px solid {theme.color("brand").name()}; padding: {vertical}px {horizontal}px; }}
        {kind}:disabled {{ background: {disabled}; color: {theme.color("muted").name()}; }}
    """


class TextField(QLineEdit):
    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)

    def _apply_theme(self) -> None:
        self.setStyleSheet(field_style("QLineEdit", 3, 5))


class TextArea(QPlainTextEdit):
    """Tab leaves the field instead of being typed into it."""

    def __init__(self, lines: int) -> None:
        super().__init__()
        self.setTabChangesFocus(True)
        self.setFixedHeight(QFontMetrics(self.font()).lineSpacing() * lines + 18)
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)

    def _apply_theme(self) -> None:
        self.setStyleSheet(field_style("QPlainTextEdit", 1, 1))


class LinkButton(QAbstractButton):
    """Text that opens another screen. Shortened to the available width."""

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self._title = ""
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        theme.theme.changed.connect(self.update)
        self.set_text(text)

    def title(self) -> str:
        return self._title

    def set_text(self, text: str) -> None:
        text = " ".join(text.split())
        if text != self._title:
            self._title = text
            self.setAccessibleName(text)
            self._update_tooltip()
            self.updateGeometry()
            self.update()

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(self.font())
        return QSize(theme.text_width(metrics, self._title) + 4, metrics.height() + 4)

    def minimumSizeHint(self) -> QSize:
        return QSize(min(30, self.sizeHint().width()), self.sizeHint().height())

    def _update_tooltip(self) -> None:
        self.setToolTip(tooltip(self._title) if self.sizeHint().width() > self.width() else "")

    def resizeEvent(self, event: QEvent) -> None:
        self._update_tooltip()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = theme.color("brand")
        if self.hasFocus():
            painter.setPen(QPen(color, 1.5))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
        font = self.font()
        font.setUnderline(self.underMouse())
        painter.setFont(font)
        painter.setPen(color)
        area = self.rect().adjusted(2, 0, -2, 0)
        text = QFontMetrics(font).elidedText(self._title, Qt.ElideRight, area.width())
        painter.drawText(area, int(Qt.AlignVCenter | Qt.AlignLeft | Qt.TextSingleLine), text)


class ComboBox(QComboBox):
    """A choice of values. `chosen` is emitted only for choices made by the user."""

    chosen = pyqtSignal(object)

    def __init__(self, name: str, choices: list[tuple[object, str]]) -> None:
        super().__init__()
        self._values: list[object] = []
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.set_choices(choices)
        self.activated[int].connect(lambda index: self.chosen.emit(self._values[index]))

    def set_choices(self, choices: list[tuple[object, str]]) -> None:
        selected = self.value()
        self.clear()
        self._values = [value for value, _ in choices]
        self.addItems([label for _, label in choices])
        self.select(selected)

    def value(self) -> object:
        index = self.currentIndex()
        return self._values[index] if 0 <= index < len(self._values) else None

    def select(self, value: object) -> None:
        if value in self._values:
            self.setCurrentIndex(self._values.index(value))

    def wheelEvent(self, event: QEvent) -> None:
        event.ignore()  # scrolling the page must not change the choice


class _Segment(QAbstractButton):
    def __init__(self, text: str) -> None:
        super().__init__()
        self._title = text
        self.setCheckable(True)
        self.setAccessibleName(text)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(theme.font("medium"))
        return QSize(theme.text_width(metrics, self._title) + 24, metrics.height() + 12)

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        if self.isChecked():
            painter.setPen(QPen(theme.border(), 1))
            painter.setBrush(theme.mix(theme.panel_background(), QColor("white"), 0.14 if theme.is_dark() else 1))
            painter.drawRoundedRect(area, 6, 6)
        if self.hasFocus():
            painter.setPen(QPen(theme.color("brand"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(area, 6, 6)
        painter.setFont(theme.font("medium" if self.isChecked() else "body"))
        painter.setPen(theme.opaque_text() if self.isChecked() or self.underMouse() else theme.color("muted"))
        painter.drawText(self.rect(), Qt.AlignCenter, self._title)


class SegmentedControl(QWidget):
    """Tabs above a list."""

    chosen = pyqtSignal(object)

    def __init__(self, name: str, choices: list[tuple[object, str]]) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self._values = [value for value, _ in choices]
        self._group = QButtonGroup(self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        for index, (_, text) in enumerate(choices):
            segment = _Segment(text)
            self._group.addButton(segment, index)
            layout.addWidget(segment)
        self._group.buttonClicked[int].connect(lambda index: self.chosen.emit(self._values[index]))
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        theme.theme.changed.connect(self.update)

    def select(self, value: object) -> None:
        self._group.button(self._values.index(value)).setChecked(True)

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.mix(QApplication.palette().color(QPalette.Window), theme.opaque_text(), 0.1))
        painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
