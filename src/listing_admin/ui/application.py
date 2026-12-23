"""Starts Qt with asyncio and connects the core to the windows."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import traceback
from types import TracebackType
from typing import Any

import qasync
from PyQt5.QtCore import QLibraryInfo, QLocale, QSettings, Qt, QTranslator
from PyQt5.QtWidgets import QApplication, QMainWindow

from ..core.api_client import APIClient
from ..core.app_model import AppModel
from ..core.config import AddressProblem, bundled_url, resolve_server
from ..core.refresh_lock import RefreshLock
from ..core.token_store import KeyringTokenStore
from ..core.transport import HttpxTransport
from . import theme
from .components.feedback import EmptyState
from .components.remote_image import ImageLoader
from .main_window import DEFAULT_SIZE, MIN_SIZE, TITLE, WindowManager
from .tasks import finish_running, run_to_completion

log = logging.getLogger("listing_admin")
QUIT_TIMEOUT = 15


def _log_exception(kind: type[BaseException], trace: TracebackType | None) -> None:
    """Without the message: it could quote data or a token."""
    log.error("Unhandled %s\n%s", kind.__name__, "".join(traceback.format_tb(trace)))


def _excepthook(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    _log_exception(kind, trace)


def _loop_exception_handler(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    error = context.get("exception")
    if error is None:
        log.error("Event loop error")
    elif not isinstance(error, asyncio.CancelledError):
        _log_exception(type(error), error.__traceback__)


def install_error_handlers(loop: asyncio.AbstractEventLoop) -> None:
    # Without a hook, PyQt5 aborts the process on any exception raised in a slot.
    sys.excepthook = _excepthook
    loop.set_exception_handler(_loop_exception_handler)


def create_qt_application(arguments: list[str]) -> QApplication:
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    qt = QApplication(arguments)
    qt.setOrganizationName("Listing App")
    qt.setOrganizationDomain("listingapp.pl")
    qt.setApplicationName("admin.pyqt")
    qt.setApplicationDisplayName("Listing Admin")
    QLocale.setDefault(QLocale(QLocale.Polish, QLocale.Poland))
    translator = QTranslator(qt)
    if translator.load("qtbase_pl", QLibraryInfo.location(QLibraryInfo.TranslationsPath)):
        qt.installTranslator(translator)
    theme.install(qt)
    return qt


def _create_app_model(server: str) -> AppModel:
    client = APIClient(server, HttpxTransport(), KeyringTokenStore(server), RefreshLock.standard())
    return AppModel(client)


def _invalid_address_window(problem: AddressProblem) -> QMainWindow:
    window = QMainWindow()
    window.setWindowTitle(TITLE)
    window.setMinimumSize(*MIN_SIZE)
    window.resize(*DEFAULT_SIZE)
    window.setCentralWidget(EmptyState("server-network-off", "Nieprawidłowy adres serwera", problem.value))
    return window


def run() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    # These log full addresses at lower levels, also when someone turns on debugging.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    qt = create_qt_application(sys.argv)
    loop = qasync.QEventLoop(qt)
    asyncio.set_event_loop(loop)
    install_error_handlers(loop)

    server = resolve_server(os.environ.get("BACKEND_URL"), bundled_url())
    with loop:
        if isinstance(server, AddressProblem):
            window = _invalid_address_window(server)
            window.show()
            loop.run_forever()
            return 0
        app = _create_app_model(server)
        windows = WindowManager(app, QSettings())

        def state_changed(state: Qt.ApplicationState) -> None:
            # Lists and counters catch up when the admin returns to the app.
            if state == Qt.ApplicationActive and app.me is not None:
                app.data_changed()

        qt.applicationStateChanged.connect(state_changed)

        async def stop() -> None:
            # A decision sent just before quitting must reach the server, and new tokens must be saved.
            await ImageLoader.shared().close()
            await finish_running(QUIT_TIMEOUT)
            await app.client.close()

        def begin() -> None:
            windows.restore()
            run_to_completion(app.start())

        loop.call_soon(begin)
        loop.run_forever()
        loop.run_until_complete(stop())
    return 0
