"""The only error type that leaves the networking layer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

import simplejson

_NOT_FOUND_CODES = {"USER_NOT_FOUND", "LISTING_NOT_FOUND", "REPORT_NOT_FOUND"}
# English texts produced by the web framework, not by the application.
_FRAMEWORK_MESSAGES = {"Not Found", "Method Not Allowed", "Not authenticated"}


class ErrorKind(Enum):
    HTTP = "http"
    NETWORK = "network"
    INVALID_RESPONSE = "invalid_response"
    # The request outlived its session; the app is already showing the login screen.
    SESSION_ENDED = "session_ended"


@dataclass(eq=False)
class APIError(Exception):
    kind: ErrorKind
    status: int | None = None
    # Stable code meant for logic, e.g. `EMAIL_TAKEN`.
    code: str | None = None
    # Text safe to show to the user.
    message: str = ""
    invalid_fields: tuple[str, ...] = ()
    retry_after: int | None = None
    # How many listings block the change or would lose data.
    listing_count: int | None = None

    def __post_init__(self) -> None:
        if not self.message:
            self.message = _default_message(self.kind, self.status)

    def __str__(self) -> str:
        # Without the server's text, so that it can never reach a log.
        return " ".join(str(part) for part in (self.kind.value, self.status, self.code) if part is not None)

    @staticmethod
    def http(status: int, **fields: Any) -> APIError:
        return APIError(ErrorKind.HTTP, status, **fields)

    @staticmethod
    def network() -> APIError:
        return APIError(ErrorKind.NETWORK)

    @staticmethod
    def invalid_response() -> APIError:
        return APIError(ErrorKind.INVALID_RESPONSE)

    @staticmethod
    def session_ended() -> APIError:
        return APIError(ErrorKind.SESSION_ENDED)

    @property
    def is_not_found(self) -> bool:
        return self.code in _NOT_FOUND_CODES

    @property
    def is_silent(self) -> bool:
        """Errors the user does not need to see."""
        return self.kind is ErrorKind.SESSION_ENDED


def _default_message(kind: ErrorKind, status: int | None) -> str:
    if kind is ErrorKind.NETWORK:
        return "Brak połączenia z serwerem. Sprawdź sieć i spróbuj ponownie."
    if kind is ErrorKind.INVALID_RESPONSE:
        return "Serwer zwrócił nieoczekiwaną odpowiedź."
    if kind is ErrorKind.SESSION_ENDED:
        return "Sesja wygasła."
    if status is not None and status >= 500:
        return f"Błąd serwera ({status}). Spróbuj ponownie za chwilę."
    if status == 404:
        return "Nie znaleziono."
    if status == 429:
        return "Zbyt wiele prób. Spróbuj ponownie później."
    return f"Serwer odrzucił żądanie ({status})."


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_error(status: int, body: bytes, retry_after: str | None = None) -> APIError:
    """Handles all three shapes of `detail`: text, `{code, message}` and a list of validation errors."""
    seconds = int(retry_after) if retry_after and retry_after.isascii() and retry_after.isdigit() else None
    default = APIError.http(status, retry_after=seconds)
    try:
        document = simplejson.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return default
    detail = document.get("detail") if isinstance(document, dict) else None

    if isinstance(detail, str):
        if status < 500 and detail not in _FRAMEWORK_MESSAGES:
            return APIError.http(status, message=detail, retry_after=seconds)
        return default
    if isinstance(detail, dict):
        code, message, count = detail.get("code"), detail.get("message"), detail.get("listing_count")
        if not isinstance(code, str) or not isinstance(message, str):
            return default
        return APIError.http(
            status, code=code, message=message, retry_after=seconds, listing_count=count if _is_int(count) else None
        )
    if isinstance(detail, list) and detail:
        fields = []
        for error in detail:
            loc = error.get("loc") if isinstance(error, dict) else None
            if not isinstance(loc, list):
                return default
            # `loc` is ["body", "email"]; an error of the whole body has no field name.
            if len(loc) > 1 and isinstance(loc[-1], str):
                fields.append(loc[-1])
        return APIError.http(
            status, message="Serwer odrzucił dane jako nieprawidłowe.", invalid_fields=tuple(fields),
            retry_after=seconds,
        )
    return default
