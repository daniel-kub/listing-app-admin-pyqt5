from __future__ import annotations

import ast
import json
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

import listing_admin
from listing_admin.core.config import AddressProblem, resolve_server
from listing_admin.core.errors import APIError, ErrorKind, parse_error
from listing_admin.core.filters import ListingFilter, ReportFilter, UserFilter
from listing_admin.core.formatting import format_date, format_number, format_price, parse_date, plural
from listing_admin.core.models import ListingStatus, UserState
from listing_admin.core.reports import ReportTarget
from listing_admin.core.transport import HTTPRequest, HttpxTransport, make_http_client
from support import (
    BASE_URL, Reply, coded, error_of, listing_json, ok, page, report_json, signed_in_app, user_json,
)


def parse(body: str, status: int = 409) -> APIError:
    return parse_error(status, body.encode())


# Errors

def test_text_detail():
    error = parse('{"detail": "Twoje konto zostało zbanowane"}', 403)
    assert error.message == "Twoje konto zostało zbanowane" and error.code is None


def test_coded_detail():
    error = parse('{"detail": {"code": "FILTER_IN_USE", "message": "Potwierdź.", "listing_count": 3}}')
    assert (error.code, error.message, error.listing_count) == ("FILTER_IN_USE", "Potwierdź.", 3)
    assert parse('{"detail": {"code": "X", "message": "Y"}}').listing_count is None


def test_validation_detail():
    error = parse(json.dumps({"detail": [
        {"loc": ["body", "email"], "msg": "value is not a valid email", "type": "value_error"},
        {"loc": ["body", "items", 0], "msg": "x", "type": "y"}, {"loc": ["body"], "msg": "z", "type": "w"},
    ]}), 422)
    assert error.invalid_fields == ("email",)
    assert error.message == "Serwer odrzucił dane jako nieprawidłowe."


@pytest.mark.parametrize("body", ["Internal Server Error", "", "<html>", '{"detail": 5}', '{"detail": "Traceback"}', "[]"])
def test_unreadable_body_still_gives_a_message(body):
    assert parse(body, 500).message == "Błąd serwera (500). Spróbuj ponownie za chwilę."


def test_default_messages():
    assert parse('{"detail": "Not Found"}', 404).message == "Nie znaleziono."
    assert parse("", 429).message == "Zbyt wiele prób. Spróbuj ponownie później."
    assert parse('{"detail": "Not authenticated"}', 403).message == "Serwer odrzucił żądanie (403)."
    assert APIError.network().message == "Brak połączenia z serwerem. Sprawdź sieć i spróbuj ponownie."
    assert APIError.invalid_response().message == "Serwer zwrócił nieoczekiwaną odpowiedź."


def test_not_found_is_recognised_by_code_only():
    assert not parse('{"detail": "Not Found"}', 404).is_not_found
    assert parse('{"detail": {"code": "USER_NOT_FOUND", "message": "x"}}', 404).is_not_found


# Formats

def test_dates_are_utc_without_z():
    assert abs(parse_date("2026-12-22T15:22:55.436000").timestamp() - 1_797_952_975.436) < 0.001
    warsaw = ZoneInfo("Europe/Warsaw")
    assert format_date("2026-12-22T15:22:55", warsaw) == "22 gru 2026, 16:22"
    assert format_date("2026-07-01T22:30:00", warsaw) == "2 lip 2026, 00:30"
    for strange in ("dziwna data", "2026-13-01T00:00:00", "2026-12-22", ""):
        assert format_date(strange) == strange


def test_prices_and_numbers():
    assert format_price(Decimal("1234567.5")) == "1\u00a0234\u00a0567,50\u00a0zł"
    assert format_price(Decimal(10)) == "10,00\u00a0zł"
    texts = [format_number(Decimal(text)) for text in ("2.50", "100", "-0.5", "0.0", "12345.678")]
    assert texts == ["2,5", "100", "-0,5", "0", "12\u00a0345,678"]


def test_polish_plurals():
    forms = [plural(count, "sesja", "sesje", "sesji") for count in (1, 2, 5, 12, 22, 0, 112, 104)]
    assert forms == [
        "1 sesja", "2 sesje", "5 sesji", "12 sesji", "22 sesje", "0 sesji", "112 sesji", "104 sesje",
    ]


# Requests

async def test_empty_filters_are_not_sent():
    app, server = await signed_in_app(lambda _: page())
    await app.api.users(UserFilter(query="  "))
    await app.api.users(UserFilter("a+b & ł", UserState.UNCREATED_ACCOUNT, False, 20))
    await app.api.listings(ListingFilter(status=ListingStatus.PENDING, user_id="u1", user_label="Jan"))
    await app.api.reports(ReportFilter())
    await app.api.reports(ReportFilter(status=None, target=ReportTarget.LISTING, user_id="u1", user_label="Jan"))
    first, second, *rest = server.calls[1:]
    assert first.query == {"limit": "20", "offset": "0"}
    assert second.query == {
        "q": "a+b & ł", "state": "uncreated_account", "banned": "false", "limit": "20", "offset": "20",
    }
    assert "a%2Bb%20%26%20%C5%82" in second.raw_url
    assert [call.query for call in rest] == [
        {"status": "pending", "user_id": "u1", "sort": "oldest", "limit": "20", "offset": "0"},
        {"status": "open", "sort": "oldest", "limit": "20", "offset": "0"},
        {"target_type": "listing", "user_id": "u1", "sort": "newest", "limit": "20", "offset": "0"},
    ]


def test_long_query_is_cut_to_100_characters():
    assert dict(UserFilter(query=" " + "ą" * 150).params)["q"] == "ą" * 100


async def test_listing_details_are_parsed():
    app, _ = await signed_in_app(lambda _: ok(listing_json(verification_attempts=3)))
    details = await app.api.listing("l1")
    assert details.listing.price == Decimal("10.5")
    assert details.listing.needs_manual_decision
    values = [item.value for item in details.filters]
    assert values == ["nowy", Decimal(1), True] and values[2] is True and isinstance(values[1], Decimal)
    assert [item.label for item in details.filters] == ["nowy", "1", "Tak"]
    assert [image.url for image in details.images] == ["/media/listings/a.webp", "/media/listings/b.webp"]


async def test_prices_never_pass_through_float():
    body = json.dumps(listing_json()).replace("10.5", "12345678901234567890.01")
    app, _ = await signed_in_app(lambda _: Reply(200, body))
    assert (await app.api.listing("l1")).listing.price == Decimal("12345678901234567890.01")


@pytest.mark.parametrize("changes", [
    {"name": None}, {"price": "10"}, {"price": True}, {"status": "nowy"}, {"author": []}, {"images": None},
    {"verification_attempts": 1.5},
])
async def test_missing_or_mistyped_field_is_an_invalid_response(changes):
    app, _ = await signed_in_app(lambda _: ok(listing_json(**changes)))
    assert (await error_of(app.api.listing("l1"))).kind is ErrorKind.INVALID_RESPONSE


async def test_other_shapes_are_parsed():
    app, _ = await signed_in_app(lambda call: page(report_json()) if "reports" in call.path else ok(user_json()))
    [report] = (await app.api.reports(ReportFilter())).items
    assert report.listing.id is None and report.title == "u1@example.com"
    details = await app.api.user("u1")
    assert details.user.display_name == "Jan Nowak" and details.oauth_accounts[0].provider_label == "Google"


async def test_catalog_failure_is_a_single_error():
    app, _ = await signed_in_app(lambda _: Reply(500))
    assert (await error_of(app.api.catalog())).status == 500


async def test_empty_body_of_204_is_not_parsed():
    app, _ = await signed_in_app(lambda _: Reply(204))
    await app.api.ban("u1")


async def test_identifiers_are_single_path_segments():
    app, server = await signed_in_app(lambda _: ok(user_json()))
    await app.api.user("a/../b?x")
    await app.api.user("..")
    assert server.calls[1].raw_url == f"{BASE_URL}/api/admin/users/a%2F%2E%2E%2Fb%3Fx"
    assert server.calls[2].raw_url == f"{BASE_URL}/api/admin/users/%2E%2E"


async def test_media_paths_cannot_leave_the_server():
    app, _ = await signed_in_app(lambda _: Reply(204))
    assert app.media_url("/media/listings/a.webp") == f"{BASE_URL}/media/listings/a.webp"
    for path in ("https://evil.test/a.webp", "//evil.test/a.webp", "media/a.webp", "", None):
        assert app.media_url(path) is None


# Server address

def test_backend_address():
    assert resolve_server(None, "") == "http://localhost:8000"
    assert resolve_server(" ", " https://b.pl ") == "https://b.pl"
    assert resolve_server("https://a.pl//", "https://b.pl") == "https://a.pl"
    assert resolve_server("https://a.pl:8443/api/", None) == "https://a.pl:8443/api"
    for invalid in (
        "ftp://a.pl", "a.pl", "https://", "https://a.pl?x=1", "https://a.pl#x", "https://u:p@a.pl", "https://a b.pl",
        "https://a.pl:port",
    ):
        assert resolve_server(invalid, None) is AddressProblem.INVALID, invalid


def test_plain_http_only_in_the_local_network():
    for local in (
        "localhost:8000", "127.0.0.1", "[::1]:8000", "10.1.2.3", "172.16.0.1", "192.168.1.5", "[fd00::1]", "serwer",
        "mac.local",
    ):
        assert resolve_server(f"http://{local}", None) == f"http://{local}"
    for public in ("example.com", "8.8.8.8", "172.32.0.1", "[2001:db8::1]", "local.example.com", "134744072", "0x8080808"):
        assert resolve_server(f"http://{public}", None) is AddressProblem.INSECURE, public


# The real transport

async def test_transport_ignores_redirects_and_cookies():
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://evil.test/", "Set-Cookie": "a=b; Path=/"})

    client = make_http_client()
    client._transport = httpx.MockTransport(handle)
    client._mounts = {}
    transport = HttpxTransport(client)
    for _ in range(2):
        response = await transport.send(HTTPRequest("GET", "http://localhost/x%2Fy?q=a%2Bb"))
        assert response.status == 302
    assert [str(request.url) for request in seen] == ["http://localhost/x%2Fy?q=a%2Bb"] * 2
    assert "cookie" not in seen[1].headers
    await transport.close()


async def test_transport_reports_network_errors():
    error = await error_of(HttpxTransport().send(HTTPRequest("GET", "http://127.0.0.1:1/")))
    assert error.kind is ErrorKind.NETWORK


async def test_coded_errors_reach_the_caller():
    app, _ = await signed_in_app(lambda _: coded(404, "USER_NOT_FOUND"))
    assert (await error_of(app.api.user("u1"))).is_not_found


# Rules of the code itself

SOURCES = sorted(Path(listing_admin.__file__).parent.rglob("*.py"))


def test_core_does_not_import_qt():
    for path in SOURCES:
        if path.parent.name != "core":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            )
            for name in names:
                assert not name.startswith(("PyQt5", "qasync", "qtawesome", "qtpy", "listing_admin.ui", "ui")), path


def test_nothing_runs_a_nested_event_loop():
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text())):
            assert not (isinstance(node, ast.Attribute) and node.attr in ("exec", "exec_")), f"{path}:{node.lineno}"
