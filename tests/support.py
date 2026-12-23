"""A stand-in for the server and ready-made answers. Needs no network, password store or Qt."""

from __future__ import annotations

import asyncio
import json
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from listing_admin.core.api_client import APIClient
from listing_admin.core.app_model import AppModel
from listing_admin.core.errors import APIError
from listing_admin.core.refresh_lock import RefreshLock
from listing_admin.core.token_store import InMemoryTokenStore, SessionTokens
from listing_admin.core.transport import HTTPRequest, HTTPResponse

BASE_URL = "http://server.test"
REFRESH = "/api/auth/session_token"
LOGOUT = "/api/auth/logout"


@dataclass(frozen=True)
class Call:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    body: bytes | None
    raw_url: str

    @property
    def token(self) -> str | None:
        value = self.headers.get("Authorization")
        return value.removeprefix("Bearer ") if value else None

    @property
    def json(self) -> Any:
        return json.loads(self.body) if self.body else None


@dataclass(frozen=True)
class Reply:
    status: int = 200
    body: str = ""
    headers: dict[str, str] = field(default_factory=dict)


def ok(value: Any, status: int = 200) -> Reply:
    return Reply(status, json.dumps(value))


def coded(status: int, code: str, message: str = "Komunikat", **extra: Any) -> Reply:
    return ok({"detail": {"code": code, "message": message, **extra}}, status)


UNAUTHORIZED = ok({"detail": "Token wygasł"}, 401)
Handler = Callable[[Call], Reply | Awaitable[Reply]]


class FakeServer:
    """Records every request and answers through a function, which may also raise `APIError`."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.calls: list[Call] = []

    async def send(self, request: HTTPRequest) -> HTTPResponse:
        parts = urlsplit(request.url)
        call = Call(
            request.method, unquote(parts.path), dict(parse_qsl(parts.query, keep_blank_values=True)),
            dict(request.headers), request.body, request.url,
        )
        self.calls.append(call)
        await asyncio.sleep(0)
        reply = self.handler(call)
        if not isinstance(reply, Reply):
            reply = await reply
        return HTTPResponse(reply.status, reply.body.encode(), {k.lower(): v for k, v in reply.headers.items()})

    async def close(self) -> None:
        pass

    def find(self, method: str, path: str) -> list[Call]:
        return [call for call in self.calls if (call.method, call.path) == (method, path)]


def token_json(name: str) -> dict[str, Any]:
    return {"access_token": name, "refresh_token": f"{name}-refresh", "token_type": "bearer", "expires_in": 900}


def tokens(name: str, session_id: str | None = None, expires_in: float = 900) -> SessionTokens:
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    return SessionTokens(name, f"{name}-refresh", expires_at, session_id or str(uuid.uuid4()))


async def make_client(server: FakeServer, store: Any = None, lock: Path | None = None) -> APIClient:
    lock = lock or Path(tempfile.mkdtemp()) / "refresh.lock"
    client = APIClient(BASE_URL, server, store or InMemoryTokenStore(tokens("old")), RefreshLock(lock))
    await client.restore_session()
    return client


ME = {
    "id": "me", "email": "admin@example.com", "username": "admin", "first_name": "Ada", "last_name": "Admin",
    "class_name": None, "avatar_url": None,
}


async def signed_in_app(handler: Handler, store: Any = None) -> tuple[AppModel, FakeServer]:
    """An app with a logged-in admin (`id: me`); other requests go to the handler."""
    server = FakeServer(lambda call: ok(ME) if call.path == "/api/user/me" else handler(call))
    app = AppModel(await make_client(server, store))
    await app.start()
    return app, server


async def error_of(operation: Awaitable[Any]) -> APIError:
    try:
        await operation
    except APIError as error:
        return error
    raise AssertionError("APIError was not raised")


async def wait_until(condition: Callable[[], bool], seconds: float = 5) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.005)


def user_json(user_id: str = "u1", **changes: Any) -> dict[str, Any]:
    return {
        "id": user_id, "email": "jan@example.com", "state": "unverified", "is_active": True, "is_banned": False,
        "created_at": "2026-12-22T15:22:55.436000", "username": "jan.nowak", "first_name": "Jan",
        "last_name": "Nowak", "class_id": None, "class_name": None, "avatar_url": None, "listing_count": 2,
        "active_sessions": 1, "oauth_accounts": [{"provider": "google", "provider_email": None}],
    } | changes


NO_PROFILE = {"state": "uncreated_account", "username": None, "first_name": None, "last_name": None}


def person_json(user_id: str = "u1", **changes: Any) -> dict[str, Any]:
    return {"id": user_id, "email": f"{user_id}@example.com", "username": None, "is_banned": False} | changes


def listing_json(listing_id: str = "l1", **changes: Any) -> dict[str, Any]:
    return {
        "id": listing_id, "name": "Rower", "price": 10.5, "status": "pending", "verification_note": None,
        "verification_attempts": 0, "created_at": "2026-12-22T15:00:00",
        "updated_at": "2026-12-22T15:22:55.436000", "category_id": 3, "category_name": "Sport",
        "author": person_json(), "description": "Opis", "verification_finished_at": None,
        "filters": [
            {"filter_id": 1, "name": "Stan", "value": "nowy"}, {"filter_id": 2, "name": "Rozmiar", "value": 1},
            {"filter_id": 3, "name": "Sprawny", "value": True},
        ],
        "images": [
            {"url": "/media/listings/b.webp", "position": 1}, {"url": "/media/listings/a.webp", "position": 0},
        ],
    } | changes


def report_json(report_id: str = "r1", **changes: Any) -> dict[str, Any]:
    return {
        "id": report_id, "target_type": "conversation", "reason": "harassment", "description": "Opis zgłoszenia",
        "status": "open", "admin_note": None, "created_at": "2026-12-22T15:22:55.436000", "handled_at": None,
        "handled_by": None, "reporter": person_json("u2", username="ola"), "reported_user": person_json("u1"),
        "listing": {"id": None, "name": "Rower"}, "has_messages": True,
    } | changes


def message_json(message_id: int, sender: str = "u1", **changes: Any) -> dict[str, Any]:
    return {
        "id": message_id, "body": f"m{message_id}", "created_at": "2026-12-22T15:00:00",
        "sender": {"id": sender, "username": None},
    } | changes


def category_json(category_id: int = 1, **changes: Any) -> dict[str, Any]:
    return {
        "id": category_id, "name": f"K{category_id}", "parent_id": None, "listing_count": 0, "filter_ids": [5],
        "inherited_filter_ids": [], "selectable": True,
    } | changes


def filter_json(filter_id: int = 5, **changes: Any) -> dict[str, Any]:
    return {
        "id": filter_id, "name": "Stan", "definition": {"type": "select", "options": ["nowy", "używany"]},
        "category_ids": [1], "listing_count": 3,
    } | changes


STATS = {
    "users": {"uncreated_account": 1, "unverified": 2, "verified": 3, "admin": 4}, "banned_users": 5,
    "open_reports": 4, "listings": {"pending": 6, "processing": 7, "accepted": 8, "rejected": 9},
}


def page(*items: Any, next_offset: int | None = None) -> Reply:
    return ok({"items": list(items), "next_offset": next_offset})
