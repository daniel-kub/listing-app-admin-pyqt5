"""Browser-like history of one window.

Filters and the page number are part of the route, so going back or restarting the app returns to
exactly the same list.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields
from enum import Enum
from typing import Any

import simplejson

from .errors import APIError
from .filters import ListingFilter, ListSort, ReportFilter, UserFilter
from .models import ListingStatus, UserState, as_bool, as_object, opt_str, optional, req_int, req_str
from .observable import Observable
from .reports import ReportStatus, ReportTarget

MAX_HISTORY = 100


class Section(Enum):
    """In the order of the sidebar."""

    DASHBOARD = "dashboard"
    REPORTS = "reports"
    LISTINGS = "listings"
    USERS = "users"
    CATEGORIES = "categories"
    FILTERS = "filters"

    @property
    def title(self) -> str:
        return {
            Section.DASHBOARD: "Pulpit",
            Section.REPORTS: "Zgłoszenia",
            Section.LISTINGS: "Ogłoszenia",
            Section.USERS: "Użytkownicy",
            Section.CATEGORIES: "Kategorie",
            Section.FILTERS: "Filtry",
        }[self]

    @property
    def route(self) -> Route:
        return {
            Section.DASHBOARD: DashboardRoute(),
            Section.REPORTS: ReportsRoute(),
            Section.LISTINGS: ListingsRoute(),
            Section.USERS: UsersRoute(),
            Section.CATEGORIES: CategoriesRoute(),
            Section.FILTERS: FiltersRoute(),
        }[self]


@dataclass(frozen=True)
class DashboardRoute:
    section = Section.DASHBOARD


@dataclass(frozen=True)
class UsersRoute:
    filter: UserFilter = UserFilter()
    section = Section.USERS


@dataclass(frozen=True)
class UserRoute:
    id: str
    section = Section.USERS


@dataclass(frozen=True)
class ListingsRoute:
    filter: ListingFilter = ListingFilter()
    section = Section.LISTINGS


@dataclass(frozen=True)
class ListingRoute:
    id: str
    section = Section.LISTINGS


@dataclass(frozen=True)
class ReportsRoute:
    filter: ReportFilter = ReportFilter()
    section = Section.REPORTS


@dataclass(frozen=True)
class ReportRoute:
    id: str
    section = Section.REPORTS


@dataclass(frozen=True)
class CategoriesRoute:
    section = Section.CATEGORIES


@dataclass(frozen=True)
class FiltersRoute:
    section = Section.FILTERS


ListRoute = UsersRoute | ListingsRoute | ReportsRoute
DetailRoute = UserRoute | ListingRoute | ReportRoute
Route = DashboardRoute | ListRoute | DetailRoute | CategoriesRoute | FiltersRoute

_NAMES: dict[type, str] = {
    DashboardRoute: "dashboard", UsersRoute: "users", UserRoute: "user", ListingsRoute: "listings",
    ListingRoute: "listing", ReportsRoute: "reports", ReportRoute: "report", CategoriesRoute: "categories",
    FiltersRoute: "filters",
}


def encode_route(route: Route) -> str:
    data: dict[str, Any] = {"route": _NAMES[type(route)]}
    if isinstance(route, DetailRoute):
        data["id"] = route.id
    elif isinstance(route, ListRoute):
        for item in fields(route.filter):
            value = getattr(route.filter, item.name)
            data[item.name] = value.value if isinstance(value, Enum) else value
    return simplejson.dumps(data)


def decode_route(text: str) -> Route | None:
    """None for a damaged record."""
    try:
        data = as_object(simplejson.loads(text))
        name = req_str(data, "route")
        parse: dict[str, Callable[[], Route]] = {
            "dashboard": DashboardRoute,
            "categories": CategoriesRoute,
            "filters": FiltersRoute,
            "user": lambda: UserRoute(req_str(data, "id")),
            "listing": lambda: ListingRoute(req_str(data, "id")),
            "report": lambda: ReportRoute(req_str(data, "id")),
            "users": lambda: UsersRoute(UserFilter(
                query=req_str(data, "query"), state=optional(data, "state", UserState),
                banned=optional(data, "banned", as_bool), offset=req_int(data, "offset"),
            )),
            "listings": lambda: ListingsRoute(ListingFilter(
                query=req_str(data, "query"), status=optional(data, "status", ListingStatus),
                user_id=opt_str(data, "user_id"), user_label=opt_str(data, "user_label"),
                sort=optional(data, "sort", ListSort), offset=req_int(data, "offset"),
            )),
            "reports": lambda: ReportsRoute(ReportFilter(
                status=optional(data, "status", ReportStatus), target=optional(data, "target", ReportTarget),
                user_id=opt_str(data, "user_id"), user_label=opt_str(data, "user_label"),
                sort=optional(data, "sort", ListSort), offset=req_int(data, "offset"),
            )),
        }
        route = parse[name]()
    except (ValueError, KeyError, APIError, RecursionError):
        return None
    if isinstance(route, ListRoute) and route.filter.offset < 0:
        return None
    return route


class Router(Observable):
    def __init__(self, route: Route | None = None) -> None:
        super().__init__()
        self._history: list[Route] = [route or DashboardRoute()]
        self._index = 0
        # Grows on every explicit refresh.
        self.refresh_count = 0

    @property
    def route(self) -> Route:
        return self._history[self._index]

    @property
    def can_go_back(self) -> bool:
        return self._index > 0

    @property
    def can_go_forward(self) -> bool:
        return self._index < len(self._history) - 1

    def open(self, route: Route) -> None:
        if route == self.route:
            return
        self._history = [*self._history[: self._index + 1][-(MAX_HISTORY - 1):], route]
        self._index = len(self._history) - 1
        self._changed()

    def replace(self, route: Route) -> None:
        """Changes the current entry without adding a new one, e.g. for every typed search phrase."""
        if route != self.route:
            self._history[self._index] = route
            self._changed()

    def refresh(self) -> None:
        self.refresh_count += 1
        self._changed()

    def go_back(self) -> None:
        if self.can_go_back:
            self._index -= 1
            self._changed()

    def go_forward(self) -> None:
        if self.can_go_forward:
            self._index += 1
            self._changed()

    def return_to_list(self) -> None:
        """Returns to the list a detail screen was opened from, keeping its filters."""
        previous = self._history[self._index - 1] if self.can_go_back else None
        if isinstance(previous, ListRoute) and previous.section is self.route.section:
            self.go_back()
        else:
            self.replace(self.route.section.route)

    def leave_deleted(self, deleted: Route) -> None:
        """Drops every entry of a deleted listing. The list is shown only if the window still showed it."""
        if self.route == deleted:
            self.return_to_list()
        current = self.route
        kept: list[Route] = []
        for route in self._history[: self._index]:
            if route != deleted and (not kept or kept[-1] != route):
                kept.append(route)
        if kept and kept[-1] == current:
            kept.pop()
        self._history = [*kept, current]
        self._index = len(kept)
        self._changed()

    def reset(self) -> None:
        self._history = [DashboardRoute()]
        self._index = 0
        self._changed()
