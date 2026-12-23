"""Windows, their menus and what is remembered about them between runs."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import simplejson
from PyQt5.QtCore import QByteArray, QEvent, QObject, QSettings, Qt, QTimer
from PyQt5.QtGui import QCloseEvent
from PyQt5.QtWidgets import QAction, QApplication, QDialog, QMainWindow, QWidget

from ..core.app_model import AppModel, RestoreFailed, Restoring, SignedIn, SignedOut
from ..core.router import Route, Router, Section, decode_route, encode_route
from .components.basic import Button
from .components.feedback import EmptyState, LoadingState, ToastStack
from .components.layout import column
from .panel import PanelView
from .screens.login import LoginScreen
from .tasks import Lifetime

TITLE = "Listing App – panel administracyjny"
DEFAULT_SIZE = (1240, 800)
MIN_SIZE = (760, 520)


class RestoreFailedView(EmptyState):
    """The session exists, but its owner could not be loaded."""

    def __init__(self, app: AppModel, message: str) -> None:
        super().__init__("alert-outline", "Nie udało się wczytać danych", message, "Spróbuj ponownie")
        self.life = Lifetime()
        self._app = app
        self.button.clicked.connect(lambda: self.life.change(app.load_me()))
        self.logout_button = Button("Wyloguj")
        self.logout_button.clicked.connect(lambda: self.life.change(app.logout()))
        self.extra.addWidget(self.logout_button, 0, Qt.AlignHCenter)
        self.life.watch(app, self._show)

    def _show(self) -> None:
        for button in (self.button, self.logout_button):
            button.setEnabled(not self._app.is_logging_out)


class MainWindow(QMainWindow):
    def __init__(self, app: AppModel, manager: WindowManager, route: Route | None = None) -> None:
        super().__init__()
        self._app, self._manager = app, manager
        self.router = Router(route)
        self.life = Lifetime()
        self._phase: object = None
        self._seen_logout = app.logout_count
        self.content: QWidget | None = None
        self.setWindowTitle(TITLE)
        self.setMinimumSize(*MIN_SIZE)
        self.setAttribute(Qt.WA_DeleteOnClose)
        central = QWidget()
        self._layout = column(central, 0)
        self.setCentralWidget(central)
        self.toasts = ToastStack(app, central)
        self._make_menu()
        self.life.watch(app, self._app_changed)
        self.life.watch(self.router, self._router_changed)
        self._app_changed()

    @property
    def panel(self) -> PanelView | None:
        return self.content if isinstance(self.content, PanelView) else None

    def _make_menu(self) -> None:
        file_menu = self.menuBar().addMenu("Plik")
        self._add_action(file_menu, "Nowe okno", "Ctrl+N", self._manager.open_window)
        self._add_action(file_menu, "Zamknij okno", "Ctrl+W", self.close)
        menu = self.menuBar().addMenu("Nawigacja")
        router = self.router
        self.back_action = self._add_action(menu, "Wstecz", "Ctrl+[", router.go_back)
        self.forward_action = self._add_action(menu, "Dalej", "Ctrl+]", router.go_forward)
        self.panel_actions = [self._add_action(menu, "Odśwież", "Ctrl+R", router.refresh)]
        menu.addSeparator()
        for number, section in enumerate(Section, start=1):
            self.panel_actions.append(self._add_action(
                menu, section.title, f"Ctrl+{number}", lambda section=section: router.open(section.route)
            ))
        menu.addSeparator()
        self.panel_actions += [
            self._add_action(menu, "Szukaj", "Ctrl+F", self._focus_search),
            self._add_action(menu, "Dodaj użytkownika", "Ctrl+Shift+N", self._create_user),
        ]

    def _add_action(self, menu: Any, text: str, keys: str, run: Callable[[], object]) -> QAction:
        action = menu.addAction(text)
        action.setShortcut(keys)
        # Keeps macOS from moving items to the application menu because of their names.
        action.setMenuRole(QAction.NoRole)
        action.triggered.connect(lambda: self._run(run))
        return action

    def _run(self, action: Callable[[], object]) -> None:
        # The system menu stays available under a dialog, but the screen below must not change.
        if not any(dialog.isVisible() for dialog in self.findChildren(QDialog)):
            action()

    def _focus_search(self) -> None:
        if self.panel is not None and self.panel.screen is not None:
            self.panel.screen.focus_search()

    def _create_user(self) -> None:
        if self.panel is not None:
            self.panel.create_user()

    def _app_changed(self) -> None:
        if self._app.logout_count != self._seen_logout:
            self._seen_logout = self._app.logout_count
            self.router.reset()
        if self._app.phase != self._phase:
            self._phase = self._app.phase
            self._replace_content(self._make_content())
        self.toasts.refresh()
        self._show_actions()

    def _router_changed(self) -> None:
        self._show_actions()
        self._manager.save_soon()

    def _show_actions(self) -> None:
        is_signed_in = self._app.me is not None
        self.back_action.setEnabled(is_signed_in and self.router.can_go_back)
        self.forward_action.setEnabled(is_signed_in and self.router.can_go_forward)
        for action in self.panel_actions:
            action.setEnabled(is_signed_in)

    def _make_content(self) -> QWidget:
        match self._app.phase:
            case Restoring():
                return LoadingState()
            case RestoreFailed(error=error):
                return RestoreFailedView(self._app, error.message)
            case SignedOut(message=message):
                return LoginScreen(self._app, message)
            case SignedIn(me=me):
                return PanelView(self._app, self.router, me)

    def _replace_content(self, content: QWidget) -> None:
        self._close_content()
        self.content = content
        self._layout.addWidget(content)
        self.toasts.raise_()

    def _close_content(self) -> None:
        if (old := self.content) is None:
            return
        self.content = None
        if isinstance(old, (PanelView, LoginScreen)):
            old.dispose()
        elif isinstance(old, RestoreFailedView):
            old.life.close()
        self._layout.removeWidget(old)
        old.hide()
        old.deleteLater()

    def moveEvent(self, event: QEvent) -> None:
        super().moveEvent(event)
        self._manager.save_soon()

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        self._manager.save_soon()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._manager.window_closing(self)
        self.life.close()
        self._close_content()
        super().closeEvent(event)


class WindowManager(QObject):
    """All windows share one session. Their places and routes are restored after a restart."""

    KEY = "windows"

    def __init__(self, app: AppModel, settings: QSettings) -> None:
        super().__init__()
        self._app, self._settings = app, settings
        self.windows: list[MainWindow] = []
        self._save_timer = self._make_timer(400)
        # Quitting closes windows one by one. Closed ones are forgotten only if the app is still running.
        self._forget_timer = self._make_timer(1500)

    def _make_timer(self, milliseconds: int) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(milliseconds)
        timer.timeout.connect(self._save)
        return timer

    def restore(self) -> None:
        for geometry, route in self._saved():
            window = self._make_window(route)
            if geometry:
                window.restoreGeometry(geometry)
            window.show()
        if not self.windows:
            self.open_window()

    def open_window(self) -> MainWindow:
        window = self._make_window(None)
        active = QApplication.activeWindow()
        if isinstance(active, MainWindow):
            window.move(active.pos().x() + 30, active.pos().y() + 30)
        window.show()
        return window

    def _make_window(self, route: Route | None) -> MainWindow:
        window = MainWindow(self._app, self, route)
        window.resize(*DEFAULT_SIZE)
        self.windows.append(window)
        return window

    def save_soon(self) -> None:
        if not self._forget_timer.isActive():
            self._save_timer.start()

    def window_closing(self, window: MainWindow) -> None:
        if window not in self.windows:
            return
        if not self._forget_timer.isActive():
            self._save()
        self._save_timer.stop()
        self._forget_timer.start()
        self.windows.remove(window)

    def _save(self) -> None:
        # With no windows left the app is quitting, and the last one should come back.
        if self.windows:
            self._settings.setValue(self.KEY, simplejson.dumps([
                {
                    "geometry": bytes(window.saveGeometry().toBase64()).decode("ascii"),
                    "route": encode_route(window.router.route),
                }
                for window in self.windows
            ]))

    def _saved(self) -> list[tuple[QByteArray, Route | None]]:
        """A damaged record gives a default window or the dashboard."""
        try:
            records = simplejson.loads(self._settings.value(self.KEY, "[]", type=str))
            return [
                (QByteArray.fromBase64(str(item["geometry"]).encode()), decode_route(str(item["route"])))
                for item in records[:20]
            ]
        except (ValueError, KeyError, TypeError):
            return []
