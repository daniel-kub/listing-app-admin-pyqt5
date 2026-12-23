"""One report: its status, the admin's note and the reported conversation."""

from __future__ import annotations

from .app_model import AppModel
from .errors import APIError
from .observable import Observable
from .reports import Report, ReportMessage, ReportStatus
from .resource import Resource

MAX_NOTE_LENGTH = 1000


class ReportDetailModel(Observable):
    def __init__(self, report_id: str, app: AppModel) -> None:
        super().__init__()
        self.id = report_id
        self.report: Resource[Report] = Resource()
        self.note = ""
        self.error: str | None = None
        # The status being saved right now.
        self.saving: ReportStatus | None = None
        self._saved_note = ""
        self._app = app
        self.report.subscribe(self._changed)

    @property
    def note_length(self) -> int:
        return len(self.note.strip())

    @property
    def has_unsaved_note(self) -> bool:
        return self.note.strip() != self._saved_note

    def set_note(self, note: str) -> None:
        self.note = note
        self.error = None
        self._changed()

    async def load(self) -> None:
        if await self.report.load(lambda: self._app.api.report(self.id)) and self.report.value:
            # Take over the server's note unless the admin is in the middle of writing one.
            is_edited = self.has_unsaved_note
            self._saved_note = (self.report.value.admin_note or "").strip()
            if not is_edited:
                self.note = self._saved_note
            self._changed()

    async def save(self, status: ReportStatus) -> None:
        """The API clears the note when it is left out, so the current text is always sent along."""
        current = self.report.value
        if self.saving is not None or current is None:
            return
        sent = self.note.strip()
        if len(sent) > MAX_NOTE_LENGTH:
            self.error = f"Notatka może mieć maks. {MAX_NOTE_LENGTH} znaków."
            self._changed()
            return
        self.saving = status
        self.error = None
        self._changed()
        try:
            updated = await self._app.api.set_report_status(self.id, status, sent or None)
        except APIError as error:
            if error.is_not_found:
                await self.load()
            elif "note" in error.invalid_fields:
                self.error = "Sprawdź treść notatki."
            elif not error.is_silent:
                self.error = error.message
        else:
            self._saved_note = (updated.admin_note or "").strip()
            if self.note.strip() == sent:
                self.note = self._saved_note
            self.report.set(updated)
            self._app.notify(
                "Zapisano notatkę." if status is current.status
                else f"Zmieniono status zgłoszenia na „{status.label}”."
            )
            self._app.data_changed()
        finally:
            self.saving = None
            self._changed()


class ReportMessagesModel(Observable):
    """The reported conversation, newest page first; older messages are added on request."""

    def __init__(self, report_id: str, app: AppModel) -> None:
        super().__init__()
        self.messages: tuple[ReportMessage, ...] = ()
        self.has_more = False
        self.has_loaded = False
        self.is_loading = False
        self.error: APIError | None = None
        self._report_id = report_id
        self._app = app

    async def load_more(self) -> None:
        """Loads the first page, then every call adds the page before it."""
        if self.is_loading or (self.has_loaded and not self.has_more):
            return
        self.is_loading = True
        self.error = None
        self._changed()
        before = self.messages[0].id if self.messages else None
        try:
            page = await self._app.api.report_messages(self._report_id, before)
            self.messages = page.items + self.messages
            self.has_more = page.has_more
            self.has_loaded = True
        except APIError as error:
            if not error.is_silent:
                self.error = error
        finally:
            self.is_loading = False
            self._changed()
