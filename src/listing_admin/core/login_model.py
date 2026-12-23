"""The login form."""

from __future__ import annotations

import math
import time

from .app_model import AppModel
from .errors import APIError
from .observable import Observable

DEFAULT_BLOCK_SECONDS = 60


class LoginModel(Observable):
    def __init__(self, app: AppModel) -> None:
        super().__init__()
        self.email = ""
        self.password = ""
        self.error: str | None = None
        self.is_submitting = False
        self._blocked_until = 0.0
        self._app = app

    def seconds_blocked(self, now: float | None = None) -> int:
        """`now` is a reading of `time.monotonic`, so changing the clock does not unlock the button."""
        return max(0, math.ceil(self._blocked_until - (time.monotonic() if now is None else now)))

    async def submit(self) -> None:
        if self.is_submitting or self.seconds_blocked() > 0:
            return
        email = self.email.strip()
        if not email or not self.password:
            self.error = "Podaj e-mail i hasło."
            self._changed()
            return
        self.is_submitting = True
        self.error = None
        self._changed()
        try:
            await self._app.client.login(email, self.password)
            self.password = ""
            self._changed()
            await self._app.load_me()
        except APIError as error:
            if error.status == 429:
                seconds = DEFAULT_BLOCK_SECONDS if error.retry_after is None else error.retry_after
                self._blocked_until = time.monotonic() + seconds
            self.error = error.message
        finally:
            self.is_submitting = False
            self._changed()
