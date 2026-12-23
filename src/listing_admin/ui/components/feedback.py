"""Badges, banners, errors, toasts and the states of loaded data."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt5.QtCore import QEvent, QPoint, QRectF, QSize, Qt
from PyQt5.QtGui import QFontMetrics, QPainter
from PyQt5.QtWidgets import QSizePolicy, QStackedLayout, QVBoxLayout, QWidget

from ...core.app_model import AppModel, Toast
from ...core.errors import APIError
from ...core.models import ListingStatus, UserState
from ...core.reports import ReportReason, ReportStatus
from ...core.resource import Resource
from .. import theme
from ..tasks import Lifetime
from ..theme import Tone
from .basic import Button, IconLabel, Label, Spinner
from .layout import Frame, column, row


# Badges

@dataclass(frozen=True)
class Badge:
    """Status as icon and text, so that it never depends on colour alone."""

    text: str
    icon: str
    tone: Tone


BANNED = Badge("Zbanowany", "cancel", "red")
EMAIL_UNCONFIRMED = Badge("E-mail niepotwierdzony", "email-alert-outline", "gray")
MANUAL_DECISION = Badge("Wymaga ręcznej decyzji", "hand-back-right-outline", "red")


def user_badge(state: UserState) -> Badge:
    icon, tone = {
        UserState.UNCREATED_ACCOUNT: ("no-profile", "gray"),
        UserState.UNVERIFIED: ("timer-sand", "orange"),
        UserState.VERIFIED: ("check-decagram-outline", "green"),
        UserState.ADMIN: ("shield-outline", "brand"),
    }[state]
    return Badge(state.label, icon, tone)


def listing_badge(status: ListingStatus) -> Badge:
    icon, tone = {
        ListingStatus.PENDING: ("timer-sand", "orange"),
        ListingStatus.PROCESSING: ("creation", "blue"),
        ListingStatus.ACCEPTED: ("check-circle-outline", "green"),
        ListingStatus.REJECTED: ("close-circle-outline", "red"),
    }[status]
    return Badge(status.label, icon, tone)


def report_badge(status: ReportStatus) -> Badge:
    icon, tone = {
        ReportStatus.OPEN: ("flag-outline", "orange"),
        ReportStatus.RESOLVED: ("check-circle-outline", "green"),
        ReportStatus.DISMISSED: ("close-circle-outline", "gray"),
    }[status]
    return Badge(status.label, icon, tone)


def reason_badge(reason: ReportReason) -> Badge:
    return Badge(reason.label, "flag-outline", "gray")


class Badges(QWidget):
    """Draws a few badges side by side, wrapped when needed, or in table cells one under another."""

    GAP = 4
    ICON = 15

    def __init__(self, vertical: bool = False) -> None:
        super().__init__()
        self._vertical = vertical
        self._badges: tuple[Badge, ...] = ()
        self.setFont(theme.font("medium"))
        policy = QSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if not vertical:
            policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        policy.setHeightForWidth(not vertical)
        self.setSizePolicy(policy)
        theme.theme.changed.connect(self.update)

    def badges(self) -> tuple[Badge, ...]:
        return self._badges

    def set_badges(self, *badges: Badge | None) -> None:
        present = tuple(badge for badge in badges if badge)
        if present != self._badges:
            self._badges = present
            self.setAccessibleName(", ".join(badge.text for badge in present))
            self.setVisible(bool(present))
            self.updateGeometry()
            self.update()

    def _sizes(self) -> list[QSize]:
        metrics = QFontMetrics(self.font())
        height = metrics.height() + 6
        return [QSize(self.ICON + 22 + theme.text_width(metrics, badge.text), height) for badge in self._badges]

    def sizeHint(self) -> QSize:
        sizes = self._sizes()
        if not sizes:
            return QSize(0, 0)
        gaps = self.GAP * (len(sizes) - 1)
        if self._vertical:
            return QSize(max(size.width() for size in sizes), sum(size.height() for size in sizes) + gaps)
        return QSize(sum(size.width() for size in sizes) + gaps, sizes[0].height())

    def minimumSizeHint(self) -> QSize:
        return QSize(max((size.width() for size in self._sizes()), default=0), self.sizeHint().height())

    def hasHeightForWidth(self) -> bool:
        return not self._vertical

    def heightForWidth(self, width: int) -> int:
        sizes = self._sizes()
        return self._positions(width)[-1].y() + sizes[-1].height() if sizes else 0

    def _positions(self, width: int) -> list[QPoint]:
        positions: list[QPoint] = []
        x = y = 0
        for size in self._sizes():
            if x and (self._vertical or x + size.width() > width):
                x, y = 0, y + size.height() + self.GAP
            positions.append(QPoint(x, y))
            x += size.width() + self.GAP
        return positions

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        for badge, size, position in zip(self._badges, self._sizes(), self._positions(self.width())):
            area = QRectF(position.x(), position.y(), size.width(), size.height())
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.tint(badge.tone, 0.16))
            painter.drawRoundedRect(area, size.height() / 2, size.height() / 2)
            icon = QRectF(area.x() + 7, area.y() + (size.height() - self.ICON) / 2, self.ICON, self.ICON)
            theme.paint_icon(painter, icon, badge.icon, badge.tone)
            painter.setPen(theme.opaque_text())
            painter.drawText(area.adjusted(self.ICON + 12, 0, 0, 0), int(Qt.AlignVCenter | Qt.AlignLeft), badge.text)


# Messages

class Banner(Frame):
    def __init__(self, icon: str, tone: Tone = "orange", button: str | None = None) -> None:
        super().__init__(lambda: theme.tint(tone, 0.14), lambda: theme.tint(tone, 0.5))
        layout = row(self, 8, (10, 10, 10, 10))
        layout.addWidget(IconLabel(icon, tone), 0, Qt.AlignTop)
        self._label = Label(wrap=True)
        self._label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self._label, 1)
        self.button = Button(button) if button else None
        if self.button:
            layout.addWidget(self.button, 0, Qt.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.hide()

    def text(self) -> str:
        return self._label.text()

    def set_text(self, text: str | None) -> None:
        self._label.setText(text or "")
        self.setAccessibleName(text or "")
        self.setVisible(text is not None)


class FieldError(QWidget):
    """An error under a field; takes no space when there is none."""

    def __init__(self) -> None:
        super().__init__()
        layout = row(self, 5)
        layout.addWidget(IconLabel("alert-circle-outline", "red", 16), 0, Qt.AlignTop)
        self._label = Label(tone="red", wrap=True)
        layout.addWidget(self._label, 1)
        self.hide()

    def text(self) -> str:
        return self._label.text()

    def set_text(self, text: str | None) -> None:
        self._label.setText(text or "")
        self.setAccessibleName(text or "")
        self.setVisible(bool(text))


class Hint(QWidget):
    """An explanation. Hidden while it has no text."""

    def __init__(self, text: str = "", icon: str | None = None) -> None:
        super().__init__()
        layout = row(self, 6)
        if icon:
            layout.addWidget(IconLabel(icon, "muted", 16), 0, Qt.AlignTop)
        self._label = Label(tone="muted", wrap=True)
        layout.addWidget(self._label, 1)
        self.set_text(text)

    def text(self) -> str:
        return self._label.text()

    def set_text(self, text: str | None) -> None:
        self._label.setText(text or "")
        self.setVisible(bool(text))


class EmptyState(QWidget):
    """A centred message with an optional button."""

    def __init__(self, icon: str, title: str, text: str = "", button: str | None = None) -> None:
        super().__init__()
        layout = column(self, 8, (24, 24, 24, 24))
        layout.addStretch(1)
        self._icon = IconLabel(icon, "muted", 44)
        layout.addWidget(self._icon, 0, Qt.AlignHCenter)
        self._title = Label(title, role="subtitle", wrap=True)
        self._text = Label(text, tone="muted", wrap=True)
        for label in (self._title, self._text):
            label.setAlignment(Qt.AlignCenter)
            layout.addWidget(label)
        self._text.setVisible(bool(text))
        self.button = Button(button or "", "primary")
        self.button.setVisible(button is not None)
        layout.addSpacing(4)
        layout.addWidget(self.button, 0, Qt.AlignHCenter)
        self.extra: QVBoxLayout = column()
        layout.addLayout(self.extra)
        layout.addStretch(1)

    def texts(self) -> tuple[str, str]:
        return self._title.text(), self._text.text()

    def show_message(self, icon: str, title: str, text: str, button: str | None) -> None:
        self._icon.set_icon(icon, "muted")
        self._title.setText(title)
        self._text.setText(text)
        self._text.setVisible(bool(text))
        self.button.set_text(button or "")
        self.button.setVisible(button is not None)


class LoadingState(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = column(self, 10)
        layout.addStretch(1)
        layout.addWidget(Spinner(28), 0, Qt.AlignHCenter)
        layout.addWidget(Label("Ładowanie…", tone="muted"), 0, Qt.AlignHCenter)
        layout.addStretch(1)


class ResourceView(QWidget):
    """Shows loading, an error or the content. With data on screen, a failed refresh is only a banner."""

    def __init__(
        self, resource: Resource, content: QWidget, retry: Callable[[], None], life: Lifetime,
        not_found: str = "", back: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._resource, self._retry, self._not_found, self._back = resource, retry, not_found, back
        self._stack = QStackedLayout(self)
        self._loading = LoadingState()
        self._message = EmptyState("alert-outline", "", "", "")
        self._message.button.clicked.connect(self._message_clicked)
        page = QWidget()
        layout = column(page, 0)
        holder = QWidget()
        self._banner = Banner("alert-outline", "orange", "Spróbuj ponownie")
        self._banner.button.clicked.connect(lambda: retry())
        column(holder, 0, (16, 12, 16, 12)).addWidget(self._banner)
        self._banner_holder = holder
        layout.addWidget(holder)
        layout.addWidget(content, 1)
        self._page = page
        for widget in (self._loading, self._message, page):
            self._stack.addWidget(widget)
        life.watch(resource, self.refresh)
        self.refresh()

    @property
    def state(self) -> str:
        """"loading", "message" or "content"."""
        return {self._loading: "loading", self._message: "message", self._page: "content"}[self._stack.currentWidget()]

    @property
    def message(self) -> tuple[str, str]:
        return self._message.texts()

    @property
    def banner(self) -> Banner:
        return self._banner

    def refresh(self) -> None:
        error = self._resource.error
        if self._resource.value is not None:
            self._banner_holder.setVisible(error is not None)
            self._banner.set_text(f"Nie udało się odświeżyć danych. {error.message}" if error else None)
            self._show(self._page)
        elif error is not None and not self._resource.is_loading:
            if self._is_not_found(error):
                self._message.show_message("folder-question-outline", "Nie znaleziono", self._not_found, "Wróć do listy")
            else:
                self._message.show_message(
                    "alert-outline", "Nie udało się wczytać danych", error.message, "Spróbuj ponownie"
                )
            self._show(self._message)
        else:
            self._show(self._loading)

    def _show(self, widget: QWidget) -> None:
        if self._stack.currentWidget() is not widget:
            self._stack.setCurrentWidget(widget)

    def _is_not_found(self, error: APIError) -> bool:
        return error.is_not_found and self._back is not None

    def _message_clicked(self) -> None:
        error = self._resource.error
        if error is not None and self._back is not None and self._is_not_found(error):
            self._back()
        else:
            self._retry()


# Toasts

class _ToastView(Frame):
    def __init__(self, toast: Toast, close: Callable[[Toast], None]) -> None:
        super().__init__(theme.panel_background, theme.border, theme.RADIUS)
        self.toast = toast
        layout = row(self, 8, (14, 10, 10, 10))
        icon = IconLabel("alert", "red", 20) if toast.is_error else IconLabel("check-circle", "green", 20)
        icon.setAccessibleName("Błąd" if toast.is_error else "Gotowe")
        layout.addWidget(icon, 0, Qt.AlignVCenter)
        self._label = Label(toast.text, wrap=True)
        layout.addWidget(self._label, 1)
        button = Button("Zamknij", "icon", "close")
        button.clicked.connect(lambda: close(toast))
        layout.addWidget(button, 0, Qt.AlignVCenter)
        self.setAccessibleName(toast.text)

    def fit(self, max_width: int) -> None:
        text = theme.text_width(QFontMetrics(self._label.font()), self.toast.text)
        width = min(max_width, text + 104)
        self.setFixedSize(width, max(46, self.layout().heightForWidth(width)))


class ToastStack(QWidget):
    """Notifications above the bottom edge of the window. Clicks beside them reach the content."""

    MARGIN = 20

    def __init__(self, app: AppModel, parent: QWidget) -> None:
        super().__init__(parent)
        self._app = app
        self._views: list[_ToastView] = []
        self._layout = column(self, 8)
        parent.installEventFilter(self)
        self.hide()

    def texts(self) -> list[str]:
        return [view.toast.text for view in self._views]

    def refresh(self) -> None:
        wanted = list(self._app.toasts)
        if [view.toast for view in self._views] == wanted:
            return
        for view in [view for view in self._views if view.toast not in wanted]:
            self._views.remove(view)
            self._layout.removeWidget(view)
            view.hide()
            view.deleteLater()
        shown = [view.toast for view in self._views]
        for toast in wanted:
            if toast not in shown:
                view = _ToastView(toast, self._app.dismiss)
                self._views.append(view)
                self._layout.addWidget(view, 0, Qt.AlignHCenter)
        self._place()

    def eventFilter(self, watched: QWidget, event: QEvent) -> bool:
        if event.type() == QEvent.Resize:
            self._place()
        return False

    def _place(self) -> None:
        self.setVisible(bool(self._views))
        if not self._views:
            return
        area = self.parentWidget().rect()
        for view in self._views:
            view.fit(min(560, area.width() - 2 * self.MARGIN))
        width = max(view.width() for view in self._views)
        height = sum(view.height() for view in self._views) + 8 * (len(self._views) - 1)
        self.setGeometry((area.width() - width) // 2, area.height() - height - self.MARGIN, width, height)
        self.raise_()
