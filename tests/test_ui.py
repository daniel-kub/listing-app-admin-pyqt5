"""Every screen on a stand-in server: data, no data, errors, literal text and quick switching."""

from __future__ import annotations

import asyncio
import gc
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import httpx
import pytest
import qasync
from PyQt5.QtCore import QBuffer, QEvent, QIODevice, QSettings, Qt
from PyQt5.QtGui import QImage
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLabel, QWidget

from demo import Demo
from listing_admin.core.api_client import APIClient
from listing_admin.core.app_model import AppModel
from listing_admin.core.filters import ListingFilter, ReportFilter, UserFilter
from listing_admin.core.models import ListingStatus, UserState
from listing_admin.core.refresh_lock import RefreshLock
from listing_admin.core.reports import ReportStatus
from listing_admin.core.router import (
    CategoriesRoute, DashboardRoute, FiltersRoute, ListingRoute, ListingsRoute, ReportRoute, ReportsRoute, Route,
    UserRoute, UsersRoute, encode_route,
)
from listing_admin.core.token_store import InMemoryTokenStore
from listing_admin.core.user_actions import UserAction
from listing_admin.ui import theme
from listing_admin.ui.components.basic import Button, ElidedLabel, LinkButton, TextBlock
from listing_admin.ui.components.feedback import ResourceView
from listing_admin.ui.components.forms import Dialog
from listing_admin.ui.components.gallery import Lightbox
from listing_admin.ui.components.remote_image import ImageKey, ImageLoader, RemoteImage
from listing_admin.ui.main_window import MainWindow, RestoreFailedView, WindowManager
from listing_admin.ui.screens.categories import CategoryFormDialog
from listing_admin.ui.screens.create_user import CreateUserDialog
from listing_admin.ui.screens.filters import FilterFormDialog
from listing_admin.ui.screens.login import LoginScreen
from listing_admin.ui.tasks import finish_running
from support import (
    BASE_URL, ME, FakeServer, Reply, coded, listing_json, ok, person_json, report_json, signed_in_app, token_json,
    user_json, wait_until,
)

HTML = "<b>x</b> & <img src='http://evil.test/a.png'>"
LISTS = [UsersRoute(), ListingsRoute(), ReportsRoute(ReportFilter(status=None)), CategoriesRoute(), FiltersRoute()]
DETAILS = [UserRoute("u1"), ListingRoute("l1"), ReportRoute("r1"), ReportRoute("r2"), ReportRoute("r3")]
ALL = [DashboardRoute(), *LISTS, *DETAILS]
EMPTY_TITLES = {
    UsersRoute: "Brak użytkowników", ListingsRoute: "Brak ogłoszeń", ReportsRoute: "Brak zgłoszeń",
    CategoriesRoute: "Brak kategorii", FiltersRoute: "Brak filtrów",
}
Test = Callable[["UI"], Awaitable[None]]


def make_image(width: int, height: int, format: str = "webp") -> bytes:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(Qt.red)
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, format)
    return bytes(buffer.data())


class UI:
    """One window on a stand-in server."""

    def __init__(self, app: AppModel, server: FakeServer, demo: Demo, settings: QSettings) -> None:
        self.app, self.server, self.demo = app, server, demo
        self.manager = WindowManager(app, settings)
        self.window = self.manager.open_window()
        self.image_requests: list[httpx.Request] = []

    @property
    def screen(self) -> Any:
        assert self.window.panel is not None
        return self.window.panel.screen

    async def open(self, route: Route) -> Any:
        self.window.router.open(route)
        await self.settle()
        return self.screen

    async def settle(self) -> None:
        """Waits until nothing is being loaded or saved."""
        for _ in range(3):
            await finish_running(5)
            await asyncio.sleep(0.01)
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def dialog(self, kind: type = Dialog) -> Any:
        found = [item for item in QApplication.topLevelWidgets() if isinstance(item, kind) and item.isVisible()]
        assert len(found) == 1, found
        return found[0]


@pytest.fixture
def run_ui(qapp: QApplication, tmp_path: Any) -> Iterator[Callable[..., None]]:
    qapp.setQuitOnLastWindowClosed(False)  # closing a window must not stop the test
    loop = qasync.QEventLoop(qapp)
    problems: list[Any] = []
    loop.set_exception_handler(lambda _, context: problems.append(context.get("exception") or context))
    picture = make_image(60, 40)

    def run(test: Test, handler: Demo | None = None, app: AppModel | None = None) -> None:
        async def main() -> None:
            demo = handler or Demo()
            model, server = (app, None) if app else await signed_in_app(demo)
            requests: list[httpx.Request] = []

            def answer(request: httpx.Request) -> httpx.Response:
                requests.append(request)
                return httpx.Response(200, content=picture)

            ImageLoader.use(ImageLoader(httpx.AsyncClient(transport=httpx.MockTransport(answer))))
            ui = UI(model, server, demo, QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))
            ui.image_requests = requests
            await ui.settle()
            try:
                await test(ui)
                await ui.settle()
            finally:
                for window in list(ui.manager.windows):
                    window.close()
                await ui.settle()
                await ImageLoader.shared().close()

        asyncio.set_event_loop(loop)
        loop.run_until_complete(asyncio.wait_for(main(), 30))
        assert not problems, problems

    yield run
    ImageLoader.use(None)
    loop.close()
    asyncio.set_event_loop(None)


def texts(root: QWidget) -> list[str]:
    """Everything the visible widgets show."""
    result: list[str] = []
    for widget in root.findChildren(QWidget):
        if not widget.isVisibleTo(root):
            continue
        if isinstance(widget, (QLabel, ElidedLabel, TextBlock)):
            result.append(widget.text())
        elif isinstance(widget, LinkButton):
            result.append(widget.title())
        elif isinstance(widget, Button):
            result.append(widget.text().replace("&&", "&"))
    return result


# Every screen

@pytest.mark.parametrize("route", ALL, ids=encode_route)
def test_screen_with_data(run_ui: Any, route: Route) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(route)
        assert screen.view.state == "content"
        assert not screen.view.banner.isVisibleTo(screen)
        assert screen.title
        assert ui.window.panel.title.text() == screen.title

    run_ui(test)


@pytest.mark.parametrize("route", LISTS, ids=encode_route)
def test_empty_screen(run_ui: Any, route: Route) -> None:
    async def test(ui: UI) -> None:
        ui.demo.is_empty = True
        screen = await ui.open(route)
        assert screen.view.state == "content"
        assert EMPTY_TITLES[type(route)] in texts(screen)

    run_ui(test)


@pytest.mark.parametrize("route", [*LISTS, *DETAILS], ids=encode_route)
def test_failed_load_and_retry(run_ui: Any, route: Route) -> None:
    async def test(ui: UI) -> None:
        ui.demo.error = coded(500, "X", HTML)
        screen = await ui.open(route)
        assert screen.view.message == ("Nie udało się wczytać danych", HTML)
        ui.demo.error = None
        screen.view._message.button.click()
        await ui.settle()
        assert screen.view.state == "content"

        # With data on screen an error is only a banner.
        ui.demo.error = coded(500, "X", HTML)
        ui.window.router.refresh()
        await ui.settle()
        assert screen.view.state == "content"
        assert screen.view.banner.text() == f"Nie udało się odświeżyć danych. {HTML}"

    run_ui(test)


@pytest.mark.parametrize(("route", "text"), [
    (UserRoute("nobody"), "To konto nie istnieje albo zostało usunięte."),
    (ListingRoute("nothing"), "To ogłoszenie nie istnieje albo zostało usunięte."),
    (ReportRoute("nothing"), "To zgłoszenie nie istnieje."),
])
def test_missing_item(run_ui: Any, route: Route, text: str) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(route)
        assert screen.view.message == ("Nie znaleziono", text)
        screen.view._message.button.click()
        await ui.settle()
        assert ui.window.router.route == route.section.route

    run_ui(test)


def test_data_is_never_html(run_ui: Any) -> None:
    demo = Demo()
    person = person_json("u1", username=HTML)
    demo.users = {"u1": user_json("u1", username=HTML, first_name=HTML, last_name="")}
    demo.listings = {"l1": listing_json("l1", name=HTML, description=HTML, author=person, category_name=HTML)}
    demo.reports = {"r1": report_json("r1", description=HTML, reported_user=person, listing={"id": "l1", "name": HTML})}
    demo.categories[0]["name"] = HTML
    demo.filters[0]["name"] = HTML
    message = {"id": 1, "body": HTML, "created_at": "2026-12-22T15:00:00", "sender": {"id": "u1", "username": HTML}}
    demo.replies[("GET", "/api/admin/reports/r1/messages")] = ok({"items": [message], "has_more": False})

    async def test(ui: UI) -> None:
        for route in (*LISTS, UserRoute("u1"), ListingRoute("l1"), ReportRoute("r1")):
            screen = await ui.open(route)
            if isinstance(route, CategoriesRoute):
                screen.tree.select(1)
                await ui.settle()
            assert any(HTML in text for text in texts(screen)), route
            for label in ui.window.findChildren(QLabel):
                assert label.textFormat() == Qt.PlainText
            for widget in ui.window.findChildren(QWidget):
                assert "<b>" not in widget.toolTip() and "<img" not in widget.toolTip()
        assert screen.description.toPlainText() == HTML
        assert screen.messages.rows[0].toPlainText() == HTML
        ui.app.notify(HTML)
        assert ui.window.toasts.texts() == [HTML]
        assert HTML in texts(ui.window.toasts)

    run_ui(test, demo)


def test_switching_screens_while_loading(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        for step in range(3):
            for route in ALL:
                ui.window.router.open(route)
                for _ in range(step):
                    await asyncio.sleep(0)
            ui.window.router.go_back()
            ui.app.data_changed()
            ui.window.router.refresh()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()
        await ui.settle()
        ui.app.data_changed()
        theme.theme.changed.emit()
        await ui.settle()
        assert ui.screen.view.state == "content"

    run_ui(test)


# Refreshing

def test_note_survives_refresh_and_resizing(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        ui.window.resize(1240, 800)
        for route, find in (
            (ListingRoute("l1"), lambda screen: screen.decision.note.editor),
            (ReportRoute("r1"), lambda screen: screen.status.note.editor),
            (ReportRoute("r2"), lambda screen: screen.listing.decision.note.editor),
        ):
            screen = await ui.open(route)
            editor = find(screen)
            editor.setFocus()
            QTest.keyClicks(editor, "Moja notatka")
            cursor = editor.textCursor()
            cursor.setPosition(4)
            editor.setTextCursor(cursor)
            for width in (760, 1240):
                ui.window.resize(width, 700)
                ui.window.router.refresh()
                ui.app.data_changed()
                await ui.settle()
            assert find(screen) is editor
            assert editor.toPlainText() == "Moja notatka"
            assert editor.textCursor().position() == 4
            assert ui.window.focusWidget() is editor

    run_ui(test)


def test_table_keeps_selection_scroll_and_focus(run_ui: Any) -> None:
    demo = Demo()
    demo.users = {f"u{number}": user_json(f"u{number}", first_name=f"Osoba{number}") for number in range(20)}

    async def test(ui: UI) -> None:
        ui.window.resize(1000, 520)
        table = (await ui.open(UsersRoute())).table
        table.selectRow(10)
        table.setFocus()
        table.verticalScrollBar().setValue(123)
        cell = table.cellWidget(10, 0)
        demo.users["new"] = user_json("new", first_name="Nowa")
        demo.users = {"new": demo.users["new"], **demo.users}
        demo.users["u10"]["first_name"] = "Zmieniona"
        ui.app.data_changed()
        await ui.settle()
        assert table.selected_item().id == "u10"
        assert table.selected_item().first_name == "Zmieniona"
        assert table.verticalScrollBar().value() == 123
        assert table.cellWidget(10, 0) is cell
        assert ui.window.focusWidget() is table

    run_ui(test, demo)


def test_listing_details_do_not_change_by_themselves(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        path = "/api/admin/listings/l1"
        await ui.open(ListingRoute("l1"))
        ui.app.data_changed()
        await ui.settle()
        assert len(ui.server.find("GET", path)) == 1
        ui.window.router.refresh()
        await ui.settle()
        assert len(ui.server.find("GET", path)) == 2

    run_ui(test)


# Lists

def test_filters_open_new_routes(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(ListingsRoute(ListingFilter(offset=20, user_id="u1", user_label="Jan")))
        router = ui.window.router
        assert "Autor: Jan" in texts(screen)
        screen.tabs._group.button(1).click()
        assert router.route == ListingsRoute(ListingFilter(status=ListingStatus.PENDING, user_id="u1", user_label="Jan"))
        assert ui.screen is screen
        screen.author.click()
        assert router.route == ListingsRoute(ListingFilter(status=ListingStatus.PENDING))
        router.go_back()
        router.go_back()
        assert router.route.filter.offset == 20
        await ui.settle()

    run_ui(test)


def test_search_waits_and_replaces_the_route(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(UsersRoute())
        router, field = ui.window.router, screen.search
        QTest.keyClicks(field, "jan")
        assert router.route == UsersRoute()
        await wait_until(lambda: router.route == UsersRoute(UserFilter(query="jan")))
        QTest.keyClicks(field, "ek")
        QTest.keyClick(field, Qt.Key_Return)
        assert router.route == UsersRoute(UserFilter(query="janek"))
        screen.state.chosen.emit(UserState.ADMIN)
        router.replace(UsersRoute(UserFilter(query="ola")))
        assert field.text() == "ola"
        router.go_back()
        assert field.text() == "janek"
        router.go_back()
        assert router.route == DashboardRoute()

    run_ui(test)


def test_paging_and_opening_rows(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(UsersRoute())
        bar = screen.pagination
        assert bar.text() == "Pozycje 1–6"
        assert not bar.previous_button.isEnabled()
        bar.next_button.click()
        await asyncio.sleep(0)
        assert not bar.next_button.isEnabled()
        await ui.settle()
        assert ui.window.router.route == UsersRoute(UserFilter(offset=20))
        assert bar.text() == "Pozycje 21–26"
        bar.previous_button.click()
        await ui.settle()
        screen.table.selectRow(1)
        QTest.keyClick(screen.table, Qt.Key_Return)
        assert ui.window.router.route == UserRoute("u2")

    run_ui(test)


def test_verify_from_the_list(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(UsersRoute())
        button = screen.table.cellWidget(0, 5).button
        button.click()
        button.click()
        await ui.settle()
        assert [call.json for call in ui.server.find("PUT", "/api/admin/users/u1/state")] == [{"state": "verified"}]
        assert len(ui.window.toasts.texts()) == 1

    run_ui(test)


# Details

def test_change_finishes_after_leaving_the_screen(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(ListingRoute("l1"))
        screen.decision.accept_button.click()
        ui.window.router.open(DashboardRoute())
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        await ui.settle()
        assert ui.server.find("PUT", "/api/admin/listings/l1/verdict")[0].json["status"] == "accepted"
        assert len(ui.app.toasts) == 1

    run_ui(test)


def test_ban_needs_a_confirmation(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(UserRoute("u2"))
        screen.buttons[UserAction.BAN].click()
        dialog = ui.dialog()
        cancel = next(button for button in dialog.findChildren(Button) if button.text() == "Anuluj")
        assert cancel.isDefault()
        cancel.click()
        await ui.settle()
        assert not ui.server.find("PUT", "/api/admin/users/u2/ban")
        screen.buttons[UserAction.BAN].click()
        ui.dialog().accept()
        await ui.settle()
        assert len(ui.server.find("PUT", "/api/admin/users/u2/ban")) == 1

    run_ui(test)


def test_own_account_shows_the_reason(run_ui: Any) -> None:
    demo = Demo()
    demo.users["me"] = user_json("me", state="admin")

    async def test(ui: UI) -> None:
        screen = await ui.open(UserRoute("me"))
        assert not screen.buttons[UserAction.BAN].isEnabled()
        assert any(hint.text() for hint in screen._reasons)

    run_ui(test, demo)


def test_deleting_a_listing_leaves_it(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        await ui.open(ListingsRoute())
        screen = await ui.open(ListingRoute("l1"))
        screen.delete_button.click()
        assert ui.dialog().findChildren(Button)[1].text() == "Usuń ogłoszenie"
        ui.dialog().accept()
        await ui.settle()
        assert ui.window.router.route == ListingsRoute()
        assert not ui.window.router.can_go_forward

    run_ui(test)


def test_older_messages_go_first(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        panel = (await ui.open(ReportRoute("r1"))).messages
        panel.older_button.click()
        await ui.settle()
        layout = panel._list
        bodies = [layout.itemAt(index).widget().findChildren(TextBlock)[-1].text() for index in range(layout.count())]
        assert bodies[:2] == ["Starsza", "Nie"]
        assert panel.older_button.isHidden()

    run_ui(test)


def test_report_status_buttons(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(ReportRoute("r1"))
        assert {"Oznacz jako rozwiązane", "Odrzuć zgłoszenie"} <= set(texts(screen.status))
        assert "Zapisz samą notatkę" not in texts(screen.status)
        QTest.keyClicks(screen.status.note.editor, "x")
        assert "Zapisz samą notatkę" in texts(screen.status)
        screen.status.buttons[ReportStatus.RESOLVED].click()
        await ui.settle()
        assert ui.server.find("PUT", "/api/admin/reports/r1/status")[0].json == {"status": "resolved", "note": "x"}

    run_ui(test)


def test_enlarged_picture(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(ListingRoute("l1"))
        screen.gallery._preview.click()
        view = ui.dialog(Lightbox)
        view.activateWindow()
        await ui.settle()
        view.set_zoom(9)
        assert view.zoom == 5
        QTest.keyClick(view, Qt.Key_Right)
        assert (view.index, view.zoom, view._position.text()) == (1, 1, "2 z 2")
        QTest.keyClick(view, Qt.Key_Escape)
        assert not view.isVisible()
        assert screen.gallery.index == 1

    run_ui(test)


# Catalog

def test_category_choice_survives_refresh(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(CategoriesRoute())
        screen.tree.expandAll()
        screen.tree.select(2)
        panel = screen.panel
        assert not panel.checklist.boxes[5].isEnabled() and panel.checklist.boxes[5].isChecked()
        panel.checklist.boxes[8].click()
        ui.demo.categories[4]["name"] = "Inna"
        ui.demo.categories.append(ui.demo.categories[4] | {"id": 9, "name": "Dodana"})
        ui.app.data_changed()
        await ui.settle()
        assert screen.panel is panel and panel.chosen == {6, 8}
        assert screen.tree.selected_id() == 2 and screen.tree._items[1].isExpanded()
        ui.demo.categories[1]["filter_ids"] = [7]
        ui.app.data_changed()
        await ui.settle()
        assert panel.chosen == {7}

    run_ui(test)


def test_data_loss_warning(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        path = "/api/admin/filters/5"
        ui.demo.replies[("PATCH", path)] = coded(409, "FILTER_IN_USE", listing_count=2)
        screen = await ui.open(FiltersRoute())
        screen.open_form(screen.catalog.value.filters[0])
        form = ui.dialog(FilterFormDialog)
        QTest.keyClicks(form.name, "X")
        form.footer.save_button.click()
        await ui.settle()
        warnings = [item for item in form.findChildren(Dialog) if item.isVisible()]
        assert "2 ogłoszenia stracą wartość filtra. Tego nie da się cofnąć." in texts(warnings[0])
        warnings[0].reject()
        await ui.settle()
        assert form.isVisible() and len(ui.server.find("PATCH", path)) == 1
        form.footer.save_button.click()
        await ui.settle()
        ui.demo.replies[("PATCH", path)] = ok(ui.demo.filters[0])
        next(item for item in form.findChildren(Dialog) if item.isVisible()).accept()
        await ui.settle()
        assert [call.query for call in ui.server.find("PATCH", path)] == [{}, {}, {"force": "true"}]
        assert not [item for item in QApplication.topLevelWidgets() if isinstance(item, Dialog) and item.isVisible()]

    run_ui(test)


def test_option_rows(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(FiltersRoute())
        screen.open_form(None)
        form = ui.dialog(FilterFormDialog)
        editor = form.options
        QTest.keyClicks(editor.rows[form.model.options[0].id].field, "a")
        editor.add_button.click()
        second = editor.rows[form.model.options[1].id]
        QTest.keyClicks(second.field, "b")
        second.up_button.click()
        assert [option.text for option in form.model.options] == ["b", "a"]
        assert editor._page.body.indexOf(second) == 0
        second.remove_button.click()
        assert [option.text for option in form.model.options] == ["a"]
        assert not editor.rows[form.model.options[0].id].remove_button.isEnabled()

    run_ui(test)


def test_new_category_form(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        ui.demo.replies[("POST", "/api/admin/categories")] = coded(409, "CATEGORY_EXISTS", HTML)
        screen = await ui.open(CategoriesRoute())
        screen.add_button.click()
        form = ui.dialog(CategoryFormDialog)
        QTest.keyClicks(form.name, "Nowa")
        QTest.keyClick(form.name, Qt.Key_Return)
        await ui.settle()
        assert form.isVisible() and form._name_field.error() == HTML
        QTest.keyClicks(form.name, "x")
        assert form._name_field.error() == ""

    run_ui(test)


def test_new_user_form(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        ui.demo.replies[("GET", "/api/user/class")] = coded(500, "X", "Awaria")
        ui.window._create_user()
        await ui.settle()
        form = ui.dialog(CreateUserDialog)
        assert "Nie udało się wczytać klas. Awaria" in texts(form)
        form.footer.save_button.click()
        await ui.settle()
        assert all(field.error() for name, field in form.fields.items() if name in form.inputs)
        assert form.height() >= form.body.totalHeightForWidth(form.width())
        for field, text in zip(form.inputs.values(), ("a@example.com", "nick.a", "Jan", "Nowak")):
            QTest.keyClicks(field, text)
        assert not any(field.error() for field in form.fields.values())
        form.footer.save_button.click()
        await asyncio.sleep(0)
        form.reject()
        assert form.isVisible()  # cannot be closed while sending
        await ui.settle()
        assert ui.window.router.route == UserRoute("u1")
        assert len(ui.server.find("POST", "/api/admin/users")) == 1

    run_ui(test)


# Session and windows

def test_logout_resets_every_window(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        second = ui.manager.open_window()
        second.router.open(FiltersRoute())
        await ui.open(UserRoute("u1"))
        ui.screen.buttons[UserAction.VERIFY].click()
        await ui.settle()
        ui.window._create_user()
        dialog = ui.dialog()
        ui.window.panel.logout_button.click()
        await ui.settle()
        assert not [item for item in QApplication.topLevelWidgets() if item is dialog and item.isVisible()]
        for window in (ui.window, second):
            assert isinstance(window.content, LoginScreen)
            assert window.router.route == DashboardRoute() and not window.router.can_go_back
            assert not window.back_action.isEnabled() and not window.panel_actions[0].isEnabled()
            assert window.toasts.texts() == []

    run_ui(test)


def signed_out_app(handler: Any, tmp_path: Any) -> tuple[AppModel, FakeServer]:
    server = FakeServer(handler)
    return AppModel(APIClient(BASE_URL, server, InMemoryTokenStore(), RefreshLock(tmp_path / "lock"))), server


def test_login(run_ui: Any, tmp_path: Any) -> None:
    demo = Demo()
    answers = [
        Reply(429, '{"detail": "Za dużo prób"}', {"Retry-After": "90"}), ok(token_json("new")),
    ]

    def handler(call: Any) -> Reply:
        if call.path == "/api/user/me":
            return ok(ME)
        return answers.pop(0) if call.path == "/api/admin/login" else demo(call)

    app, server = signed_out_app(handler, tmp_path)

    async def test(ui: UI) -> None:
        await app.start()
        await ui.settle()
        login = ui.window.content
        assert isinstance(login, LoginScreen)
        assert ui.window.focusWidget() is login.email
        QTest.keyClicks(login.email, "a@example.com")
        QTest.keyClicks(login.password, "haslo")
        QTest.keyClick(login.password, Qt.Key_Return)
        QTest.keyClick(login.password, Qt.Key_Return)
        await ui.settle()
        assert len(server.calls) == 1, (server.calls, login.model.error)
        assert login.button.text() in ("Spróbuj ponownie za 1:30", "Spróbuj ponownie za 1:29")
        assert not login.button.isEnabled()
        login.model._blocked_until = 0
        await asyncio.sleep(0.4)
        assert login.button.text() == "Zaloguj się"

    run_ui(test, app=app)


def test_restore_failed(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        ui.server.handler = lambda call: coded(500, "X", "Awaria")
        await ui.app.load_me()
        content = ui.window.content
        assert isinstance(content, RestoreFailedView)
        assert content.texts() == ("Nie udało się wczytać danych", "Awaria")
        content.logout_button.click()
        await ui.settle()
        assert isinstance(ui.window.content, LoginScreen)

    run_ui(test)


def test_windows_come_back_after_a_restart(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        await ui.open(ListingRoute("l1"))
        ui.manager.open_window().router.open(FiltersRoute())
        # Quitting closes all windows one by one.
        for window in list(ui.manager.windows):
            window.close()
        restored = WindowManager(ui.app, ui.manager._settings)
        restored.restore()
        ui.manager = restored
        assert [window.router.route for window in restored.windows] == [ListingRoute("l1"), FiltersRoute()]
        restored._settings.setValue(WindowManager.KEY, '[{"geometry": "?", "route": "{"}]')
        damaged = WindowManager(ui.app, restored._settings)
        damaged.restore()
        assert [window.router.route for window in damaged.windows] == [DashboardRoute()]
        for window in list(damaged.windows):
            window.close()

    run_ui(test)


def test_shortcuts_do_nothing_under_a_dialog(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        ui.window.panel_actions[2].trigger()
        await ui.settle()
        assert ui.window.router.route == ReportsRoute()
        ui.window._create_user()
        ui.window.panel_actions[1].trigger()
        assert ui.window.router.route == ReportsRoute()
        other = ui.manager.open_window()
        other.panel_actions[2].trigger()
        assert other.router.route == ReportsRoute()
        ui.dialog().reject()

    run_ui(test)


# Pictures

def test_pictures_are_loaded_without_the_token(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        screen = await ui.open(ListingRoute("l1"))
        await wait_until(lambda: screen.gallery._preview.image.state == "picture")
        assert ui.image_requests
        for request in ui.image_requests:
            assert str(request.url).startswith(f"{BASE_URL}/media/")
            assert "authorization" not in request.headers and "cookie" not in request.headers

    run_ui(test)


def test_pictures_are_scaled_cached_and_limited(run_ui: Any) -> None:
    async def test(ui: UI) -> None:
        answers = {"/big": make_image(400, 200), "/broken": b"nothing"}
        requests: list[str] = []

        def answer(request: httpx.Request) -> httpx.Response:
            requests.append(request.url.path)
            return httpx.Response(200, content=answers.get(request.url.path, answers["/big"]))

        client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        loader = ImageLoader(client, cache_bytes=100 * 50 * 4)
        ImageLoader.use(loader)
        image, broken = RemoteImage(100), RemoteImage(100)
        assert image.state == "none"
        image.set_url("http://x.test/big")
        broken.set_url("http://x.test/broken")
        assert image.state == "loading"
        await wait_until(lambda: image.state == "picture" and broken.state == "error")
        assert (image._pixmap.width(), image._pixmap.height()) == (100, 50)
        again = RemoteImage(100)
        again.set_url("http://x.test/big")
        assert again.state == "picture" and requests.count("/big") == 1
        again.set_url("http://x.test/other")
        await wait_until(lambda: again.state == "picture")
        assert loader.cached(ImageKey("http://x.test/big", 100)) is None
        await loader.close()

    run_ui(test)
