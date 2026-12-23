"""Public pictures: downloaded without the session token, scaled down while decoding, cached in memory."""

from __future__ import annotations

import asyncio
import weakref
from collections import OrderedDict
from dataclasses import dataclass

import httpx
from PyQt5.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QObject, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QImage, QImageReader, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import QWidget

from ...core.transport import make_http_client
from .. import theme
from ..tasks import run_to_completion
from .basic import Spinner

CACHE_BYTES = 200 * 1024 * 1024
PARALLEL_DOWNLOADS = 6


@dataclass(frozen=True)
class ImageKey:
    url: str
    # The longer side of the decoded picture is at most this long.
    max_pixels: int


def decode_image(data: bytes, max_pixels: int) -> QImage | None:
    """Runs in a worker thread, where `QImage` is allowed and `QPixmap` is not."""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    size, box = reader.size(), QSize(max_pixels, max_pixels)
    if size.isValid() and (size.width() > max_pixels or size.height() > max_pixels):
        reader.setScaledSize(size.scaled(box, Qt.KeepAspectRatio))
    image = reader.read()
    return None if image.isNull() else image


class ImageLoader(QObject):
    # A picture is ready or has failed.
    finished = pyqtSignal(object)

    _shared: ImageLoader | None = None

    def __init__(self, client: httpx.AsyncClient | None = None, cache_bytes: int = CACHE_BYTES) -> None:
        super().__init__()
        # A separate client: it never sees the session token.
        self._client = client or make_http_client()
        self._limit = asyncio.Semaphore(PARALLEL_DOWNLOADS)
        # Pictures with their sizes in bytes, the least recently used first.
        self._cache: OrderedDict[ImageKey, tuple[QPixmap, int]] = OrderedDict()
        self._cache_limit = cache_bytes
        self._cache_size = 0
        self._tasks: dict[ImageKey, asyncio.Task[None]] = {}
        self._users: dict[ImageKey, int] = {}

    @classmethod
    def shared(cls) -> ImageLoader:
        if cls._shared is None:
            cls._shared = ImageLoader()
        return cls._shared

    @classmethod
    def use(cls, loader: ImageLoader | None) -> None:
        cls._shared = loader

    def cached(self, key: ImageKey) -> QPixmap | None:
        if key not in self._cache:
            return None
        self._cache.move_to_end(key)
        return self._cache[key][0]

    def request(self, key: ImageKey) -> None:
        """Every request must be followed by `release`."""
        self._users[key] = self._users.get(key, 0) + 1
        if key not in self._tasks:
            self._tasks[key] = run_to_completion(self._load(key))

    def release(self, key: ImageKey) -> None:
        """Cancels the download when nobody waits for it any more."""
        users = self._users.get(key, 0) - 1
        if users > 0:
            self._users[key] = users
            return
        self._users.pop(key, None)
        if task := self._tasks.pop(key, None):
            task.cancel()

    async def close(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        await self._client.aclose()

    async def _load(self, key: ImageKey) -> None:
        image = None
        try:
            async with self._limit:
                response = await self._client.get(key.url)
                if response.status_code == 200:
                    image = await asyncio.to_thread(decode_image, response.content, key.max_pixels)
        except (httpx.HTTPError, httpx.InvalidURL):
            pass
        self._tasks.pop(key, None)
        if image is not None:
            self._store(key, QPixmap.fromImage(image), image.sizeInBytes())
        self.finished.emit(key)

    def _store(self, key: ImageKey, pixmap: QPixmap, size: int) -> None:
        if key in self._cache:
            return
        self._cache[key] = (pixmap, size)
        self._cache_size += size
        while self._cache_size > self._cache_limit and len(self._cache) > 1:
            _, (_, freed) = self._cache.popitem(last=False)
            self._cache_size -= freed


class _Ticket:
    """The request of one widget. Outlives the widget, so that it can be released after it is destroyed."""

    def __init__(self) -> None:
        self._held: tuple[ImageLoader, ImageKey] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def take(self, loader: ImageLoader, key: ImageKey) -> None:
        self.give_back()
        self._held = (loader, key)
        self._loop = asyncio.get_running_loop()
        loader.request(key)

    def give_back(self) -> None:
        if self._held is not None:
            (loader, key), self._held = self._held, None
            loader.release(key)

    def widget_destroyed(self) -> None:
        """Called by the garbage collector, possibly in a thread that is decoding a picture."""
        if self._held is not None and self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self.give_back)


class RemoteImage(QWidget):
    """States: loading, no picture, an error and the picture itself."""

    def __init__(
        self, max_pixels: int = 2000, cover: bool = False, radius: float = 0, placeholder: str = "image-outline",
        icon_size: int = 32,
    ) -> None:
        super().__init__()
        self._max_pixels, self._cover, self._radius = max_pixels, cover, radius
        self._placeholder, self._icon_size = placeholder, icon_size
        self._url: str | None = None
        self._key: ImageKey | None = None
        self._pixmap: QPixmap | None = None
        self._has_failed = False
        self._spinner = Spinner(min(20, icon_size), self)
        self._spinner.hide()
        self._ticket = _Ticket()
        self._loader = ImageLoader.shared()
        self._loader.finished.connect(self._finished)
        # Not the `destroyed` signal: its Python slot may already be collected when Qt calls it.
        weakref.finalize(self, self._ticket.widget_destroyed).atexit = False
        theme.theme.changed.connect(self.update)

    @property
    def state(self) -> str:
        if self._pixmap is not None:
            return "picture"
        if self._url is None:
            return "none"
        return "error" if self._has_failed else "loading"

    def set_url(self, url: str | None) -> None:
        if url == self._url and self._url is not None:
            return
        self._ticket.give_back()
        self._url, self._pixmap, self._has_failed = url, None, False
        self._key = ImageKey(url, self._max_pixels) if url else None
        if self._key is not None:
            self._pixmap = self._loader.cached(self._key)
            if self._pixmap is None:
                self._ticket.take(self._loader, self._key)
        self._update()

    def _finished(self, key: ImageKey) -> None:
        if key != self._key or self._pixmap is not None:
            return
        self._pixmap = self._loader.cached(key)
        self._has_failed = self._pixmap is None
        self._ticket.give_back()
        self._update()

    def _update(self) -> None:
        self._spinner.setVisible(self.state == "loading")
        self.update()

    def resizeEvent(self, event: QEvent) -> None:
        self._spinner.move((self.width() - self._spinner.width()) // 2, (self.height() - self._spinner.height()) // 2)

    def paintEvent(self, event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        area = QRectF(self.rect())
        if self._radius:
            path = QPainterPath()
            path.addRoundedRect(area, self._radius, self._radius)
            painter.setClipPath(path)
        painter.fillRect(self.rect(), theme.soft_background())
        if self._pixmap is not None:
            mode = Qt.KeepAspectRatioByExpanding if self._cover else Qt.KeepAspectRatio
            size = self._pixmap.size().scaled(self.size(), mode)
            target = QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2, size.width(), size.height())
            painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
        elif self.state != "loading":
            side = self._icon_size
            icon = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
            theme.paint_icon(painter, icon, "image-broken-variant" if self._has_failed else self._placeholder, "muted")


class Avatar(RemoteImage):
    def __init__(self, size: int) -> None:
        super().__init__(size * 2, cover=True, radius=size / 2, placeholder="account", icon_size=round(size * 0.6))
        self.setFixedSize(size, size)
