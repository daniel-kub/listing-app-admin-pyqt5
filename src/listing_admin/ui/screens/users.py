"""The list of accounts."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget

from ...core.app_model import AppModel
from ...core.filters import UserFilter
from ...core.formatting import MISSING, format_date
from ...core.models import User, UserState
from ...core.router import Router, UserRoute, UsersRoute
from ...core.user_actions import UserAction, UserActionRunner
from ..components.basic import Button, ComboBox, tooltip
from ..components.feedback import BANNED, EMAIL_UNCONFIRMED, user_badge
from ..components.layout import flow, labeled, row
from ..components.lists import BadgesCell, Cell, Column, LinkCell, SearchField, TextCell
from ..components.remote_image import Avatar
from .base import ListScreen


class UsersScreen(ListScreen[UserFilter]):
    def __init__(self, app: AppModel, router: Router, route: UsersRoute, create_user: Callable[[], None]) -> None:
        self.actions = UserActionRunner(app)
        self._create_user = create_user
        super().__init__(app, router, route)
        self.life.watch(self.actions, self.table.refresh_cells)

    def make_filters(self) -> QWidget:
        bar = QWidget()
        layout = row(bar, 10, (16, 12, 16, 12))
        filters, filters_layout = flow()
        self.search = SearchField("E-mail, nick, imię, nazwisko", self.filter.query)
        self.search.searched.connect(self.search_for)
        self.state = ComboBox("Stan", [(None, "Wszystkie stany"), *((state, state.label) for state in UserState)])
        self.state.chosen.connect(lambda state: self.change(state=state))
        self.banned = ComboBox("Ban", [(None, "Wszyscy"), (True, "Zbanowani"), (False, "Bez bana")])
        self.banned.chosen.connect(lambda banned: self.change(banned=banned))
        for widget in (self.search, labeled("Stan", self.state), labeled("Ban", self.banned)):
            filters_layout.addWidget(widget)
        layout.addWidget(filters, 1)
        self.add_button = Button("Dodaj użytkownika", "primary", "account-plus-outline")
        self.add_button.clicked.connect(lambda: self._create_user())
        layout.addWidget(self.add_button, 0, Qt.AlignTop)
        return bar

    def make_columns(self) -> Sequence[Column]:
        return (
            Column("Użytkownik", 180, 280, lambda: LinkCell(
                lambda user: user.display_name, self.open_item,
                detail=lambda user: user.email if user.display_name != user.email else None,
                image=(Avatar(30), lambda user: self.app.media_url(user.avatar_url)),
            )),
            Column("Nick", 80, 120, lambda: TextCell(lambda user: user.username or MISSING)),
            Column("Klasa", 60, 70, lambda: TextCell(lambda user: user.class_name or MISSING)),
            Column("Stan", 200, 210, lambda: BadgesCell(lambda user: (
                user_badge(user.state), BANNED if user.is_banned else None,
                None if user.is_active else EMAIL_UNCONFIRMED,
            ))),
            Column("Utworzono", 145, 155, lambda: TextCell(lambda user: format_date(user.created_at))),
            Column("Akcje", 110, 115, lambda: _VerifyCell(self)),
        )

    def show_filter(self, filter: UserFilter) -> None:
        self.state.select(filter.state)
        self.banned.select(filter.banned)

    def fetch(self, filter: UserFilter) -> Any:
        return self.app.api.users(filter)

    def open_item(self, item: User) -> None:
        self.router.open(UserRoute(item.id))

    def empty_message(self, filter: UserFilter) -> tuple[str, str, str, str | None]:
        if filter.is_filtering:
            return "account-off-outline", "Brak użytkowników", "Nikt nie pasuje do wybranych filtrów.", "Wyczyść filtry"
        return "account-off-outline", "Brak użytkowników", "Nie ma tu jeszcze żadnych kont.", None

    def clear_filters(self) -> None:
        self.router.open(UsersRoute())


class _VerifyCell(Cell):
    def __init__(self, screen: UsersScreen) -> None:
        super().__init__()
        self._screen = screen
        self._user: User | None = None
        self.button = Button("Zweryfikuj")
        self.button.clicked.connect(self._verify)
        layout = row(self, 0, (6, 4, 6, 4))
        layout.addWidget(self.button)
        layout.addStretch(1)

    def show_item(self, item: User) -> None:
        self._user = item
        reason = UserAction.VERIFY.disabled_reason(item, self._screen.app.my_id)
        self.button.setVisible(item.state is UserState.UNVERIFIED)
        self.button.setEnabled(reason is None and item.id not in self._screen.actions.busy_user_ids)
        self.button.setAccessibleName(f"Zweryfikuj: {item.display_name}")
        self.button.setToolTip(tooltip(reason or f"Zweryfikuj konto: {item.display_name}"))

    def _verify(self) -> None:
        if self._user is not None:
            self._screen.life.change(self._screen.actions.run(UserAction.VERIFY, self._user))
