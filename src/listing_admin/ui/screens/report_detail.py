"""One report with the reported conversation or listing."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget

from ...core.app_model import AppModel
from ...core.filters import ReportFilter
from ...core.formatting import format_date, format_price
from ...core.listing_detail_model import ListingDetailModel, deletion_question
from ...core.models import ListingDetails, PublicPerson
from ...core.report_detail_model import MAX_NOTE_LENGTH, ReportDetailModel, ReportMessagesModel
from ...core.reports import Report, ReportMessage, ReportStatus, ReportTarget
from ...core.router import ListingRoute, ReportsRoute, Router, UserRoute
from ...core.user_actions import UserAction, UserActionRunner, ban_action
from .. import theme
from ..components.basic import Button, Label, LinkButton, Spinner, TextBlock
from ..components.feedback import (
    BANNED, Badges, Banner, FieldError, Hint, ResourceView, listing_badge, reason_badge, report_badge,
)
from ..components.forms import NoteField, confirm
from ..components.gallery import Gallery
from ..components.layout import Columns, Divider, Frame, InfoLine, InfoRow, Panel, ScrollPage, column, row
from ..tasks import Lifetime
from .base import Screen
from .listing_detail import DecisionPanel
from .user_detail import start_action


class ReportDetailScreen(Screen):
    def __init__(self, app: AppModel, router: Router, report_id: str) -> None:
        super().__init__(app, router)
        self.model = ReportDetailModel(report_id, app)
        self.actions = UserActionRunner(app)
        self._shown: Report | None = None
        self.messages: MessagesPanel | None = None
        self.listing: ReportedListing | None = None
        self.set_title("Zgłoszenie")

        page = ScrollPage(1200)
        header = column(spacing=6)
        self._heading = TextBlock(role="title")
        self._badges = Badges()
        header.addWidget(self._heading)
        header.addWidget(self._badges)
        page.body.addLayout(header)
        self._columns = Columns()
        page.body.addWidget(self._columns)

        self._columns.main.addWidget(self._make_details_panel())
        self.status = StatusPanel(self.model, self.life)
        self._columns.side.addWidget(self.status)
        self._columns.side.addWidget(self._make_person_panel())

        self.view = ResourceView(
            self.model.report, page, self.reload, self.life, "To zgłoszenie nie istnieje.", router.return_to_list
        )
        column(self, 0).addWidget(self.view)
        self.life.watch(self.model, self._show)
        self.life.watch(self.actions, self._show_ban_button)
        self.reload()

    def _make_details_panel(self) -> Panel:
        panel = Panel("Szczegóły")
        self._reported, self._reporter = _PersonLink(self.router), _PersonLink(self.router)
        panel.body.addWidget(InfoLine("Zgłoszona osoba", self._reported))
        panel.body.addWidget(InfoLine("Kto zgłosił", self._reporter))
        self._listing_lines = {
            "Ogłoszenie": (InfoRow("Ogłoszenie"), _link_line("Ogłoszenie", self._open_listing)),
            "Rozmowa o ogłoszeniu": (
                InfoRow("Rozmowa o ogłoszeniu"), _link_line("Rozmowa o ogłoszeniu", self._open_listing),
            ),
        }
        for deleted, existing in self._listing_lines.values():
            panel.body.addWidget(deleted)
            panel.body.addWidget(existing)
        self._reason, self._created = InfoRow("Powód"), InfoRow("Zgłoszono")
        self._handled, self._handler = InfoRow("Rozpatrzono"), InfoRow("Rozpatrzył(a)")
        for info in (self._reason, self._created, self._handled, self._handler):
            panel.body.addWidget(info)
        panel.body.addWidget(Divider())
        panel.body.addWidget(Label("Opis", tone="muted"))
        self.description = TextBlock()
        panel.body.addWidget(self.description)
        return panel

    def _make_person_panel(self) -> Panel:
        panel = Panel("Zgłoszona osoba")
        self._person_link = LinkButton()
        self._person_link.clicked.connect(self._open_person)
        panel.body.addWidget(self._person_link)
        self.ban_button = Button(UserAction.BAN.title, "danger", large=True)
        self.unban_button = Button(UserAction.UNBAN.title, large=True)
        for button in (self.ban_button, self.unban_button):
            button.clicked.connect(self._ban_or_unban)
            panel.body.addWidget(button)
        self._ban_reason = Hint()
        panel.body.addWidget(self._ban_reason)
        self.person_reports = LinkButton("Wszystkie zgłoszenia na tę osobę")
        self.person_reports.clicked.connect(self._open_person_reports)
        panel.body.addWidget(self.person_reports)
        return panel

    def reload(self) -> None:
        self.life.load(self.model.load())
        # The listing is reloaded only by `ReportedListing`, after an explicit refresh.

    def _person(self) -> PublicPerson | None:
        return self.model.report.value.reported_user if self.model.report.value else None

    def _open_listing(self) -> None:
        if self._shown and self._shown.listing and self._shown.listing.id:
            self.router.open(ListingRoute(self._shown.listing.id))

    def _open_person(self) -> None:
        if person := self._person():
            self.router.open(UserRoute(person.id))

    def _open_person_reports(self) -> None:
        if person := self._person():
            self.router.open(ReportsRoute(ReportFilter(
                status=None, user_id=person.id, user_label=person.display_name
            )))

    def _ban_or_unban(self) -> None:
        if person := self._person():
            start_action(self, self.actions, ban_action(person), person)

    def _show_ban_button(self) -> None:
        person = self._person()
        if person is None:
            return
        action = ban_action(person)
        reason = action.disabled_reason(person, self.app.my_id)
        is_free = person.id not in self.actions.busy_user_ids and not self.model.report.is_loading
        for button, shown_for in ((self.ban_button, UserAction.BAN), (self.unban_button, UserAction.UNBAN)):
            button.setVisible(action is shown_for)
            button.setEnabled(reason is None and is_free)
            button.set_busy(person.id in self.actions.busy_user_ids)
        self._ban_reason.set_text(reason)

    def _show(self) -> None:
        self._show_ban_button()
        report = self.model.report.value
        if report is None or report == self._shown:
            return
        self._shown = report
        self._heading.set_text(f"{report.target_type.label}: {report.title}")
        self._badges.set_badges(report_badge(report.status), reason_badge(report.reason))
        self._reported.show_person(report.reported_user)
        self._reporter.show_person(report.reporter)
        self._show_listing_line(report)
        self._reason.set_value(report.reason.label)
        self._created.set_value(format_date(report.created_at))
        self._handled.set_value(format_date(report.handled_at) if report.handled_at else None)
        self._handler.set_value(report.handled_by.email if report.handled_by else None)
        for info in (self._handled, self._handler):
            info.setVisible(report.handled_at is not None)
        self.description.set_text(report.description or "Bez opisu.")
        self._person_link.set_text(report.reported_user.display_name)
        self._show_attachments(report)

    def _show_listing_line(self, report: Report) -> None:
        current = "Rozmowa o ogłoszeniu" if report.target_type is ReportTarget.CONVERSATION else "Ogłoszenie"
        listing = report.listing
        for label, (deleted, existing) in self._listing_lines.items():
            is_shown = listing is not None and label == current
            deleted.setVisible(is_shown and listing.id is None)
            existing.setVisible(is_shown and listing.id is not None)
            if listing is not None:
                deleted.set_value(f"{listing.name} (usunięte)")
                existing.findChild(LinkButton).set_text(listing.name)

    def _show_attachments(self, report: Report) -> None:
        if report.has_messages and self.messages is None:
            self.messages = MessagesPanel(report, self.app, self.life)
            self._columns.main.addWidget(self.messages)
        elif self.messages is not None:
            self.messages.setVisible(report.has_messages)

        listing_id = report.listing.id if report.listing and report.target_type is ReportTarget.LISTING else None
        if self.listing is not None and self.listing.model.id != listing_id:
            self.listing.dispose()
            self.listing.hide()
            self.listing.deleteLater()
            self.listing = None
        if listing_id is not None and self.listing is None:
            self.listing = ReportedListing(listing_id, self.app, self.router, self.life)
            self._columns.main.addWidget(self.listing)


def _link_line(label: str, clicked: object) -> InfoLine:
    link = LinkButton()
    link.clicked.connect(clicked)
    return InfoLine(label, link)


class _PersonLink(QWidget):
    def __init__(self, router: Router) -> None:
        super().__init__()
        self._id = ""
        layout = row(self, 8)
        self._badges = Badges()
        self._link = LinkButton()
        self._link.clicked.connect(lambda: router.open(UserRoute(self._id)))
        layout.addStretch(1)
        layout.addWidget(self._badges)
        layout.addWidget(self._link)

    def show_person(self, person: PublicPerson) -> None:
        self._id = person.id
        self._badges.set_badges(BANNED if person.is_banned else None)
        self._link.set_text(person.display_name)


class StatusPanel(Panel):
    """The admin's note and changes of the status."""

    TITLES = {
        ReportStatus.OPEN: {
            ReportStatus.RESOLVED: "Oznacz jako rozwiązane", ReportStatus.DISMISSED: "Odrzuć zgłoszenie",
        },
        ReportStatus.RESOLVED: {
            ReportStatus.OPEN: "Otwórz ponownie", ReportStatus.DISMISSED: "Zmień na odrzucone",
        },
        ReportStatus.DISMISSED: {
            ReportStatus.OPEN: "Otwórz ponownie", ReportStatus.RESOLVED: "Zmień na rozwiązane",
        },
    }

    def __init__(self, model: ReportDetailModel, life: Lifetime) -> None:
        super().__init__("Rozpatrzenie")
        self._model = model
        self.note = NoteField("Notatka (widzi ją tylko administracja)", MAX_NOTE_LENGTH)
        self.note.edited.connect(model.set_note)
        self.body.addWidget(self.note)
        self.buttons: dict[ReportStatus, Button] = {}
        for status in ReportStatus:
            button = Button(status.label, large=True)
            button.clicked.connect(lambda _, status=status: life.change(model.save(status)))
            self.buttons[status] = button
            self.body.addWidget(button)
        self.body.addWidget(Hint("Zmiana statusu nie banuje osoby ani nie zmienia ogłoszenia. Zrób to osobno."))
        life.watch(model, self._show)
        self._show()

    def _show(self) -> None:
        model = self._model
        self.note.show_note(model.note, model.note_length, model.error)
        current = model.report.value.status if model.report.value else ReportStatus.OPEN
        # The button of the current status saves only the note.
        titles = {**self.TITLES[current]}
        if model.has_unsaved_note:
            titles[current] = "Zapisz samą notatkę"
        for status, button in self.buttons.items():
            button.setVisible(status in titles)
            button.set_text(titles.get(status, ""))
            button.setEnabled(model.saving is None and not model.report.is_loading)
            button.set_busy(model.saving is status)


class MessagesPanel(Panel):
    """The reported conversation, with the reported person's messages highlighted."""

    def __init__(self, report: Report, app: AppModel, life: Lifetime) -> None:
        super().__init__("Zgłoszona rozmowa")
        self._report = report
        self._life = life
        self.model = ReportMessagesModel(report.id, app)
        self.body.addWidget(Hint(
            "Widać tylko wiadomości wysłane do chwili zgłoszenia. Wyróżnione napisała zgłoszona osoba."
        ))
        self.older_button = Button("Wczytaj starsze wiadomości")
        self._error = FieldError()
        self._retry = Button("Spróbuj ponownie")
        for button in (self.older_button, self._retry):
            button.clicked.connect(self._load)
        self._spinner = Spinner()
        self._empty = Label("Brak wiadomości.", tone="muted")
        self.body.addWidget(self.older_button, 0, Qt.AlignLeft)
        self.body.addWidget(self._error)
        self.body.addWidget(self._retry, 0, Qt.AlignLeft)
        self.body.addWidget(self._spinner)
        self.body.addWidget(self._empty)
        self._list = column(spacing=8)
        self.body.addLayout(self._list)
        self._first_id: int | None = None
        self.rows: list[TextBlock] = []
        life.watch(self.model, self._show)
        self._show()
        self._load()

    def _load(self) -> None:
        # Pages are added one by one, so a load in progress must not be replaced by another.
        if not self.model.is_loading:
            self._life.load(self.model.load_more(), "messages")

    def _show(self) -> None:
        model = self.model
        self.older_button.setVisible(model.has_more)
        self.older_button.setEnabled(not model.is_loading)
        self._error.set_text(model.error.message if model.error else None)
        self._retry.setVisible(model.error is not None)
        self._spinner.setVisible(model.is_loading)
        self._empty.setVisible(model.has_loaded and not model.messages)
        # Only older messages are ever added, always before the ones already shown.
        added = []
        for message in model.messages:
            if message.id == self._first_id:
                break
            added.append(message)
        for index, message in enumerate(added):
            self._list.insertWidget(index, self._make_row(message))
        if model.messages:
            self._first_id = model.messages[0].id

    def _make_row(self, message: ReportMessage) -> QWidget:
        report = self._report
        is_reported = message.sender_id == report.reported_user.id
        person = report.reported_user if is_reported else report.reporter
        frame = Frame((lambda: theme.tint("orange", 0.16)) if is_reported else theme.soft_background)
        layout = column(frame, 3, (10, 8, 10, 8))
        header = row()
        name = TextBlock(message.sender_username or person.display_name, role="medium")
        header.addWidget(name, 1)
        if is_reported:
            header.addWidget(Label("Zgłoszona osoba", tone="orange", role="small"), 0, Qt.AlignTop)
        header.addWidget(Label(format_date(message.created_at), tone="muted", role="small"), 0, Qt.AlignTop)
        layout.addLayout(header)
        body = TextBlock(message.body)
        self.rows.append(body)
        layout.addWidget(body)
        return frame


class ReportedListing(QWidget):
    """The reported listing with the same decision tools as on its own screen. It does not refresh itself."""

    def __init__(self, listing_id: str, app: AppModel, router: Router, screen_life: Lifetime) -> None:
        super().__init__()
        self._app, self._router = app, router
        self.life = Lifetime()
        screen_life.on_close(self.life.close)
        self.model = ListingDetailModel(listing_id, app)
        self._shown: ListingDetails | None = None
        self._seen_refresh = router.refresh_count

        layout = column(self, 20)
        panel = Panel("Zgłoszone ogłoszenie")
        layout.addWidget(panel)
        self.conflict = Banner("sync")
        self._error = FieldError()
        self._retry = Button("Spróbuj ponownie")
        self._retry.clicked.connect(self._reload)
        self._spinner = Spinner()
        panel.body.addWidget(self.conflict)
        panel.body.addWidget(self._error)
        panel.body.addWidget(self._retry, 0, Qt.AlignLeft)
        panel.body.addWidget(self._spinner)
        self._content = QWidget()
        content = column(self._content)
        self.link = LinkButton()
        self.link.clicked.connect(lambda: router.open(ListingRoute(listing_id)))
        self._price = Label(role="medium")
        self._badges = Badges()
        line = row(spacing=10)
        for widget in (self.link, self._price, self._badges):
            line.addWidget(widget)
        line.addStretch(1)
        content.addLayout(line)
        self.gallery = Gallery(self.life)
        self.description = TextBlock()
        self.delete_button = Button("Usuń ogłoszenie…", "danger")
        self.delete_button.clicked.connect(self._ask_to_delete)
        content.addWidget(self.gallery)
        content.addWidget(self.description)
        content.addWidget(self.delete_button, 0, Qt.AlignLeft)
        panel.body.addWidget(self._content)
        self.decision = DecisionPanel(self.model, self.life)
        layout.addWidget(self.decision)

        self.life.watch(self.model, self._show)
        self.life.watch(router, self._check_refresh)
        self._show()
        self._reload()

    def dispose(self) -> None:
        self.life.close()

    def _check_refresh(self) -> None:
        if self._router.refresh_count != self._seen_refresh:
            self._seen_refresh = self._router.refresh_count
            self._reload()

    def _reload(self) -> None:
        if self.model.activity is None:
            self.life.load(self.model.reload())

    def _ask_to_delete(self) -> None:
        if self.model.details.value is not None:
            confirm(
                self, self.life, deletion_question(self.model.details.value.listing), "Usuń ogłoszenie", True,
                lambda: self.life.change(self.model.delete()),
            )

    def _show(self) -> None:
        details, error = self.model.details.value, self.model.details.error
        self.conflict.set_text(self.model.conflict_message)
        self._error.set_text(error.message if error else None)
        self._retry.setVisible(error is not None and not error.is_not_found)
        self._spinner.setVisible(details is None and error is None)
        self._content.setVisible(details is not None)
        self.decision.setVisible(details is not None)
        self.delete_button.setEnabled(self.model.activity is None)
        if details is None or details == self._shown:
            return
        self._shown = details
        listing = details.listing
        self.link.set_text(listing.name)
        self._price.setText(format_price(listing.price))
        self._badges.set_badges(listing_badge(listing.status))
        self.gallery.set_images(tuple(self._app.media_url(image.url) for image in details.images), listing.name)
        self.description.set_text(details.description or "Brak opisu.")
