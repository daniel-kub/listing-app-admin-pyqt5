"""Sends requests and owns the session.

Everything runs in one event loop, so a single refresh per process only needs a shared task.
`RefreshLock` and the shared `TokenStore` extend that to several running copies of the app.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, TypeVar
from urllib.parse import quote, urlencode

import simplejson

from .config import current_device
from .errors import APIError, parse_error
from .models import JSONObject, as_object, req_int, req_str
from .refresh_lock import RefreshLock
from .token_store import SessionTokens, TokenStore, TokenStoreError
from .transport import DEFAULT_TIMEOUT, HTTPRequest, HTTPResponse, HTTPTransport

T = TypeVar("T")
Query = Sequence[tuple[str, str]]

LOGOUT_TIMEOUT = 10.0
REFRESH_PATH = "/api/auth/session_token"
LOGOUT_PATH = "/api/auth/logout"


class EndReason(Enum):
    LOGGED_OUT = "logged_out"
    EXPIRED = "expired"
    NOT_ADMIN = "not_admin"


@dataclass(frozen=True)
class SessionEnd:
    reason: EndReason
    message: str | None = None


class APIClient:
    def __init__(self, base_url: str, transport: HTTPTransport, store: TokenStore, lock: RefreshLock) -> None:
        self.base_url = base_url
        # Called whenever a session ends, whatever the cause.
        self.on_session_end: Callable[[SessionEnd], None] | None = None
        self._transport = transport
        self._store = store
        self._lock = lock
        self._tokens: SessionTokens | None = None
        # The refresh in progress with its session. Its task returns errors instead of raising them,
        # so nothing is lost when every waiting request has been cancelled.
        self._refresh: tuple[str, asyncio.Task[SessionTokens | APIError]] | None = None
        self._logging_out: str | None = None
        # False after a failed write: the store then holds an already used refresh token.
        self._store_is_current = True
        # One thread, so the store sees operations in the order they were requested. The system may
        # ask for permission to use the password store, which must not freeze the window.
        self._store_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="token-store")
        self._background: set[asyncio.Task[Any]] = set()

    # Session

    async def restore_session(self) -> bool:
        """Loads a saved session. Returns False when the user has to log in."""
        try:
            self._tokens = await self._in_store_thread(self._store.load)
        except TokenStoreError:
            self._tokens = None
        self._store_is_current = True
        return self._tokens is not None

    async def login(self, email: str, password: str) -> None:
        device = current_device()
        body = {"email": email, "password": password, "device_name": device.name, "device_type": device.type}
        # Bypasses `_authorized`: a 401 here means a wrong password, not an expired token.
        response = await self._transport.send(self._request("POST", "/api/admin/login", body=body))
        _check(response)
        await self._store_tokens(_parse_pair(response, session_id=str(uuid.uuid4())))

    async def logout(self) -> None:
        """Always ends the local session, even when the server cannot be reached."""
        if self._tokens is None:
            return
        session_id = self._tokens.session_id
        self._logging_out = session_id
        try:
            async with asyncio.timeout(LOGOUT_TIMEOUT):
                await self._authorized("DELETE", LOGOUT_PATH, timeout=LOGOUT_TIMEOUT)
        except (APIError, TimeoutError):
            pass
        finally:
            await self._end(session_id, SessionEnd(EndReason.LOGGED_OUT))
            self._logging_out = None

    async def close(self) -> None:
        """Lets a running refresh and revocation finish: an interrupted rotation loses the session."""
        tasks = list(self._background)
        if tasks:
            await asyncio.wait(tasks, timeout=5)
        await self._transport.close()
        self._store_thread.shutdown(wait=False)

    async def _store_tokens(self, new: SessionTokens) -> None:
        self._tokens = new
        try:
            await self._in_store_thread(lambda: self._store.save(new))
            self._store_is_current = True
        except TokenStoreError:
            self._store_is_current = False

    async def _end(self, session_id: str, end: SessionEnd, clear_store: bool = True) -> None:
        """Ends the session only if it is still the active one, so late responses cannot end a newer login."""
        if not self._is_active(session_id):
            return
        self._tokens = None
        self._refresh = None
        # Requested before anyone is notified, so it cannot erase the tokens of a following login.
        clearing = self._in_store_thread(self._store.clear) if clear_store else None
        if self.on_session_end is not None:
            self.on_session_end(SessionEnd(EndReason.LOGGED_OUT) if self._logging_out == session_id else end)
        if clearing is not None:
            try:
                await clearing
            except TokenStoreError:
                pass

    def _is_active(self, session_id: str) -> bool:
        return self._tokens is not None and self._tokens.session_id == session_id

    def _in_store_thread(self, operation: Callable[[], T]) -> asyncio.Future[T]:
        future = asyncio.get_running_loop().run_in_executor(self._store_thread, operation)
        # Cancelling the caller must not cancel a write that is still waiting for the thread.
        future.add_done_callback(lambda done: done.cancelled() or done.exception())
        return asyncio.shield(future)

    def _in_background(self, coroutine: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    # Requests

    async def get(self, path: str, parse: Callable[[Any], T], query: Query = ()) -> T:
        return parse(_decode(await self._authorized("GET", path, query)))

    async def send(self, method: str, path: str, body: JSONObject, parse: Callable[[Any], T], query: Query = ()) -> T:
        return parse(_decode(await self._authorized(method, path, query, body)))

    async def send_empty(self, method: str, path: str, query: Query = ()) -> None:
        """For endpoints answering 204: the body is never parsed."""
        await self._authorized(method, path, query)

    async def _authorized(
        self, method: str, path: str, query: Query = (), body: JSONObject | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> HTTPResponse:
        used = self._tokens
        if used is None:
            raise APIError.session_ended()
        request = self._request(method, path, query, body, timeout)

        response = await self._send_with_token(request, used)
        if response.status == 401:
            used = await self._refreshed_tokens(used)
            response = await self._send_with_token(request, used)
            if response.status == 401:
                await self._end(used.session_id, SessionEnd(EndReason.EXPIRED))
                raise APIError.session_ended()
        # The user may have logged out, or in as someone else, while the request was running.
        if not self._is_active(used.session_id):
            raise APIError.session_ended()

        try:
            _check(response)
        except APIError as error:
            if error.code != "NOT_ADMIN":
                raise
            # Best effort and in the background: the local session is over either way.
            revocation = self._request("DELETE", LOGOUT_PATH, timeout=LOGOUT_TIMEOUT)
            self._in_background(self._send_ignoring_errors(revocation, used))
            await self._end(used.session_id, SessionEnd(EndReason.NOT_ADMIN, error.message))
            raise APIError.session_ended() from None
        return response

    async def _send_with_token(self, request: HTTPRequest, tokens: SessionTokens) -> HTTPResponse:
        headers = {**request.headers, "Authorization": f"Bearer {tokens.access_token}"}
        return await self._transport.send(replace(request, headers=headers))

    async def _send_ignoring_errors(self, request: HTTPRequest, tokens: SessionTokens) -> None:
        try:
            await self._send_with_token(request, tokens)
        except APIError:
            pass

    # Refresh

    async def _refreshed_tokens(self, used: SessionTokens) -> SessionTokens:
        current = self._tokens
        if current is None or current.session_id != used.session_id:
            raise APIError.session_ended()
        # Someone has already refreshed since this request was sent.
        if current.access_token != used.access_token:
            return current
        if self._refresh is None:
            # A separate task: closing the view that sent the request must not interrupt the rotation
            # halfway, because the new refresh token would be lost.
            self._refresh = (current.session_id, self._in_background(self._refresh_task(current)))
        result = await asyncio.shield(self._refresh[1])
        if isinstance(result, APIError):
            raise replace(result)  # a copy, because every waiting request raises its own
        return result

    async def _refresh_task(self, current: SessionTokens) -> SessionTokens | APIError:
        try:
            async with self._lock.hold():
                return await self._perform_refresh(current)
        except APIError as error:
            return error
        finally:
            if self._refresh is not None and self._refresh[0] == current.session_id:
                self._refresh = None

    async def _perform_refresh(self, current: SessionTokens) -> SessionTokens:
        session_id = current.session_id
        latest = current
        if self._store_is_current:
            try:
                stored = await self._in_store_thread(self._store.load)
            except TokenStoreError:
                stored = current  # not a reason to log out; carry on with the pair in memory
            if stored is None or stored.session_id != session_id:
                # Another copy of the app logged out or switched accounts; leave its tokens alone.
                await self._end(session_id, SessionEnd(EndReason.EXPIRED), clear_store=False)
                raise APIError.session_ended()
            if not self._is_active(session_id):
                raise APIError.session_ended()
            if stored.refresh_token != current.refresh_token:
                latest = stored
                if not stored.is_expired:
                    self._tokens = stored
                    return stored

        request = self._request("POST", REFRESH_PATH)
        headers = {**request.headers, "refresh-token": latest.refresh_token}
        response = await self._transport.send(replace(request, headers=headers))
        if response.status == 401:
            await self._end(session_id, SessionEnd(EndReason.EXPIRED))
            raise APIError.session_ended()
        _check(response)
        new = _parse_pair(response, session_id)
        # A logout during the refresh must not bring the session back.
        if not self._is_active(session_id):
            raise APIError.session_ended()
        await self._store_tokens(new)
        return new

    # HTTP

    def _request(
        self, method: str, path: str, query: Query = (), body: JSONObject | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> HTTPRequest:
        url = self.base_url + path
        if query:
            url += "?" + urlencode(query, quote_via=quote, safe="", errors="replace")
        headers = {"Accept": "application/json"}
        content = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            content = simplejson.dumps(body, use_decimal=True, ensure_ascii=False).encode("utf-8", errors="replace")
        return HTTPRequest(method, url, headers, content, timeout)


def _check(response: HTTPResponse) -> None:
    if not 200 <= response.status < 300:
        raise parse_error(response.status, response.body, response.headers.get("retry-after"))


def _decode(response: HTTPResponse) -> Any:
    try:
        return simplejson.loads(response.body.decode("utf-8"), use_decimal=True)
    except (ValueError, RecursionError):
        raise APIError.invalid_response() from None


def _parse_pair(response: HTTPResponse, session_id: str) -> SessionTokens:
    data = as_object(_decode(response))
    try:
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=req_int(data, "expires_in"))
    except OverflowError:
        raise APIError.invalid_response() from None
    return SessionTokens(req_str(data, "access_token"), req_str(data, "refresh_token"), expires_at, session_id)
