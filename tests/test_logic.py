from __future__ import annotations

import asyncio

import pytest

from listing_admin.core.create_user_model import CreateUserModel, Field
from listing_admin.core.errors import APIError, ErrorKind
from listing_admin.core.filters import ListingFilter, ReportFilter, UserFilter
from listing_admin.core.listing_detail_model import ListingDetailModel
from listing_admin.core.models import ListingStatus, User, UserState, Verdict
from listing_admin.core.report_detail_model import ReportDetailModel, ReportMessagesModel
from listing_admin.core.reports import ReportStatus
from listing_admin.core.resource import Resource
from listing_admin.core.router import (
    DashboardRoute, ListingRoute, ListingsRoute, ReportsRoute, Router, UserRoute, UsersRoute, decode_route, encode_route,
)
from listing_admin.core.user_actions import UserAction, UserActionRunner, available_actions, state_actions
from support import (
    NO_PROFILE, Call, Reply, coded, listing_json, message_json, ok, report_json, signed_in_app, user_json,
)

VERDICT = "/api/admin/listings/l1/verdict"


async def listing_model(handler):
    app, server = await signed_in_app(handler)
    model = ListingDetailModel("l1", app)
    await model.reload()
    return model, app, server


# Decisions about listings

async def test_rejection_without_reason_sends_nothing():
    model, _, server = await listing_model(lambda _: ok(listing_json()))
    model.set_note("  \n ")
    await model.decide(Verdict.REJECTED)
    assert model.note_error == "Podaj powód odrzucenia."
    model.set_note("a" * 501)
    await model.decide(Verdict.ACCEPTED)
    assert model.note_error == "Notatka może mieć maks. 500 znaków."
    assert not server.find("PUT", VERDICT)


@pytest.mark.parametrize("updated_at", [
    "2026-12-22T15:22:55.436000", "2026-12-22T15:22:55", "2026-12-22T15:22:55.100000",
])
async def test_updated_at_is_sent_unchanged(updated_at):
    model, app, server = await listing_model(lambda call: ok(listing_json(
        status="rejected" if call.method == "PUT" else "pending", updated_at=updated_at
    )))
    model.set_note(" Złe zdjęcie ")
    await model.decide(Verdict.REJECTED)
    [call] = server.find("PUT", VERDICT)
    assert call.json == {"status": "rejected", "note": "Złe zdjęcie", "updated_at": updated_at}
    assert model.details.value.listing.status is ListingStatus.REJECTED
    assert model.note == ""
    assert [toast.text for toast in app.toasts] == ["Odrzucono ogłoszenie „Rower”."]
    # No fresh copy is fetched right before sending.
    assert len(server.find("GET", "/api/admin/listings/l1")) == 1


async def test_accepting_without_note_omits_it():
    model, _, server = await listing_model(lambda _: ok(listing_json()))
    await model.decide(Verdict.ACCEPTED)
    assert "note" not in server.find("PUT", VERDICT)[0].json


async def test_conflict_reloads_keeps_the_note_and_does_not_retry():
    is_changed = False

    def handle(call: Call) -> Reply:
        nonlocal is_changed
        if call.method == "PUT" and not is_changed:
            is_changed = True
            return coded(409, "LISTING_CHANGED")
        return ok(listing_json(name="Nowa", updated_at="2026-12-22T16:00:00.001000") if is_changed else listing_json())

    model, _, server = await listing_model(handle)
    model.set_note("Mój powód")
    await model.decide(Verdict.REJECTED)
    assert model.conflict_message and model.note == "Mój powód"
    assert model.details.value.listing.name == "Nowa"
    assert len(server.find("PUT", VERDICT)) == 1
    assert model.can_decide

    await model.decide(Verdict.REJECTED)
    assert server.find("PUT", VERDICT)[-1].json["updated_at"] == "2026-12-22T16:00:00.001000"
    assert model.conflict_message is None


async def test_outdated_content_cannot_be_decided_until_it_is_reloaded():
    is_down = False

    def handle(call: Call) -> Reply:
        nonlocal is_down
        if call.method == "PUT":
            is_down = True
            return coded(409, "LISTING_CHANGED")
        if is_down:
            raise APIError.network()
        return ok(listing_json())

    model, _, server = await listing_model(handle)
    await model.decide(Verdict.ACCEPTED)
    assert model.needs_reload and not model.can_decide
    assert model.details.value is not None
    await model.decide(Verdict.ACCEPTED)
    assert len(server.find("PUT", VERDICT)) == 1
    is_down = False
    await model.reload()
    assert model.can_decide


async def test_double_click_sends_one_request():
    async def handle(call: Call) -> Reply:
        await asyncio.sleep(0.02)
        return ok(listing_json()) if call.method != "DELETE" else Reply(204)

    model, _, server = await listing_model(handle)
    await asyncio.gather(model.decide(Verdict.ACCEPTED), model.decide(Verdict.ACCEPTED), model.delete())
    assert len(server.find("PUT", VERDICT)) == 1
    assert not server.find("DELETE", "/api/admin/listings/l1")


async def test_note_rejected_by_the_server_is_shown_at_the_field():
    model, _, _ = await listing_model(lambda call: ok(listing_json()) if call.method == "GET" else ok(
        {"detail": [{"loc": ["body", "note"], "msg": "x", "type": "y"}]}, 422
    ))
    await model.decide(Verdict.ACCEPTED)
    assert model.note_error == "Sprawdź treść notatki." and model.decision_error is None


async def test_missing_listing():
    is_deleted = False

    def handle(call: Call) -> Reply:
        return coded(404, "LISTING_NOT_FOUND") if is_deleted else ok(listing_json())

    model, app, _ = await listing_model(handle)
    is_deleted = True
    await model.decide(Verdict.ACCEPTED)
    assert model.details.error.is_not_found and model.details.value is None

    is_deleted = False
    await model.reload()
    is_deleted = True
    assert await model.delete()
    assert app.toasts[-1].text == "Ogłoszenie „Rower” było już usunięte."


async def test_quick_reasons_are_appended_once():
    model, _, _ = await listing_model(lambda _: ok(listing_json()))
    model.add_reason("Niewłaściwa kategoria.")
    model.set_note("Uwaga. ")
    model.add_reason("Niewłaściwa kategoria.")
    model.add_reason("Niewłaściwa kategoria.")
    assert model.note == "Uwaga. Niewłaściwa kategoria."


# Accounts

def user(user_id: str = "u1", **changes) -> User:
    return User.parse(user_json(user_id, **changes))


def test_own_account_cannot_be_banned_or_changed():
    me = user("me", state="admin")
    for action in set(UserAction) - {UserAction.LOGOUT_EVERYWHERE, UserAction.UNBAN}:
        assert action.disabled_reason(me, "me") == "Nie możesz zbanować siebie ani zmienić stanu własnego konta."
        assert action.disabled_reason(me, "other") is None
    assert UserAction.LOGOUT_EVERYWHERE.disabled_reason(me, "me") is None


async def test_blocked_action_sends_nothing():
    without_profile = user(**NO_PROFILE)
    for action in state_actions(without_profile):
        assert "profilu" in action.disabled_reason(without_profile, "me")
    assert UserAction.BAN.disabled_reason(without_profile, "me") is None

    app, server = await signed_in_app(lambda _: ok(user_json()))
    runner = UserActionRunner(app)
    assert not await runner.run(UserAction.BAN, user("me", state="admin"))
    assert not await runner.run(UserAction.VERIFY, without_profile)
    assert [call.path for call in server.calls] == ["/api/user/me"]


def test_available_actions_depend_on_the_state():
    assert available_actions(user(state="admin", is_banned=True)) == (
        UserAction.REVOKE_ADMIN, UserAction.UNBAN, UserAction.LOGOUT_EVERYWHERE,
    )
    assert state_actions(user(state="verified")) == (UserAction.UNVERIFY, UserAction.GRANT_ADMIN)


def test_dangerous_actions_name_the_person():
    person = user(state="verified")
    for action in (UserAction.BAN, UserAction.GRANT_ADMIN, UserAction.REVOKE_ADMIN, UserAction.LOGOUT_EVERYWHERE):
        assert "Jan Nowak (jan@example.com)" in action.question(person, "me").message
    for action in (UserAction.VERIFY, UserAction.UNVERIFY, UserAction.UNBAN):
        assert action.question(person, "me") is None
    assert action.question(user(**NO_PROFILE), "me") is None
    assert UserAction.BAN.question(user(**NO_PROFILE), "me").message.startswith("jan@example.com zostanie")
    assert UserAction.LOGOUT_EVERYWHERE.question(person, "u1").message.endswith("ten panel też Cię wyloguje.")


async def test_only_one_action_per_person_runs_at_a_time():
    async def handle(_: Call) -> Reply:
        await asyncio.sleep(0.01)
        return ok(user_json(state="verified"))

    app, server = await signed_in_app(handle)
    runner = UserActionRunner(app)
    results = await asyncio.gather(runner.run(UserAction.VERIFY, user()), runner.run(UserAction.VERIFY, user()))
    assert results == [True, False]
    [call] = server.find("PUT", "/api/admin/users/u1/state")
    assert call.json == {"state": "verified"}
    assert app.revision == 1 and app.toasts[0].text == "Zweryfikowano konto: Jan Nowak."


@pytest.mark.parametrize(("reply", "revision"), [(coded(409, "PROFILE_NOT_CREATED", "Brak"), 1), (Reply(500), 0)])
async def test_coded_error_refreshes_the_outdated_screen(reply, revision):
    app, _ = await signed_in_app(lambda _: reply)
    assert not await UserActionRunner(app).run(UserAction.VERIFY, user())
    assert app.revision == revision and app.toasts[0].is_error


def filled_form(app) -> CreateUserModel:
    model = CreateUserModel(app)
    values = {Field.EMAIL: " jan@example.com ", Field.USERNAME: "jan.nowak", Field.FIRST_NAME: "Jan"}
    for field, text in (values | {Field.LAST_NAME: "Nowak"}).items():
        model.set_text(field, text)
    return model


async def test_new_user_is_validated_locally():
    app, server = await signed_in_app(lambda _: ok(user_json(), 201))
    model = CreateUserModel(app)
    model.set_text(Field.EMAIL, "jan@")
    model.set_text(Field.USERNAME, "żółw")
    assert await model.submit() is None
    assert set(model.errors) == {Field.EMAIL, Field.USERNAME, Field.FIRST_NAME, Field.LAST_NAME}
    model.set_text(Field.EMAIL, "jan@a")
    assert Field.EMAIL not in model.errors
    assert not server.find("POST", "/api/admin/users")


@pytest.mark.parametrize(("status", "code", "field"), [
    (409, "EMAIL_TAKEN", Field.EMAIL), (409, "USERNAME_TAKEN", Field.USERNAME), (422, "CLASS_NOT_FOUND", Field.CLASS_ID),
])
async def test_new_user_errors_land_at_their_fields(status, code, field):
    app, _ = await signed_in_app(lambda _: coded(status, code, "Zajęte"))
    model = filled_form(app)
    assert await model.submit() is None
    assert model.errors == {field: "Zajęte"} and model.general_error is None


async def test_server_validation_is_shown_in_polish():
    detail = [{"loc": ["body", "first_name"], "msg": "too short", "type": "x"}]
    app, _ = await signed_in_app(lambda _: ok({"detail": detail}, 422))
    model = filled_form(app)
    await model.submit()
    assert model.errors == {Field.FIRST_NAME: "Podaj imię (maks. 100 znaków)."} and model.general_error is None


async def test_created_user_is_sent_without_empty_fields():
    app, server = await signed_in_app(lambda _: ok(user_json(), 201))
    assert (await filled_form(app).submit()).user.id == "u1"
    assert server.find("POST", "/api/admin/users")[0].json == {
        "email": "jan@example.com", "username": "jan.nowak", "first_name": "Jan", "last_name": "Nowak",
        "state": "verified",
    }
    assert app.toasts[0].text == "Utworzono konto. Na adres jan@example.com wysłano instrukcję ustawienia hasła."


# Resource

async def test_older_response_never_replaces_a_newer_one():
    resource: Resource[str] = Resource()

    async def slow() -> str:
        await asyncio.sleep(0.03)
        return "stara"

    async def fast() -> str:
        return "nowa"

    task = asyncio.create_task(resource.load(slow, "a"))
    await asyncio.sleep(0.01)
    await resource.load(fast, "b")
    assert not await task
    assert resource.value == "nowa" and not resource.is_loading


async def test_failure_keeps_data_only_for_the_same_key():
    resource: Resource[str] = Resource()

    async def fail(error: APIError):
        raise error

    resource.set("dane", "a")
    await resource.load(lambda: fail(APIError.network()), "a")
    assert resource.value == "dane" and resource.error.kind is ErrorKind.NETWORK
    await resource.load(lambda: fail(APIError.network()), "b")
    assert resource.value is None
    resource.set("dane", "a")
    await resource.load(lambda: fail(APIError.http(404, code="USER_NOT_FOUND")), "a")
    assert resource.value is None


async def test_cancelled_load_is_not_an_error():
    resource: Resource[None] = Resource()
    task = asyncio.create_task(resource.load(lambda: asyncio.sleep(10)))
    await asyncio.sleep(0.01)
    assert resource.is_loading
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert resource.error is None and not resource.is_loading


async def test_setting_a_value_discards_loads_in_flight():
    resource: Resource[str] = Resource()
    release = asyncio.Event()

    async def slow() -> str:
        await release.wait()
        return "stara"

    task = asyncio.create_task(resource.load(slow))
    await asyncio.sleep(0)
    resource.set("potwierdzona")
    release.set()
    await task
    assert resource.value == "potwierdzona"


# Navigation

def test_back_restores_filters_and_page():
    router = Router()
    items = ListingsRoute(ListingFilter("rower", ListingStatus.REJECTED, offset=40))
    router.open(items)
    router.open(ListingRoute("l1"))
    router.open(ListingRoute("l1"))
    router.go_back()
    assert router.route == items
    router.go_forward()
    assert router.route == ListingRoute("l1") and not router.can_go_forward
    router.return_to_list()
    assert router.route == items


def test_return_to_list_without_a_list_opens_the_default_one():
    router = Router()
    router.open(ListingRoute("l1"))
    router.return_to_list()
    assert router.route == ListingsRoute() and router.can_go_back


def test_opening_drops_forward_history_and_limits_its_length():
    router = Router()
    router.open(UsersRoute())
    router.go_back()
    router.open(ListingsRoute())
    assert not router.can_go_forward and router.can_go_back
    for number in range(150):
        router.open(UserRoute(str(number)))
    steps = 0
    while router.can_go_back:
        router.go_back()
        steps += 1
    assert steps == 99


def test_deleted_listing_leaves_history():
    router, deleted = Router(), ListingRoute("l1")
    author_listings = ListingsRoute(ListingFilter(user_id="u1"))
    for route in (deleted, UserRoute("u1"), author_listings, deleted):
        router.open(route)
    router.leave_deleted(deleted)
    assert router.route == author_listings
    visited = []
    while router.can_go_back:
        router.go_back()
        visited.append(router.route)
    assert visited == [UserRoute("u1"), DashboardRoute()]


def test_deletion_finished_on_another_screen_does_not_navigate():
    router, deleted = Router(), ListingRoute("l1")
    router.open(deleted)
    router.open(UserRoute("u1"))
    router.leave_deleted(deleted)
    assert router.route == UserRoute("u1")
    router.go_back()
    assert router.route == DashboardRoute()


@pytest.mark.parametrize("route", [
    DashboardRoute(), UsersRoute(UserFilter("jan", UserState.UNVERIFIED, True, 20)), ReportsRoute(ReportFilter(status=None)),
    ListingsRoute(ListingFilter(user_id="u1", user_label="Żółw")), ListingRoute("l1"),
])
def test_route_survives_a_restart(route):
    assert decode_route(encode_route(route)) == route


@pytest.mark.parametrize("text", [
    "", "śmieci", "[]", "{}", '{"route": "nope"}', '{"route": "user"}', '{"route": "users", "query": "", "offset": -1}',
    '{"route": "users", "query": "", "offset": 0, "state": "x"}',
])
def test_damaged_route_is_rejected(text):
    assert decode_route(text) is None


# Reports

async def test_existing_note_is_sent_again_so_it_is_not_cleared():
    app, server = await signed_in_app(lambda call: ok(report_json(
        status="open" if call.method == "PUT" else "resolved", admin_note="Stara"
    )))
    model = ReportDetailModel("r1", app)
    await model.load()
    assert model.note == "Stara" and not model.has_unsaved_note
    await model.save(ReportStatus.OPEN)
    assert server.find("PUT", "/api/admin/reports/r1/status")[0].json == {"status": "open", "note": "Stara"}
    assert app.revision == 1 and app.toasts[0].text == "Zmieniono status zgłoszenia na „Otwarte”."


async def test_refresh_keeps_the_note_being_written():
    app, _ = await signed_in_app(lambda _: ok(report_json(admin_note="Z serwera")))
    model = ReportDetailModel("r1", app)
    await model.load()
    model.set_note("Piszę…")
    await model.load()
    assert model.note == "Piszę…" and model.has_unsaved_note


async def test_too_long_note_sends_nothing():
    app, server = await signed_in_app(lambda _: ok(report_json()))
    model = ReportDetailModel("r1", app)
    await model.load()
    model.set_note("a" * 1001)
    await model.save(ReportStatus.RESOLVED)
    assert model.error == "Notatka może mieć maks. 1000 znaków."
    assert all(call.method == "GET" for call in server.calls)


async def test_older_messages_are_added_before():
    def handle(call: Call) -> Reply:
        ids = (1, 2) if "before" in call.query else (3, 4)
        return ok({"items": [message_json(item) for item in ids], "has_more": "before" not in call.query})

    app, server = await signed_in_app(handle)
    model = ReportMessagesModel("r1", app)
    for _ in range(3):
        await model.load_more()
    assert [message.id for message in model.messages] == [1, 2, 3, 4]
    queries = [call.query for call in server.find("GET", "/api/admin/reports/r1/messages")]
    assert queries == [{"limit": "50"}, {"limit": "50", "before": "3"}]
