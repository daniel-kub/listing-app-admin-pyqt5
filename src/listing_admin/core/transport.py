"""HTTP behind a small interface, so that tests can stand in for the server."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Protocol

import httpx

from .errors import APIError

DEFAULT_TIMEOUT = 30.0


@dataclass(frozen=True)
class HTTPRequest:
    method: str
    url: str
    # Hidden from `repr`: they carry tokens and passwords.
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    body: bytes | None = field(default=None, repr=False)
    timeout: float = DEFAULT_TIMEOUT


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    body: bytes = field(default=b"", repr=False)
    # Names in lower case.
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)


class HTTPTransport(Protocol):
    async def send(self, request: HTTPRequest) -> HTTPResponse:
        """Raises `APIError` when no usable response arrives."""
        ...

    async def close(self) -> None: ...


def make_http_client() -> httpx.AsyncClient:
    """No cookies and no redirects: following one could carry the `refresh-token` header to another host."""
    return httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT,
        follow_redirects=False,
        cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
    )


class HttpxTransport:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or make_http_client()

    async def send(self, request: HTTPRequest) -> HTTPResponse:
        try:
            response = await self._client.request(
                request.method, request.url, headers=dict(request.headers), content=request.body,
                timeout=request.timeout,
            )
        except httpx.TransportError:
            raise APIError.network() from None
        except (httpx.RequestError, httpx.InvalidURL):
            raise APIError.invalid_response() from None
        return HTTPResponse(
            response.status_code, response.content,
            {name.lower(): value for name, value in response.headers.items()},
        )

    async def close(self) -> None:
        await self._client.aclose()
