"""Details of one account."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget

from ...core.app_model import AppModel
from ...core.filters import ListingFilter, ReportFilter
from ...core.formatting import format_date, plural_listings
from ...core.models import Account, User, UserDetails
from ...core.resource import Resource
from ...core.router import ListingsRoute, ReportsRoute, Router
from ...core.user_actions import UserAction, UserActionRunner, available_actions
from ..components.basic import Button, Label, LinkButton, Spinner, TextBlock, clear_layout
from ..components.feedback import BANNED, EMAIL_UNCONFIRMED, Badges, Hint, ResourceView, user_badge
from ..components.forms import confirm
from ..components.layout import Columns, InfoLine, InfoRow, Panel, ScrollPage, column, row
from ..components.remote_image import Avatar
from .base import Screen


def start_action(screen: Screen, runner: UserActionRunner, action: UserAction, user: Account) -> None:
    """Runs the action, after a question when it has consequences worth confirming."""
    def run() -> None:
        screen.life.change(runner.run(action, user))

    question = action.question(user, screen.app.my_id)
    if question is None:
        run()
    else:
        confirm(screen, screen.life, question, action.title, action.is_destructive, run)


class UserDetailScreen(Screen):
    def __init__(self, app: AppModel, router: Router, user_id: str) -> None:
        super().__init__(app, router)
        self._id = user_id
        self.details: Resource[UserDetails] = Resource()
        self.actions = UserActionRunner(app)
        self._shown: UserDetails | None = None
        self.set_title("Użytkownik")

        page = ScrollPage(1100)
        self._avatar = Avatar(64)
        self._name = TextBlock(role="title")
        self._badges = Badges()
        header = QWidget()
        header_layout = row(header, 16)
        header_layout.addWidget(self._avatar, 0, Qt.AlignTop)
        texts = column(spacing=6)
        texts.addWidget(self._name)
        texts.addWidget(self._badges)
        header_layout.addLayout(texts, 1)
        page.body.addWidget(header)
        self._columns = Columns()
        page.body.addWidget(self._columns)
        self._columns.main.addWidget(self._make_account_panel())
        self._linked = Panel("Powiązane konta")
        self._linked_rows = column()
        self._linked.body.addLayout(self._linked_rows)
        self._columns.main.addWidget(self._linked)
        self._columns.side.addWidget(self._make_action_panel())

        self.view = ResourceView(
            self.details, page, self.reload, self.life, "To konto nie istnieje albo zostało usunięte.",
            router.return_to_list,
        )
        column(self, 0).addWidget(self.view)
        self.life.watch(self.details, self._show)
        self.life.watch(self.actions, self._show_actions)
        self.reload()

    def _make_account_panel(self) -> Panel:
        panel = Panel("Dane konta")
        self._rows = {
            name: InfoRow(name)
            for name in ("E-mail", "Nick", "Imię", "Nazwisko", "Klasa", "Utworzono", "Aktywne sesje")
        }
        for info in self._rows.values():
            panel.body.addWidget(info)
        self.listings_link = LinkButton()
        self.listings_link.clicked.connect(self._open_listings)
        panel.body.addWidget(InfoLine("Ogłoszenia", self.listings_link))
        self.reports_link = LinkButton("Zgłoszenia na tę osobę")
        self.reports_link.clicked.connect(self._open_reports)
        panel.body.addWidget(InfoLine("Zgłoszenia", self.reports_link))
        self._inactive = Hint("Adres e-mail nie jest potwierdzony, więc na to konto nie można się zalogować.")
        panel.body.addWidget(self._inactive)
        return panel

    def _make_action_panel(self) -> Panel:
        panel = Panel("Akcje")
        self.buttons: dict[UserAction, Button] = {}
        for action in UserAction:
            button = Button(action.title, "danger" if action.is_destructive else "plain", large=True)
            button.clicked.connect(lambda _, action=action: self._start(action))
            self.buttons[action] = button
            panel.body.addWidget(button)
        # Visible text, because a tooltip on a disabled button is easy to miss.
        self._reasons = [Hint(icon="information-outline") for _ in range(2)]
        for hint in self._reasons:
            panel.body.addWidget(hint)
        self._spinner = Spinner()
        self._spinner.hide()
        panel.body.addWidget(self._spinner)
        return panel

    def reload(self) -> None:
        self.life.load(self.details.load(lambda: self.app.api.user(self._id)))

    def _user(self) -> User | None:
        return self.details.value.user if self.details.value else None

    def _start(self, action: UserAction) -> None:
        if user := self._user():
            start_action(self, self.actions, action, user)

    def _open_listings(self) -> None:
        if user := self._user():
            self.router.open(ListingsRoute(ListingFilter(user_id=user.id, user_label=user.display_name)))

    def _open_reports(self) -> None:
        if user := self._user():
            self.router.open(ReportsRoute(ReportFilter(status=None, user_id=user.id, user_label=user.display_name)))

    def _show(self) -> None:
        self._show_actions()
        details = self.details.value
        if details is None or details == self._shown:
            return
        self._shown = details
        user = details.user
        self.set_title(user.display_name)
        self._avatar.set_url(self.app.media_url(user.avatar_url))
        self._name.set_text(user.display_name)
        self._badges.set_badges(
            user_badge(user.state), BANNED if user.is_banned else None, None if user.is_active else EMAIL_UNCONFIRMED
        )
        for name, value in {
            "E-mail": user.email, "Nick": user.username, "Imię": user.first_name, "Nazwisko": user.last_name,
            "Klasa": user.class_name, "Utworzono": format_date(user.created_at),
            "Aktywne sesje": str(details.active_sessions),
        }.items():
            self._rows[name].set_value(value)
        self.listings_link.set_text(plural_listings(details.listing_count))
        self._inactive.setVisible(not user.is_active)
        clear_layout(self._linked_rows)
        if not details.oauth_accounts:
            self._linked_rows.addWidget(Label("Brak powiązanych kont.", tone="muted"))
        for account in details.oauth_accounts:
            value = account.provider_email or "Połączone"
            self._linked_rows.addWidget(InfoRow(account.provider_label, value, long_label=True))

    def _show_actions(self) -> None:
        user = self._user()
        if user is None:
            return
        available = available_actions(user)
        is_busy = user.id in self.actions.busy_user_ids
        reasons: list[str] = []
        for action, button in self.buttons.items():
            reason = action.disabled_reason(user, self.app.my_id) if action in available else None
            if reason and reason not in reasons:
                reasons.append(reason)
            button.setVisible(action in available)
            button.setEnabled(reason is None and not is_busy and not self.details.is_loading)
            button.setAccessibleDescription(reason or "")
        for index, hint in enumerate(self._reasons):
            hint.set_text(reasons[index] if index < len(reasons) else None)
        self._spinner.setVisible(is_busy)
