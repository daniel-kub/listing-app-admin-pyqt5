"""Details of one listing and the decision panel, which reports use as well."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget

from ...core.app_model import AppModel
from ...core.formatting import format_date, format_price
from ...core.listing_detail_model import (
    MAX_NOTE_LENGTH, REJECTION_REASONS, Activity, ListingDetailModel, deletion_question,
)
from ...core.models import ListingDetails, ListingStatus, Verdict
from ...core.router import ListingRoute, Router, UserRoute
from ..components.basic import Button, Label, LinkButton, TextBlock, clear_layout
from ..components.feedback import (
    BANNED, MANUAL_DECISION, Badges, Banner, FieldError, Hint, ResourceView, listing_badge,
)
from ..components.forms import MenuButton, NoteField, confirm
from ..components.gallery import Gallery
from ..components.layout import Columns, Divider, InfoRow, Panel, ScrollPage, column, row
from ..tasks import Lifetime
from .base import Screen


class DecisionPanel(Panel):
    def __init__(self, model: ListingDetailModel, life: Lifetime) -> None:
        super().__init__("Decyzja")
        self._model = model
        self.note = NoteField("Notatka (wymagana przy odrzuceniu)", MAX_NOTE_LENGTH)
        self.note.edited.connect(model.set_note)
        self.body.addWidget(self.note)
        self.reasons = MenuButton("Wstaw gotowy powód", REJECTION_REASONS)
        self.reasons.chosen.connect(model.add_reason)
        # Absolute, because the button itself is laid out from right to left.
        self.body.addWidget(self.reasons, 0, Qt.AlignLeft | Qt.AlignAbsolute)
        buttons = row()
        self.accept_button = Button("Zaakceptuj", "primary", large=True)
        self.accept_button.clicked.connect(lambda: life.change(model.decide(Verdict.ACCEPTED)))
        self.reject_button = Button("Odrzuć", "danger", large=True)
        self.reject_button.clicked.connect(lambda: life.change(model.decide(Verdict.REJECTED)))
        buttons.addWidget(self.accept_button)
        buttons.addWidget(self.reject_button)
        self.body.addLayout(buttons)
        self.error = FieldError()
        self.body.addWidget(self.error)
        self.body.addWidget(Hint(
            "Notatkę widzi tylko administracja, nie autor. Edycja ogłoszenia przez autora zaczyna weryfikację "
            "od nowa, także po odrzuceniu."
        ))
        life.watch(model, self._show)
        self._show()

    def _show(self) -> None:
        model = self._model
        self.note.show_note(model.note, model.note_length, model.note_error)
        for button, activity in (
            (self.accept_button, Activity.ACCEPTING), (self.reject_button, Activity.REJECTING),
        ):
            button.setEnabled(model.can_decide)
            button.set_busy(model.activity is activity)
        self.error.set_text(model.decision_error)


class ListingDetailScreen(Screen):
    follows_revision = False

    def __init__(self, app: AppModel, router: Router, listing_id: str) -> None:
        super().__init__(app, router)
        self.model = ListingDetailModel(listing_id, app)
        self._shown: ListingDetails | None = None
        self.set_title("Ogłoszenie")

        page = ScrollPage(1200)
        header = column(spacing=6)
        self._name = TextBlock(role="title")
        header.addWidget(self._name)
        line = row(spacing=10)
        self._price = Label(role="subtitle")
        self._badges = Badges()
        line.addWidget(self._price)
        line.addWidget(self._badges)
        line.addStretch(1)
        header.addLayout(line)
        page.body.addLayout(header)
        self.conflict = Banner("sync")
        page.body.addWidget(self.conflict)
        columns = Columns()
        page.body.addWidget(columns)

        self.gallery = Gallery(self.life)
        columns.main.addWidget(self.gallery)
        content = Panel("Opis i cechy")
        self.description = TextBlock()
        content.body.addWidget(self.description)
        content.body.addWidget(Divider())
        self._category = InfoRow("Kategoria")
        self._filters = column()
        self._created, self._updated = InfoRow("Dodano"), InfoRow("Zmieniono")
        content.body.addWidget(self._category)
        content.body.addLayout(self._filters)
        content.body.addWidget(self._created)
        content.body.addWidget(self._updated)
        columns.main.addWidget(content)

        self.decision = DecisionPanel(self.model, self.life)
        columns.side.addWidget(self.decision)
        columns.side.addWidget(self._make_verification_panel())
        author = Panel("Autor")
        self.author_link = LinkButton()
        self.author_link.clicked.connect(self._open_author)
        self._author_email = TextBlock(tone="muted")
        self._author_badges = Badges()
        for widget in (self.author_link, self._author_email, self._author_badges):
            author.body.addWidget(widget)
        columns.side.addWidget(author)
        self.delete_button = Button("Usuń ogłoszenie…", "danger")
        self.delete_button.clicked.connect(self._ask_to_delete)
        columns.side.addWidget(self.delete_button, 0, Qt.AlignLeft)

        self.view = ResourceView(
            self.model.details, page, self.reload, self.life,
            "To ogłoszenie nie istnieje albo zostało usunięte.", router.return_to_list,
        )
        column(self, 0).addWidget(self.view)
        self.life.watch(self.model, self._show)
        self.reload()

    def _make_verification_panel(self) -> QWidget:
        panel = Panel("Weryfikacja")
        self._status, self._finished, self._attempts = InfoRow("Status"), InfoRow("Zakończono"), InfoRow("Próby AI")
        for info in (self._status, self._finished, self._attempts):
            panel.body.addWidget(info)
        note = column(spacing=4)
        note.addWidget(Label("Notatka"))
        self._verification_note = TextBlock(tone="muted")
        note.addWidget(self._verification_note)
        panel.body.addLayout(note)
        self._hint = Hint()
        panel.body.addWidget(self._hint)
        return panel

    def reload(self) -> None:
        # Refused while a decision is being sent; its result will be shown anyway.
        if self.model.activity is None:
            self.life.load(self.model.reload())

    def _open_author(self) -> None:
        if self._shown:
            self.router.open(UserRoute(self._shown.listing.author.id))

    def _ask_to_delete(self) -> None:
        if self.model.details.value is None:
            return
        confirm(
            self, self.life, deletion_question(self.model.details.value.listing), "Usuń ogłoszenie", True,
            lambda: self.life.change(self._delete()),
        )

    async def _delete(self) -> None:
        # The history of the window is corrected even when this screen has been closed in the meantime.
        if await self.model.delete():
            self.router.leave_deleted(ListingRoute(self.model.id))

    def _show(self) -> None:
        self.conflict.set_text(self.model.conflict_message)
        self.delete_button.setEnabled(self.model.activity is None)
        details = self.model.details.value
        if details is None or details == self._shown:
            return
        self._shown = details
        listing = details.listing
        self.set_title(listing.name)
        self._name.set_text(listing.name)
        self._price.setText(format_price(listing.price))
        self._badges.set_badges(
            listing_badge(listing.status), MANUAL_DECISION if listing.needs_manual_decision else None
        )
        self.gallery.set_images(tuple(self.app.media_url(image.url) for image in details.images), listing.name)
        self.description.set_text(details.description or "Brak opisu.")
        self._category.set_value(listing.category_name)
        clear_layout(self._filters)
        for item in details.filters:
            self._filters.addWidget(InfoRow(item.name, item.label, long_label=True))
        self._created.set_value(format_date(listing.created_at))
        self._updated.set_value(format_date(listing.updated_at))

        self._status.set_value(listing.status.label)
        finished_at = details.verification_finished_at
        self._finished.set_value(format_date(finished_at) if finished_at else None)
        self._attempts.set_value(str(listing.verification_attempts))
        self._verification_note.set_text(listing.verification_note or "Brak")
        if listing.needs_manual_decision:
            self._hint.set_text("AI nie sprawdzi już tego ogłoszenia. Potrzebna jest decyzja administratora.")
        elif listing.status in (ListingStatus.PENDING, ListingStatus.PROCESSING):
            self._hint.set_text("AI może w każdej chwili zmienić status. Odśwież (⌘R), żeby zobaczyć aktualny.")
        else:
            self._hint.set_text(None)

        author = listing.author
        self.author_link.set_text(author.display_name)
        self._author_email.set_text(author.email)
        self._author_email.setVisible(author.display_name != author.email)
        self._author_badges.set_badges(BANNED if author.is_banned else None)
