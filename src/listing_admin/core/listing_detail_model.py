"""Details of one listing and the decision about it.

The data changes only when the admin opens or refreshes the screen or makes a decision, never
silently in the background.
"""

from __future__ import annotations

from enum import Enum

from .app_model import AppModel
from .errors import APIError
from .models import Listing, ListingDetails, Verdict
from .observable import Observable
from .resource import Resource
from .user_actions import Question

MAX_NOTE_LENGTH = 500
REJECTION_REASONS = (
    "Zdjęcie nie przedstawia przedmiotu.",
    "Opis jest niepełny lub wprowadza w błąd.",
    "Przedmiot jest niedozwolony w serwisie.",
    "Niewłaściwa kategoria.",
    "Nieodpowiednie słownictwo lub treść.",
    "Duplikat innego ogłoszenia.",
)
CONFLICT_MESSAGE = (
    "Ogłoszenie zmieniło się od otwarcia. Sprawdź aktualną wersję i zdecyduj ponownie. "
    "Twoja notatka została zachowana."
)


class Activity(Enum):
    ACCEPTING = "accepting"
    REJECTING = "rejecting"
    DELETING = "deleting"


def deletion_question(listing: Listing) -> Question:
    return Question(
        "Usunąć ogłoszenie?",
        f"„{listing.name}” (autor: {listing.author.display_name}) zniknie na zawsze razem ze zdjęciami. "
        "Tego nie da się cofnąć.",
    )


class ListingDetailModel(Observable):
    def __init__(self, listing_id: str, app: AppModel) -> None:
        super().__init__()
        self.id = listing_id
        self.details: Resource[ListingDetails] = Resource()
        self.note = ""
        self.note_error: str | None = None
        self.decision_error: str | None = None
        # Set after `LISTING_CHANGED`, until the admin decides again.
        self.conflict_message: str | None = None
        # The content on screen is known to be outdated, so no decision may be based on it.
        self.needs_reload = False
        self.activity: Activity | None = None
        self._app = app
        self.details.subscribe(self._changed)

    @property
    def note_length(self) -> int:
        return len(self.note.strip())

    @property
    def can_decide(self) -> bool:
        return (
            self.activity is None and not self.needs_reload
            and not self.details.is_loading and self.details.value is not None
        )

    def set_note(self, note: str) -> None:
        self.note = note
        self.note_error = None
        self._changed()

    def add_reason(self, reason: str) -> None:
        if reason not in self.note:
            self.set_note(f"{self.note.strip()} {reason}".strip())

    async def reload(self) -> None:
        """Explicit refresh by the admin: the content may change, the note stays."""
        if self.activity is None:
            await self._fetch()

    async def _fetch(self) -> None:
        if await self.details.load(lambda: self._app.api.listing(self.id)):
            self.needs_reload = False
            self._changed()

    async def decide(self, verdict: Verdict) -> None:
        seen = self.details.value
        if not self.can_decide or seen is None:
            return
        note = self.note.strip()
        if verdict is Verdict.REJECTED and not note:
            self.note_error = "Podaj powód odrzucenia."
            self._changed()
            return
        if len(note) > MAX_NOTE_LENGTH:
            self.note_error = f"Notatka może mieć maks. {MAX_NOTE_LENGTH} znaków."
            self._changed()
            return

        self._begin(Activity.ACCEPTING if verdict is Verdict.ACCEPTED else Activity.REJECTING)
        self.conflict_message = None
        try:
            updated = await self._app.api.decide(self.id, verdict, note or None, seen.listing.updated_at)
        except APIError as error:
            await self._decision_failed(error)
        else:
            self.details.set(updated)
            self.set_note("")
            done = "Zaakceptowano" if verdict is Verdict.ACCEPTED else "Odrzucono"
            self._app.notify(f"{done} ogłoszenie „{updated.listing.name}”.")
            self._app.data_changed()
        finally:
            self._finish()

    async def _decision_failed(self, error: APIError) -> None:
        if error.code == "LISTING_CHANGED":
            self.conflict_message = CONFLICT_MESSAGE
            self.needs_reload = True
            await self._fetch()
            self._app.data_changed()
        elif error.code == "LISTING_NOT_FOUND":
            await self._fetch()
            self._app.data_changed()
        elif "note" in error.invalid_fields:
            self.note_error = "Sprawdź treść notatki."
        elif not error.is_silent:
            self.decision_error = error.message

    async def delete(self) -> bool:
        """Returns True when the listing no longer exists."""
        if self.activity is not None or self.details.value is None:
            return False
        name = self.details.value.listing.name
        self._begin(Activity.DELETING)
        try:
            await self._app.api.delete_listing(self.id)
        except APIError as error:
            if error.code != "LISTING_NOT_FOUND":
                if not error.is_silent:
                    self.decision_error = error.message
                return False
            self._app.notify(f"Ogłoszenie „{name}” było już usunięte.")
        else:
            self._app.notify(f"Usunięto ogłoszenie „{name}”.")
        finally:
            self._finish()
        self._app.data_changed()
        return True

    def _begin(self, activity: Activity) -> None:
        self.activity = activity
        self.decision_error = None
        self._changed()

    def _finish(self) -> None:
        self.activity = None
        self._changed()
