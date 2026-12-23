"""Pictures of a listing with an enlarged preview."""

from __future__ import annotations

from collections.abc import Callable

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt
from PyQt5.QtGui import QKeySequence, QNativeGestureEvent, QPainter, QPen
from PyQt5.QtWidgets import QAbstractButton, QFrame, QScrollArea, QShortcut, QSizePolicy, QWidget

from .. import theme
from ..tasks import Lifetime
from .basic import Button, Label, clear_layout, tooltip
from .feedback import EmptyState
from .forms import Dialog
from .layout import column, row
from .remote_image import RemoteImage

PREVIEW_HEIGHT = 380
MAX_ZOOM = 5.0
ZOOM_STEP = 1.5


class _ImageButton(QAbstractButton):
    """A picture that can be clicked and focused."""

    def __init__(self, image: RemoteImage, radius: int) -> None:
        super().__init__()
        self.image, self._radius = image, radius
        self.is_current = False
        image.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        column(self, 0).addWidget(image)
        self._ring = _Ring(self)

    def sizeHint(self) -> QSize:
        return QSize(200, PREVIEW_HEIGHT)

    def resizeEvent(self, event: QEvent) -> None:
        self._ring.setGeometry(self.rect())
        self._ring.raise_()

    def keyPressEvent(self, event: QEvent) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event: QEvent) -> None:
        super().focusInEvent(event)
        self._ring.update()

    def focusOutEvent(self, event: QEvent) -> None:
        super().focusOutEvent(event)
        self._ring.update()

    def paintEvent(self, event: QEvent) -> None:
        pass


class _Ring(QWidget):
    """Marks the current or focused picture, above the picture itself."""

    def __init__(self, button: _ImageButton) -> None:
        super().__init__(button)
        self._button = button
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event: QEvent) -> None:
        if not (self._button.is_current or self._button.hasFocus()):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(theme.color("brand"), 3))
        radius = self._button._radius
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), radius, radius)


class Gallery(QWidget):
    def __init__(self, life: Lifetime) -> None:
        super().__init__()
        self._life = life
        self._urls: tuple[str | None, ...] = ()
        self._name = ""
        self.index = 0
        layout = column(self, 10)
        self._empty = EmptyState("image-off-outline", "Brak zdjęć")
        self._empty.setFixedHeight(200)
        self._preview = _ImageButton(RemoteImage(radius=theme.RADIUS), theme.RADIUS)
        self._preview.setFixedHeight(PREVIEW_HEIGHT)
        self._preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._preview.setToolTip(tooltip("Powiększ zdjęcie"))
        self._preview.clicked.connect(self._enlarge)
        self._strip = QScrollArea()
        self._strip.setFrameShape(QFrame.NoFrame)
        self._strip.setWidgetResizable(True)
        self._strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._strip.setFocusPolicy(Qt.NoFocus)
        self._strip.setFixedHeight(86)
        self._strip.viewport().setAutoFillBackground(False)
        holder = QWidget()
        holder.setAutoFillBackground(False)
        self._thumbnails = row(holder, 8)
        self._strip.setWidget(holder)
        holder.setAutoFillBackground(False)
        for widget in (self._empty, self._preview, self._strip):
            layout.addWidget(widget)
        self._buttons: list[_ImageButton] = []
        self._show()

    def set_images(self, urls: tuple[str | None, ...], name: str) -> None:
        self._name = name
        if urls != self._urls:
            self._urls = urls
            clear_layout(self._thumbnails)
            self._buttons = []
            for position, url in enumerate(urls if len(urls) > 1 else ()):
                button = _ImageButton(RemoteImage(160, cover=True, radius=6, icon_size=24), 6)
                button.setFixedSize(68, 68)
                button.image.set_url(url)
                button.setAccessibleName(f"Zdjęcie {position + 1} z {len(urls)}")
                button.clicked.connect(lambda _, position=position: self.select(position))
                self._thumbnails.addWidget(button)
                self._buttons.append(button)
            self._thumbnails.addStretch(1)
        # The number of pictures may shrink after a refresh.
        self.index = max(0, min(self.index, len(urls) - 1))
        self._show()

    def select(self, index: int) -> None:
        self.index = index
        self._show()

    def _show(self) -> None:
        count = len(self._urls)
        self._empty.setVisible(count == 0)
        self._preview.setVisible(count > 0)
        self._strip.setVisible(count > 1)
        if count:
            self._preview.image.set_url(self._urls[self.index])
            self._preview.setAccessibleName(f"Powiększ zdjęcie {self.index + 1} z {count}: {self._name}")
        for position, button in enumerate(self._buttons):
            button.is_current = position == self.index
            button.update()

    def _enlarge(self) -> None:
        Lightbox(self.window(), self._urls, self.index, self.select, self._life).open()


class Lightbox(Dialog):
    def __init__(
        self, parent: QWidget, urls: tuple[str | None, ...], index: int, selected: Callable[[int], None],
        life: Lifetime,
    ) -> None:
        super().__init__(parent, "Podgląd zdjęcia", 700, life)
        self.setMinimumHeight(440)
        self.resize(max(700, min(1000, parent.width() - 40)), max(440, min(720, parent.height() - 60)))
        self._urls, self.index, self._selected = urls, index, selected
        self.zoom = 1.0
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)
        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setAlignment(Qt.AlignCenter)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._image = RemoteImage()
        self._scroll.setWidget(self._image)
        self._scroll.viewport().installEventFilter(self)
        self.body.addWidget(self._scroll, 1)

        bar = QWidget()
        buttons = row(bar, 8, (14, 12, 14, 12))
        self.previous_button = Button("Poprzednie", icon="chevron-left")
        self.next_button = Button("Następne", icon="chevron-right")
        self._position = Label()
        self.zoom_out_button = Button("Pomniejsz", "icon", "magnify-minus-outline")
        self.zoom_in_button = Button("Powiększ", "icon", "magnify-plus-outline")
        close = Button("Zamknij")
        for widget in (self.previous_button, self._position, self.next_button):
            buttons.addWidget(widget)
        buttons.addStretch(1)
        buttons.addWidget(self.zoom_out_button)
        buttons.addWidget(self.zoom_in_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        self.body.addWidget(bar)

        self.previous_button.clicked.connect(lambda: self.show_image(self.index - 1))
        self.next_button.clicked.connect(lambda: self.show_image(self.index + 1))
        self.zoom_out_button.clicked.connect(lambda: self.set_zoom(self.zoom / ZOOM_STEP))
        self.zoom_in_button.clicked.connect(lambda: self.set_zoom(self.zoom * ZOOM_STEP))
        close.clicked.connect(self.reject)
        for keys, button in (
            ("Left", self.previous_button), ("Right", self.next_button), ("Ctrl+-", self.zoom_out_button),
            ("Ctrl++", self.zoom_in_button), ("Ctrl+=", self.zoom_in_button),
        ):
            QShortcut(QKeySequence(keys), self).activated.connect(button.click)
        self.show_image(index)

    def show_image(self, index: int) -> None:
        if not 0 <= index < len(self._urls):
            return
        self.index = index
        self._selected(index)
        self._image.set_url(self._urls[index])
        self._position.setText(f"{index + 1} z {len(self._urls)}")
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(self._urls) - 1)
        self.set_zoom(1)

    def set_zoom(self, zoom: float) -> None:
        self.zoom = min(max(zoom, 1.0), MAX_ZOOM)
        self.zoom_out_button.setEnabled(self.zoom > 1)
        self.zoom_in_button.setEnabled(self.zoom < MAX_ZOOM)
        self._fit()

    def _fit(self) -> None:
        area = self._scroll.maximumViewportSize()
        bars = (self._scroll.horizontalScrollBar(), self._scroll.verticalScrollBar())
        # Keeps the middle of the visible part in the middle.
        centres = [(bar.value() + bar.pageStep() / 2) / max(1, bar.maximum() + bar.pageStep()) for bar in bars]
        self._image.resize(round(area.width() * self.zoom), round(area.height() * self.zoom))
        for bar, centre in zip(bars, centres):
            bar.setValue(round(centre * (bar.maximum() + bar.pageStep()) - bar.pageStep() / 2))

    def eventFilter(self, watched: QWidget, event: QEvent) -> bool:
        if event.type() == QEvent.Resize:
            self._fit()
        elif event.type() == QEvent.NativeGesture and isinstance(event, QNativeGestureEvent):
            if event.gestureType() == Qt.ZoomNativeGesture:
                self.set_zoom(self.zoom * (1 + event.value()))
                return True
        return False
