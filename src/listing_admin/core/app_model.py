"""State shared by all windows: the session, notifications and the data revision."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from itertools import count

from .api_client import APIClient, EndReason, SessionEnd
from .endpoints import AdminAPI
from .errors import APIError, ErrorKind
from .models import Me
from .observable import Observable

EXPIRED_MESSAGE = "Sesja wygasła. Zaloguj się ponownie."
MAX_TOASTS = 3
SUCCESS_SECONDS = 5
ERROR_SECONDS = 8
_toast_ids = count(1)


@dataclass(frozen=True)
class Toast:
    text: str
    is_error: bool
    id: int = field(default_factory=lambda: next(_toast_ids))


@dataclass(frozen=True)
class Restoring:
    pass


@dataclass(frozen=True)
class RestoreFailed:
    """A session exists, but its owner could not be loaded (e.g. the server is down)."""

    error: APIError


@dataclass(frozen=True)
class SignedOut:
    message: str | None = None


@dataclass(frozen=True)
class SignedIn:
    me: Me


Phase = Restoring | RestoreFailed | SignedOut | SignedIn


class AppModel(Observable):
    def __init__(self, client: APIClient) -> None:
        super().__init__()
        self.client = client
        self.api = AdminAPI(client)
        self.phase: Phase = Restoring()
        self.is_logging_out = False
        self.toasts: tuple[Toast, ...] = ()
        # Grows after every change. Lists, counters and user details reload when it does.
        self.revision = 0
        # Grows after a deliberate logout, so that the next person starts from the dashboard.
        self.logout_count = 0
        self._has_started = False
        client.on_session_end = self._session_ended

    @property
    def me(self) -> Me | None:
        return self.phase.me if isinstance(self.phase, SignedIn) else None

    @property
    def my_id(self) -> str | None:
        return self.me.id if self.me else None

    def media_url(self, path: str | None) -> str | None:
        """Resolves a relative media path. Anything else is ignored, so data cannot point at another server."""
        if path is None or not path.startswith("/media/"):
            return None
        return self.client.base_url + path

    async def start(self) -> None:
        """Restores the session; only the first call does anything."""
        if self._has_started:
            return
        self._has_started = True
        if await self.client.restore_session():
            await self.load_me()
        else:
            self._set_phase(SignedOut())

    async def load_me(self) -> None:
        self._set_phase(Restoring())
        try:
            me = await self.api.me()
        except APIError as error:
            if error.kind is not ErrorKind.SESSION_ENDED:
                self._set_phase(RestoreFailed(error))
            elif isinstance(self.phase, Restoring):
                # Usually `_session_ended` has already moved the app to the login screen.
                self._set_phase(SignedOut(EXPIRED_MESSAGE))
        else:
            self._set_phase(SignedIn(me))

    async def logout(self) -> None:
        if self.is_logging_out:
            return
        self.is_logging_out = True
        self._changed()
        try:
            await self.client.logout()
        finally:
            self.is_logging_out = False
            self._changed()

    def _session_ended(self, end: SessionEnd) -> None:
        self.toasts = ()
        if end.reason is EndReason.LOGGED_OUT:
            self.logout_count += 1
            self._set_phase(SignedOut())
        elif end.reason is EndReason.EXPIRED:
            self._set_phase(SignedOut(EXPIRED_MESSAGE))
        else:
            self._set_phase(SignedOut(end.message))

    def _set_phase(self, phase: Phase) -> None:
        self.phase = phase
        self._changed()

    def data_changed(self) -> None:
        self.revision += 1
        self._changed()

    # Notifications

    def notify(self, text: str, is_error: bool = False) -> None:
        toast = Toast(text, is_error)
        self.toasts = (*self.toasts, toast)[-MAX_TOASTS:]
        delay = ERROR_SECONDS if is_error else SUCCESS_SECONDS
        asyncio.get_running_loop().call_later(delay, self.dismiss, toast)
        self._changed()

    def notify_error(self, error: APIError) -> None:
        if not error.is_silent:
            self.notify(error.message, is_error=True)

    def dismiss(self, toast: Toast) -> None:
        if toast in self.toasts:
            self.toasts = tuple(other for other in self.toasts if other != toast)
            self._changed()
