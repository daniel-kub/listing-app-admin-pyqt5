"""Serialises token refreshes between running copies of the app."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from filelock import FileLock, Timeout
from platformdirs import user_data_path

_RETRY_INTERVAL = 0.05


class RefreshLock:
    """The system drops the lock when a process dies, so it can never get stuck."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @staticmethod
    def standard() -> RefreshLock:
        return RefreshLock(user_data_path("ListingAdminPyQt", appauthor=False) / "refresh.lock")

    @asynccontextmanager
    async def hold(self) -> AsyncIterator[None]:
        lock = await self._acquire()
        try:
            yield
        finally:
            if lock is not None:
                lock.release()

    async def _acquire(self) -> FileLock | None:
        """`None` when the file cannot be locked: the app still works, only this protection is lost."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # FileLock is reentrant, so sharing one object would let two holders in.
            lock = FileLock(self._path)
        except (OSError, NotImplementedError):
            return None
        while True:
            try:
                lock.acquire(blocking=False)
                return lock
            except Timeout:
                await asyncio.sleep(_RETRY_INTERVAL)
            except (OSError, NotImplementedError):
                return None
