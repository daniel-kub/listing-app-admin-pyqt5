"""Counters leading to filtered lists."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt
from PyQt5.QtGui import QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QAbstractButton, QGridLayout, QSizePolicy, QWidget

from ...core.app_model import AppModel
from ...core.filters import ListingFilter, ReportFilter, UserFilter
from ...core.models import ListingStatus, Stats, UserState
from ...core.reports import ReportStatus
from ...core.resource import Resource
from ...core.router import ListingsRoute, ReportsRoute, Route, Router, UsersRoute
from .. import theme
from ..components.basic import Label
from ..components.feedback import ResourceView
from ..components.layout import ScrollPage, column
from .base import Screen


@dataclass(frozen=True)
class _Counter:
    title: str
    icon: str
    count: Callable[[Stats], int]
    route: Route


def _listings(title: str, icon: str, status: ListingStatus, count: Callable[[Stats], int]) -> _Counter:
    return _Counter(title, icon, count, ListingsRoute(ListingFilter(status=status)))


def _users(title: str, icon: str, filter: UserFilter, count: Callable[[Stats], int]) -> _Counter:
    return _Counter(title, icon, count, UsersRoute(filter))


URGENT = (
    _users(
        "Konta czekające na weryfikację", "account-clock-outline", UserFilter(state=UserState.UNVERIFIED),
        lambda stats: stats.users.unverified,
    ),
    _listings("Oczekujące ogłoszenia", "timer-sand", ListingStatus.PENDING, lambda stats: stats.listings.pending),
    _Counter(
        "Otwarte zgłoszenia", "flag-outline", lambda stats: stats.open_reports,
        ReportsRoute(ReportFilter(status=ReportStatus.OPEN)),
    ),
)
LISTINGS = (
    _listings("Sprawdza AI", "creation", ListingStatus.PROCESSING, lambda stats: stats.listings.processing),
    _listings("Aktywne", "check-circle-outline", ListingStatus.ACCEPTED, lambda stats: stats.listings.accepted),
    _listings("Odrzucone", "close-circle-outline", ListingStatus.REJECTED, lambda stats: stats.listings.rejected),
)
USERS = (
    _users(
        "Zweryfikowani", "check-decagram-outline", UserFilter(state=UserState.VERIFIED),
        lambda stats: stats.users.verified,
    ),
    _users("Administratorzy", "shield-outline", UserFilter(state=UserState.ADMIN), lambda stats: stats.users.admin),
    _users(
        "Bez profilu", "no-profile", UserFilter(state=UserState.UNCREATED_ACCOUNT),
        lambda stats: stats.users.uncreated_account,
    ),
    _users("Zbanowani", "cancel", UserFilter(banned=True), lambda stats: stats.banned_users),
)


class CounterTile(QAbstractButton):
    def __init__(self, counter: _Counter, is_urgent: bool) -> None:
        super().__init__()
        self.counter = counter
        self.count = 0
        self._is_urgent = is_urgent
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setAccessibleDescription("Otwiera listę")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        theme.theme.changed.connect(self.update)
        self.set_count(0)

    def set_count(self, count: int) -> None:
        self.count = count
        self.setAccessibleName(f"{self.counter.title}: {count}")
        self.update()

    def sizeHint(self) -> QSize:
        number = QFontMetrics(theme.font("big_number" if self._is_urgent else "number")).height()
        return QSize(170, number + QFontMetrics(theme.font("body")).height() + 38)

    def keyPressEvent(self, event: QEvent) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        is_highlighted = self._is_urgent and self.count > 0
        is_active = is_highlighted or self.underMouse() or self.hasFocus()
        painter.setPen(QPen(theme.color("brand") if is_active else theme.border(), 2 if self.hasFocus() else 1))
        painter.setBrush(theme.tint("brand", 0.1) if is_highlighted else theme.panel_background())
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), theme.RADIUS, theme.RADIUS)

        content = QRectF(self.rect()).adjusted(16, 14, -12, -14)
        tone = "text" if is_highlighted else "muted"
        painter.setFont(theme.font("body"))
        metrics = QFontMetrics(painter.font())
        theme.paint_icon(painter, QRectF(content.x(), content.y() + (metrics.height() - 18) / 2, 18, 18), self.counter.icon, tone)
        painter.setPen(theme.color(tone))
        title = metrics.elidedText(self.counter.title, Qt.ElideRight, int(content.width()) - 26)
        painter.drawText(content.adjusted(26, 0, 0, 0), int(Qt.AlignLeft | Qt.AlignTop), title)
        painter.setFont(theme.font("big_number" if self._is_urgent else "number"))
        painter.setPen(theme.color("brand" if is_highlighted else "text"))
        painter.drawText(content, int(Qt.AlignLeft | Qt.AlignBottom), str(self.count))


class _TileGrid(QWidget):
    """As many equal columns as fit."""

    GAP = 12

    def __init__(self, tiles: list[CounterTile], min_width: int) -> None:
        super().__init__()
        self._tiles, self._min_width = tiles, min_width
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(self.GAP)
        self._columns = 0
        self._arrange(1)

    def minimumSizeHint(self) -> QSize:
        return QSize(self._min_width, super().minimumSizeHint().height())

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        fitting = (self.width() + self.GAP) // (self._min_width + self.GAP)
        self._arrange(max(1, min(len(self._tiles), fitting)))

    def _arrange(self, columns: int) -> None:
        if columns == self._columns:
            return
        for index in range(self._columns):
            self._layout.setColumnStretch(index, 0)
        self._columns = columns
        for index, tile in enumerate(self._tiles):
            self._layout.addWidget(tile, index // columns, index % columns)
        for index in range(columns):
            self._layout.setColumnStretch(index, 1)


class DashboardScreen(Screen):
    """Uses the statistics loaded by the window for its sidebar."""

    follows_revision = False

    def __init__(self, app: AppModel, router: Router, stats: Resource[Stats], load_stats: Callable[[], None]) -> None:
        super().__init__(app, router)
        self._stats = stats
        self.set_title("Pulpit")
        self.tiles: list[CounterTile] = []
        page = ScrollPage(1100, spacing=28)
        for title, counters, min_width in (
            ("Wymaga reakcji", URGENT, 260), ("Ogłoszenia", LISTINGS, 170), ("Użytkownicy", USERS, 170),
        ):
            section = QWidget()
            layout = column(section, 10)
            layout.addWidget(Label(title, role="heading"))
            tiles = [self._make_tile(counter, counters is URGENT) for counter in counters]
            layout.addWidget(_TileGrid(tiles, min_width))
            page.body.addWidget(section)
            self.tiles += tiles
        self.view = ResourceView(stats, page, load_stats, self.life)
        column(self, 0).addWidget(self.view)
        self.life.watch(stats, self._show)
        self._show()

    def _make_tile(self, counter: _Counter, is_urgent: bool) -> CounterTile:
        tile = CounterTile(counter, is_urgent)
        tile.clicked.connect(lambda: self.router.open(counter.route))
        return tile

    def reload(self) -> None:
        """The window reloads the statistics itself."""

    def _show(self) -> None:
        if self._stats.value is not None:
            for tile in self.tiles:
                tile.set_count(tile.counter.count(self._stats.value))
