"""What all screens of the panel share."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Generic, TypeVar

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QStackedLayout, QWidget

from ...core.app_model import AppModel
from ...core.filters import ListingFilter, ReportFilter, UserFilter
from ...core.models import Page
from ...core.resource import Resource
from ...core.router import ListRoute, Route, Router
from ..components.feedback import EmptyState, ResourceView
from ..components.layout import Divider, column
from ..components.lists import Column, DataTable, PaginationBar, SearchField
from ..tasks import Lifetime

F = TypeVar("F", UserFilter, ListingFilter, ReportFilter)


class Screen(QWidget):
    """Loads its data when created, after every change of data and after an explicit refresh.

    `dispose` must be called before the widget is deleted.
    """

    title_changed = pyqtSignal()
    # Content that decisions are based on must never change unnoticed.
    follows_revision = True

    def __init__(self, app: AppModel, router: Router) -> None:
        super().__init__()
        self.app, self.router = app, router
        self.life = Lifetime()
        self._title = ""
        self._seen = self._version()
        self.life.watch(app, self._check_version)
        self.life.watch(router, self._check_version)

    @property
    def title(self) -> str:
        return self._title

    def set_title(self, title: str) -> None:
        if title != self._title:
            self._title = title
            self.title_changed.emit()

    @abstractmethod
    def reload(self) -> None:
        """Starts loading the data."""

    def accept_route(self, route: Route) -> bool:
        """Shows another route in the same screen, or returns False when a new screen is needed."""
        return False

    def focus_search(self) -> None:
        """Only lists with a search field do anything."""

    def dispose(self) -> None:
        self.life.close()

    def _version(self) -> tuple[int, int]:
        return self.app.revision if self.follows_revision else 0, self.router.refresh_count

    def _check_version(self) -> None:
        version = self._version()
        if version != self._seen:
            self._seen = version
            self.reload()


class ListScreen(Screen, Generic[F]):
    """A filtered, paginated table. The filter is a part of the route."""

    def __init__(self, app: AppModel, router: Router, route: ListRoute) -> None:
        super().__init__(app, router)
        self._route = route
        self.page: Resource[Page[Any]] = Resource()
        self.search: SearchField | None = None
        self.set_title(route.section.title)

        layout = column(self, 0)
        layout.addWidget(self.make_filters())
        layout.addWidget(Divider())
        content = QWidget()
        content_layout = column(content, 0)
        self._stack = QStackedLayout()
        self.table = DataTable(route.section.title, self.make_columns(), key=lambda item: item.id)
        self.table.opened.connect(self.open_item)
        self.empty = EmptyState("", "", "", "")
        self.empty.button.clicked.connect(self.clear_filters)
        self._stack.addWidget(self.table)
        self._stack.addWidget(self.empty)
        content_layout.addLayout(self._stack, 1)
        content_layout.addWidget(Divider())
        self.pagination = PaginationBar()
        self.pagination.went.connect(lambda offset: self.change(offset=offset))
        content_layout.addWidget(self.pagination)
        self.view = ResourceView(self.page, content, self.reload, self.life)
        layout.addWidget(self.view, 1)
        self.life.watch(self.page, self._show_page)
        self.show_filter(self.filter)
        self.reload()

    # Parts that differ between lists.

    @abstractmethod
    def make_filters(self) -> QWidget: ...

    @abstractmethod
    def make_columns(self) -> Sequence[Column]: ...

    @abstractmethod
    def show_filter(self, filter: F) -> None:
        """Updates the controls after a change of the route."""

    @abstractmethod
    def fetch(self, filter: F) -> Any:
        """Returns a coroutine loading one page."""

    @abstractmethod
    def open_item(self, item: Any) -> None: ...

    @abstractmethod
    def empty_message(self, filter: F) -> tuple[str, str, str, str | None]:
        """Icon, title, text and a button."""

    @abstractmethod
    def clear_filters(self) -> None: ...

    # Shared behaviour.

    @property
    def filter(self) -> F:
        return self._route.filter

    def accept_route(self, route: Route) -> bool:
        if type(route) is not type(self._route):
            return False
        if route != self._route:
            self._route = route
            if self.search:
                self.search.set_query(self.filter.query)
            self.show_filter(self.filter)
            self.table.verticalScrollBar().setValue(0)
            self.reload()
        return True

    def reload(self) -> None:
        current = self.filter
        self.life.load(self.page.load(lambda: self.fetch(current), key=current))

    def change(self, **changes: Any) -> None:
        """Every change of a filter starts from the first page and can be undone with "back"."""
        self.router.open(self._changed_route(**changes))

    def search_for(self, query: str) -> None:
        self.router.replace(self._changed_route(query=query))

    def _changed_route(self, **changes: Any) -> Route:
        return type(self._route)(replace(self.filter, **{"offset": 0, **changes}))

    def focus_search(self) -> None:
        if self.search:
            self.search.setFocus()
            self.search.selectAll()

    def _show_page(self) -> None:
        page = self.page.value
        if page is None:
            return
        self.table.set_items(page.items)
        if not page.items:
            self.empty.show_message(*self.empty_message(self.filter))
        self._stack.setCurrentWidget(self.table if page.items else self.empty)
        # While a new filter is loading, the previous page is still on screen, and paging is disabled.
        self.pagination.show_page(self.filter.offset, len(page.items), page.next_offset, self.page.is_loading)

