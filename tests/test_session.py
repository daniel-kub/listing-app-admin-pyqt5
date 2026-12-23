from __future__ import annotations

import asyncio
import logging
import uuid

import keyring.backend
import keyring.errors
import pytest

from listing_admin.core.api_client import EndReason, SessionEnd
from listing_admin.core.app_model import EXPIRED_MESSAGE, AppModel, RestoreFailed, SignedIn, SignedOut
from listing_admin.core.errors import APIError, ErrorKind
from listing_admin.core.login_model import LoginModel
from listing_admin.core.token_store import (
    InMemoryTokenStore, KeyringTokenStore, SessionTokens, TokenStoreError,
)
from support import (
    LOGOUT, ME, REFRESH, STATS, UNAUTHORIZED, Call, FakeServer, Reply, coded, error_of, make_client, ok, signed_in_app,
    token_json, tokens, wait_until,
)


def rotating_server(delay: float = 0.05) -> FakeServer:
    """Accepts only the "new" token; "old-refresh" buys it."""

    async def handle(call: Call) -> Reply:
        if call.path == REFRESH:
            await asyncio.sleep(delay)
            return ok(token_json("new")) if call.headers["refresh-token"] == "old-refresh" else UNAUTHORIZED
        return ok(STATS) if call.token == "new" else UNAUTHORIZED

    return FakeServer(handle)


async def test_concurrent_401s_cause_one_refresh_and_retry_every_request():
    server, store = rotating_server(), InMemoryTokenStore(tokens("old"))
    api = AppModel(await make_client(server, store)).api
    results = await asyncio.gather(*(api.stats() for _ in range(8)))
    assert [stats.listings.rejected for stats in results] == [9] * 8
    [refresh] = server.find("POST", REFRESH)
    assert refresh.body is None and refresh.token is None
    assert len([call for call in server.find("GET", "/api/admin/stats") if call.token == "new"]) == 8
    assert store.load().refresh_token == "new-refresh"


async def test_late_401_after_refresh_reuses_the_new_token():
    async def handle(call: Call) -> Reply:
        if call.path == REFRESH:
            return ok(token_json("new"))
        if call.token == "new":
            return ok([] if call.path.endswith("class") else STATS)
        if call.path.endswith("class"):
            await asyncio.sleep(0.1)
        return UNAUTHORIZED

    server = FakeServer(handle)
    api = AppModel(await make_client(server)).api
    slow = asyncio.create_task(api.classes())
    await asyncio.sleep(0.01)
    await api.stats()
    await slow
    assert len(server.find("POST", REFRESH)) == 1


async def test_cancelling_a_request_does_not_interrupt_the_rotation():
    server, store = rotating_server(), InMemoryTokenStore(tokens("old"))
    client = await make_client(server, store)
    task = asyncio.create_task(AppModel(client).api.stats())
    await wait_until(lambda: bool(server.find("POST", REFRESH)))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_until(lambda: store.load().refresh_token == "new-refresh")
    await AppModel(client).api.stats()
    assert len(server.find("POST", REFRESH)) == 1


async def test_failed_refresh_logs_out():
    def handle(call: Call) -> Reply:
        return ok({"detail": "Sesja wygasła"}, 401) if call.path == REFRESH else UNAUTHORIZED

    store = InMemoryTokenStore(tokens("old"))
    app, server = await signed_in_app(handle, store)
    assert (await error_of(app.api.stats())).kind is ErrorKind.SESSION_ENDED
    assert store.load() is None
    assert app.phase == SignedOut(EXPIRED_MESSAGE)
    assert app.logout_count == 0
    assert len(server.find("POST", REFRESH)) == 1


async def test_network_error_during_refresh_keeps_the_session():
    def handle(call: Call) -> Reply:
        if call.path == REFRESH:
            raise APIError.network()
        return UNAUTHORIZED

    store = InMemoryTokenStore(tokens("old"))
    app, _ = await signed_in_app(handle, store)
    errors = await asyncio.gather(error_of(app.api.stats()), error_of(app.api.stats()))
    assert [error.kind for error in errors] == [ErrorKind.NETWORK] * 2
    assert store.load().access_token == "old"
    assert app.me


async def test_request_is_retried_only_once():
    server = FakeServer(lambda call: ok(token_json("new")) if call.path == REFRESH else UNAUTHORIZED)
    api = AppModel(await make_client(server)).api
    assert (await error_of(api.stats())).kind is ErrorKind.SESSION_ENDED
    assert len(server.find("GET", "/api/admin/stats")) == 2
    assert len(server.find("POST", REFRESH)) == 1


# Several running copies of the app

async def test_two_copies_of_the_app_share_one_refresh(tmp_path):
    server, store = rotating_server(), InMemoryTokenStore(tokens("old"))
    first = await make_client(server, store, tmp_path / "lock")
    second = await make_client(server, store, tmp_path / "lock")
    await asyncio.gather(AppModel(first).api.stats(), AppModel(second).api.stats())
    assert len(server.find("POST", REFRESH)) == 1


async def test_expired_pair_from_another_copy_is_refreshed_with_its_own_token():
    def handle(call: Call) -> Reply:
        if call.path == REFRESH:
            return ok(token_json("new")) if call.headers["refresh-token"] == "middle-refresh" else UNAUTHORIZED
        return ok(STATS) if call.token == "new" else UNAUTHORIZED

    session = str(uuid.uuid4())
    store = InMemoryTokenStore(tokens("old", session))
    client = await make_client(FakeServer(handle), store)
    store.save(tokens("middle", session, expires_in=-60))
    await AppModel(client).api.stats()
    assert store.load().access_token == "new"


async def test_another_login_in_the_store_is_not_touched():
    server, store = rotating_server(), InMemoryTokenStore(tokens("old"))
    client = await make_client(server, store)
    store.save(tokens("someone-else"))
    assert (await error_of(AppModel(client).api.stats())).kind is ErrorKind.SESSION_ENDED
    assert store.load().access_token == "someone-else"
    assert not server.find("POST", REFRESH)


async def test_unusable_lock_file_does_not_stop_the_refresh(tmp_path):
    (tmp_path / "file").write_text("")
    server = rotating_server()
    client = await make_client(server, lock=tmp_path / "file" / "refresh.lock")
    await AppModel(client).api.stats()


class BrokenStore(InMemoryTokenStore):
    def save(self, tokens: SessionTokens) -> None:
        raise TokenStoreError


async def test_failed_write_keeps_the_session_in_memory():
    names = iter(["first", "second"])

    def handle(call: Call) -> Reply:
        if call.path == REFRESH:
            return ok(token_json(next(names)))
        return ok(STATS) if call.token == accepted else UNAUTHORIZED

    accepted = "first"
    server = FakeServer(handle)
    api = AppModel(await make_client(server, BrokenStore(tokens("old")))).api
    await api.stats()
    accepted = "second"
    # The store still holds "old-refresh", which has already been used.
    await api.stats()
    assert [call.headers["refresh-token"] for call in server.find("POST", REFRESH)] == ["old-refresh", "first-refresh"]


# Login and logout

async def test_wrong_password_does_not_refresh():
    server = FakeServer(lambda _: ok({"detail": "Niepoprawny login lub hasło"}, 401))
    app = AppModel(await make_client(server, InMemoryTokenStore()))
    await app.start()
    login = LoginModel(app)
    await login.submit()
    assert login.error == "Podaj e-mail i hasło." and not server.calls
    login.email, login.password = "admin@example.com", "zle"
    await login.submit()
    assert login.error == "Niepoprawny login lub hasło"
    assert login.password == "zle"
    assert app.phase == SignedOut()
    assert [call.path for call in server.calls] == ["/api/admin/login"]


async def test_login_stores_tokens_and_loads_the_admin():
    server = FakeServer(lambda call: ok(token_json("fresh")) if call.path == "/api/admin/login" else ok(ME))
    store = InMemoryTokenStore()
    app = AppModel(await make_client(server, store))
    await app.start()
    login = LoginModel(app)
    login.email, login.password = " admin@example.com ", " hasło "
    await asyncio.gather(login.submit(), login.submit())  # a double click
    assert app.me.email == "admin@example.com"
    assert login.password == ""
    assert store.load().access_token == "fresh"
    [call] = server.find("POST", "/api/admin/login")
    assert call.json["email"] == "admin@example.com" and call.json["password"] == " hasło "
    assert set(call.json) == {"email", "password", "device_name", "device_type"}
    assert len(call.json["device_name"]) <= 100


@pytest.mark.parametrize(("headers", "seconds"), [({"Retry-After": "90"}, 90), ({}, 60)])
async def test_too_many_attempts_block_the_button(headers, seconds):
    server = FakeServer(lambda _: Reply(429, '{"detail": "Zbyt wiele prób."}', headers))
    login = LoginModel(AppModel(await make_client(server, InMemoryTokenStore())))
    login.email, login.password = "a@b.pl", "x"
    await login.submit()
    assert seconds - 1 <= login.seconds_blocked() <= seconds
    await login.submit()
    assert len(server.calls) == 1
    assert login.seconds_blocked(now=login._blocked_until + 1) == 0


async def test_not_admin_at_login_is_an_ordinary_form_error():
    server = FakeServer(lambda _: coded(403, "NOT_ADMIN", "To konto nie ma uprawnień administratora."))
    app = AppModel(await make_client(server, InMemoryTokenStore()))
    await app.start()
    login = LoginModel(app)
    login.email, login.password = "a@b.pl", "x"
    await login.submit()
    assert login.error == "To konto nie ma uprawnień administratora."
    assert len(server.calls) == 1


async def test_revoked_role_logs_out_and_revokes_the_token():
    store = InMemoryTokenStore(tokens("old"))
    app, server = await signed_in_app(
        lambda call: Reply(204) if call.path == LOGOUT else coded(403, "NOT_ADMIN", "Brak uprawnień."), store
    )
    app.notify("Coś")
    assert (await error_of(app.api.stats())).kind is ErrorKind.SESSION_ENDED
    assert app.phase == SignedOut("Brak uprawnień.")
    assert app.toasts == () and store.load() is None
    await wait_until(lambda: len(server.find("DELETE", LOGOUT)) == 1)
    assert server.find("DELETE", LOGOUT)[0].token == "old"


async def test_logout_clears_tokens_even_when_the_server_is_down():
    def handle(_: Call) -> Reply:
        raise APIError.network()

    store = InMemoryTokenStore(tokens("old"))
    app, _ = await signed_in_app(handle, store)
    await app.logout()
    assert store.load() is None
    assert app.phase == SignedOut() and app.logout_count == 1


async def test_logout_with_an_expired_session_is_still_a_logout():
    app, _ = await signed_in_app(lambda _: UNAUTHORIZED)
    await app.logout()
    assert app.phase == SignedOut() and app.logout_count == 1


async def test_logout_during_refresh_does_not_bring_the_session_back():
    server, store = rotating_server(), InMemoryTokenStore(tokens("old"))
    client = await make_client(server, store)
    pending = asyncio.create_task(error_of(AppModel(client).api.stats()))
    await wait_until(lambda: bool(server.find("POST", REFRESH)))
    # Ends locally right away, as if the logout request had failed.
    await client._end(client._tokens.session_id, SessionEnd(EndReason.LOGGED_OUT))
    assert (await pending).kind is ErrorKind.SESSION_ENDED
    await client.close()
    assert store.load() is None and client._tokens is None


async def test_logout_waiting_for_the_same_refresh_ends_the_session():
    server, store = rotating_server(), InMemoryTokenStore(tokens("old"))
    client = await make_client(server, store)
    pending = asyncio.create_task(AppModel(client).api.stats())
    await wait_until(lambda: bool(server.find("POST", REFRESH)))
    await client.logout()
    await asyncio.wait([pending])
    assert store.load() is None
    assert (await error_of(AppModel(client).api.stats())).kind is ErrorKind.SESSION_ENDED


async def test_late_response_does_not_end_a_newer_login():
    release = asyncio.Event()

    async def handle(call: Call) -> Reply:
        if call.path == "/api/admin/login":
            return ok(token_json("second"))
        if call.path == LOGOUT:
            return Reply(204)
        await release.wait()
        return coded(403, "NOT_ADMIN")

    app, _ = await signed_in_app(handle)
    late = asyncio.create_task(error_of(app.api.stats()))
    await asyncio.sleep(0.01)
    await app.logout()
    await app.client.login("a@b.pl", "x")
    await app.load_me()
    release.set()
    assert (await late).kind is ErrorKind.SESSION_ENDED
    assert isinstance(app.phase, SignedIn)


async def test_unreachable_server_at_start_offers_a_retry():
    is_down = True

    def handle(_: Call) -> Reply:
        if is_down:
            raise APIError.network()
        return ok(ME)

    app = AppModel(await make_client(FakeServer(handle)))
    await app.start()
    assert isinstance(app.phase, RestoreFailed)
    is_down = False
    await app.load_me()
    assert app.me


async def test_toasts_are_limited_and_dismissible():
    app, _ = await signed_in_app(lambda _: Reply(204))
    for number in range(5):
        app.notify(str(number))
    assert [toast.text for toast in app.toasts] == ["2", "3", "4"]
    app.dismiss(app.toasts[1])
    assert [toast.text for toast in app.toasts] == ["2", "4"]


# Password store

class FakeKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        self.saved: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.saved.get((service, username))

    def set_password(self, service, username, password):
        self.saved[service, username] = password

    def delete_password(self, service, username):
        if self.saved.pop((service, username), None) is None:
            raise keyring.errors.PasswordDeleteError


def test_keyring_store_round_trip(monkeypatch):
    backend = FakeKeyring()
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    store, original = KeyringTokenStore("https://a.pl"), tokens("a")
    store.clear()
    assert store.load() is None
    store.save(original)
    assert store.load() == original
    assert list(backend.saved) == [("pl.listingapp.admin.pyqt.session", "https://a.pl")]
    assert KeyringTokenStore("https://b.pl").load() is None
    store.clear()
    assert store.load() is None
    for damaged in ("{", "[]", '{"access_token": 1}'):
        backend.set_password(store.service, "https://a.pl", damaged)
        with pytest.raises(TokenStoreError):
            store.load()


def test_backend_keeping_passwords_in_files_is_refused(monkeypatch):
    backend = type("PlaintextKeyring", (FakeKeyring,), {"__module__": "keyrings.alt.file"})()
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    with pytest.raises(TokenStoreError):
        KeyringTokenStore("https://a.pl").save(tokens("a"))
    assert not backend.saved


async def test_secrets_are_not_visible_in_repr_or_logs(caplog):
    caplog.set_level(logging.DEBUG)
    app, _ = await signed_in_app(lambda call: ok(token_json("new")) if call.path == REFRESH else UNAUTHORIZED)
    await error_of(app.api.stats())
    request = app.client._request("POST", "/x", body={"password": "sekret"})
    assert "sekret" not in repr(request)
    assert "tajny" not in repr(tokens("tajny"))
    assert not any(secret in caplog.text for secret in ("old-refresh", "new-refresh", "Bearer"))
