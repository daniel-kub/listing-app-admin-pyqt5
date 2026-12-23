"""The signed-in part of a window: sidebar, toolbar and the current screen."""

from __future__ import annotations

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt
from PyQt5.QtGui import QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QAbstractButton, QSizePolicy, QSplitter, QWidget

from ..core.app_model import AppModel
from ..core.models import Me, Stats, UserDetails
from ..core.resource import Resource
from ..core.router import (
    CategoriesRoute, DashboardRoute, FiltersRoute, ListingRoute, ListingsRoute, ReportRoute, ReportsRoute, Route,
    Router, Section, UserRoute, UsersRoute,
)
from . import theme
from .components.basic import Button, ElidedLabel
from .components.layout import Divider, column, row
from .components.remote_image import Avatar
from .screens.base import Screen
from .screens.categories import CategoriesScreen
from .screens.create_user import CreateUserDialog
from .screens.dashboard import DashboardScreen
from .screens.filters import FiltersScreen
from .screens.listing_detail import ListingDetailScreen
from .screens.listings import ListingsScreen
from .screens.report_detail import ReportDetailScreen
from .screens.reports import ReportsScreen
from .screens.user_detail import UserDetailScreen
from .screens.users import UsersScreen
from .tasks import Lifetime

_ICONS = {
    Section.DASHBOARD: "gauge", Section.REPORTS: "flag-outline", Section.LISTINGS: "tag-outline",
    Section.USERS: "account-multiple-outline", Section.CATEGORIES: "folder-outline",
    Section.FILTERS: "filter-outline",
}


class SidebarItem(QAbstractButton):
    def __init__(self, section: Section) -> None:
        super().__init__()
        self._section = section
        self.count = 0
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        theme.theme.changed.connect(self.update)
        self.set_count(0)

    def set_count(self, count: int) -> None:
        self.count = count
        title = self._section.title
        self.setAccessibleName(f"{title}, do obsłużenia: {count}" if count else title)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(170, QFontMetrics(self.font()).height() + 16)

    def keyPressEvent(self, event: QEvent) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def nextCheckState(self) -> None:
        """The selection follows the route, not clicks."""

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.isChecked() or self.underMouse():
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.tint("brand", 0.2) if self.isChecked() else theme.soft_background())
            painter.drawRoundedRect(area, 7, 7)
        if self.hasFocus():
            painter.setPen(QPen(theme.color("brand"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(area, 7, 7)
        icon = QRectF(10, (self.height() - 18) / 2, 18, 18)
        theme.paint_icon(painter, icon, _ICONS[self._section], "brand" if self.isChecked() else "text")
        metrics = QFontMetrics(theme.font("medium"))
        count = str(self.count) if self.count else ""
        count_width = theme.text_width(metrics, count) if count else 0
        text = self.rect().adjusted(36, 0, -12, 0)
        painter.setFont(theme.font("medium"))
        painter.setPen(theme.color("muted"))
        painter.drawText(text, int(Qt.AlignRight | Qt.AlignVCenter), count)
        painter.setFont(theme.font("body"))
        painter.setPen(theme.opaque_text())
        painter.drawText(text.adjusted(0, 0, -count_width, 0), int(Qt.AlignLeft | Qt.AlignVCenter), self._section.title)


class PanelView(QWidget):
    def __init__(self, app: AppModel, router: Router, me: Me) -> None:
        super().__init__()
        self._app, self._router = app, router
        self.life = Lifetime()
        self.stats: Resource[Stats] = Resource()
        self._seen = (app.revision, router.refresh_count)
        self._route: Route | None = None
        self.screen: Screen | None = None

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        splitter.addWidget(self._make_sidebar(me))
        main = QWidget()
        self._main = column(main, 0)
        self._main.addWidget(self._make_toolbar())
        self._main.addWidget(Divider())
        splitter.addWidget(main)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([210, 1030])
        column(self, 0).addWidget(splitter)

        # Before any screen, so that a screen that is being left does not react to the new route.
        self.life.watch(router, self._router_changed)
        self.life.watch(app, self._app_changed)
        self.life.watch(self.stats, self._show_counts)
        self._load_stats()
        self._router_changed()

    def _make_sidebar(self, me: Me) -> QWidget:
        sidebar = QWidget()
        sidebar.setMinimumWidth(190)
        sidebar.setMaximumWidth(280)
        layout = column(sidebar, 2, (10, 12, 10, 10))
        self.sections: dict[Section, SidebarItem] = {}
        for section in Section:
            item = SidebarItem(section)
            item.clicked.connect(lambda _, section=section: self._router.open(section.route))
            self.sections[section] = item
            layout.addWidget(item)
        layout.addStretch(1)
        layout.addWidget(Divider())
        account = row(margins=(4, 8, 0, 0))
        avatar = Avatar(28)
        avatar.set_url(self._app.media_url(me.avatar_url))
        texts = column(spacing=0)
        texts.addWidget(ElidedLabel(me.display_name))
        texts.addWidget(ElidedLabel(me.email, tone="muted", role="small"))
        self.logout_button = Button("Wyloguj", "icon", "logout")
        # Not tied to this view, which closes as soon as the session ends.
        self.logout_button.clicked.connect(lambda: self.life.change(self._app.logout()))
        account.addWidget(avatar)
        account.addLayout(texts, 1)
        account.addWidget(self.logout_button)
        layout.addLayout(account)
        return sidebar

    def _make_toolbar(self) -> QWidget:
        toolbar = QWidget()
        layout = row(toolbar, 4, (12, 8, 12, 8))
        self.back_button = Button("Wstecz", "icon", "chevron-left")
        self.back_button.clicked.connect(self._router.go_back)
        self.forward_button = Button("Dalej", "icon", "chevron-right")
        self.forward_button.clicked.connect(self._router.go_forward)
        self.title = ElidedLabel(role="heading")
        self.refresh_button = Button("Odśwież", "icon", "refresh")
        self.refresh_button.clicked.connect(self._router.refresh)
        layout.addWidget(self.back_button)
        layout.addWidget(self.forward_button)
        layout.addSpacing(6)
        layout.addWidget(self.title, 1)
        layout.addWidget(self.refresh_button)
        return toolbar

    def dispose(self) -> None:
        self.life.close()
        if self.screen is not None:
            self.screen.dispose()

    def create_user(self) -> None:
        CreateUserDialog(self, self._app, self._open_created, self.life).open()

    def _open_created(self, user: UserDetails) -> None:
        self._router.open(UserRoute(user.user.id))

    def _load_stats(self) -> None:
        self.life.load(self.stats.load(self._app.api.stats))

    def _check_version(self) -> None:
        version = (self._app.revision, self._router.refresh_count)
        if version != self._seen:
            self._seen = version
            self._load_stats()

    def _app_changed(self) -> None:
        self.logout_button.setEnabled(not self._app.is_logging_out)
        self._check_version()

    def _show_counts(self) -> None:
        if (stats := self.stats.value) is not None:
            self.sections[Section.REPORTS].set_count(stats.open_reports)
            self.sections[Section.LISTINGS].set_count(stats.listings.pending)
            self.sections[Section.USERS].set_count(stats.users.unverified)

    def _router_changed(self) -> None:
        route = self._router.route
        self.back_button.setEnabled(self._router.can_go_back)
        self.forward_button.setEnabled(self._router.can_go_forward)
        for section, item in self.sections.items():
            item.setChecked(section is route.section)
        self._check_version()
        if route != self._route:
            self._route = route
            if self.screen is None or not self.screen.accept_route(route):
                self._replace_screen(route)

    def _replace_screen(self, route: Route) -> None:
        old = self.screen
        if old is not None:
            old.dispose()
        self.screen = self._make_screen(route)
        self.screen.title_changed.connect(self._show_title)
        self._show_title()
        self._main.addWidget(self.screen, 1)
        if old is not None:
            self._main.removeWidget(old)
            old.hide()
            old.deleteLater()

    def _show_title(self) -> None:
        if self.screen is not None:
            self.title.set_text(self.screen.title)

    def _make_screen(self, route: Route) -> Screen:
        app, router = self._app, self._router
        match route:
            case DashboardRoute():
                return DashboardScreen(app, router, self.stats, self._load_stats)
            case UsersRoute():
                return UsersScreen(app, router, route, self.create_user)
            case UserRoute(id=user_id):
                return UserDetailScreen(app, router, user_id)
            case ListingsRoute():
                return ListingsScreen(app, router, route)
            case ListingRoute(id=listing_id):
                return ListingDetailScreen(app, router, listing_id)
            case ReportsRoute():
                return ReportsScreen(app, router, route)
            case ReportRoute(id=report_id):
                return ReportDetailScreen(app, router, report_id)
            case CategoriesRoute():
                return CategoriesScreen(app, router)
            case FiltersRoute():
                return FiltersScreen(app, router)
