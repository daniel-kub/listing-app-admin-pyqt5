"""Session tokens live only in memory and in the system password store, never in a plain file."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Protocol

import keyring
import keyring.errors
import simplejson

from .config import APP_ID


@dataclass(frozen=True)
class SessionTokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime
    # Local id of the login. Survives refreshes, so a pair from another login is never mixed in.
    session_id: str

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= datetime.now(timezone.utc)

    def to_json(self) -> str:
        return simplejson.dumps({
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at.isoformat(),
            "session_id": self.session_id,
        })

    @staticmethod
    def from_json(text: str) -> SessionTokens:
        """Raises `TokenStoreError` for anything that `to_json` has not written."""
        try:
            data = simplejson.loads(text)
            access, refresh, session = data["access_token"], data["refresh_token"], data["session_id"]
            expires = datetime.fromisoformat(data["expires_at"])
        except (ValueError, KeyError, TypeError):
            raise TokenStoreError from None
        if not all(isinstance(value, str) and value for value in (access, refresh, session)) or expires.tzinfo is None:
            raise TokenStoreError
        return SessionTokens(access, refresh, expires, session)


class TokenStoreError(Exception):
    """The store cannot be read or written. Carries no details, because they could contain a token."""


class TokenStore(Protocol):
    """Every method may raise `TokenStoreError`. They run outside the event loop's thread."""

    def load(self) -> SessionTokens | None: ...
    def save(self, tokens: SessionTokens) -> None: ...
    def clear(self) -> None: ...


class KeyringTokenStore:
    """Keeps the tokens in the system password store, separately for every server."""

    service = f"{APP_ID}.session"

    def __init__(self, server: str) -> None:
        self._account = server

    def load(self) -> SessionTokens | None:
        try:
            text = self._backend().get_password(self.service, self._account)
        except TokenStoreError:
            raise
        except Exception:  # backends raise their own, undocumented errors
            raise TokenStoreError from None
        return None if text is None else SessionTokens.from_json(text)

    def save(self, tokens: SessionTokens) -> None:
        try:
            self._backend().set_password(self.service, self._account, tokens.to_json())
        except Exception:
            raise TokenStoreError from None

    def clear(self) -> None:
        try:
            self._backend().delete_password(self.service, self._account)
        except keyring.errors.PasswordDeleteError:
            pass  # there was nothing to delete
        except Exception:
            raise TokenStoreError from None

    @staticmethod
    def _backend() -> Any:
        backend = keyring.get_keyring()
        for candidate in (backend, *getattr(backend, "backends", ())):
            # `keyrings.alt` keeps passwords in files; better no saved session than that.
            if type(candidate).__module__.startswith("keyrings.alt"):
                raise TokenStoreError
        return backend


class InMemoryTokenStore:
    """For tests."""

    def __init__(self, tokens: SessionTokens | None = None) -> None:
        self._lock = Lock()
        self._tokens = tokens

    def load(self) -> SessionTokens | None:
        with self._lock:
            return self._tokens

    def save(self, tokens: SessionTokens) -> None:
        with self._lock:
            self._tokens = tokens

    def clear(self) -> None:
        with self._lock:
            self._tokens = None
