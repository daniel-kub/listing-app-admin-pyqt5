"""Asyncio tasks and subscriptions tied to the life of a view."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

from ..core.observable import Observable

T = TypeVar("T")

# The event loop keeps only weak references to tasks.
_running: set[asyncio.Task[Any]] = set()


def run_to_completion(coroutine: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
    """Starts work that must finish even when the view that asked for it is gone."""
    task = asyncio.get_running_loop().create_task(coroutine)
    _running.add(task)
    task.add_done_callback(_finished)
    return task


def _finished(task: asyncio.Task[Any]) -> None:
    _running.discard(task)
    if not task.cancelled() and (error := task.exception()) is not None:
        task.get_loop().call_exception_handler({"message": "Task failed", "exception": error})


async def finish_running(seconds: float) -> None:
    """Waits for the work in progress, e.g. before the app quits."""
    tasks = [task for task in _running if task is not asyncio.current_task()]
    if tasks:
        await asyncio.wait(tasks, timeout=seconds)


class Lifetime:
    """Everything a view has to stop when it is closed.

    After `close` no listener and no callback can touch the view's widgets any more.
    """

    def __init__(self) -> None:
        self.is_alive = True
        self._closers: list[Callable[[], None]] = []
        self._loads: dict[str, asyncio.Task[Any]] = {}

    def watch(self, observable: Observable, listener: Callable[[], None]) -> None:
        self.on_close(observable.subscribe(listener))

    def on_close(self, closer: Callable[[], None]) -> None:
        self._closers.append(closer)

    def load(self, coroutine: Coroutine[Any, Any, Any], name: str = "") -> None:
        """Starts loading data. Cancelled by a newer load of the same name and when the view closes."""
        if not self.is_alive:
            coroutine.close()
            return
        if previous := self._loads.get(name):
            previous.cancel()
        self._loads[name] = run_to_completion(coroutine)

    def change(self, coroutine: Coroutine[Any, Any, T], then: Callable[[T], None] | None = None) -> None:
        """Starts changing data. Always runs to the end; `then` is skipped when the view is gone."""
        task = run_to_completion(coroutine)
        if then is not None:
            def finished(done: asyncio.Task[T]) -> None:
                if self.is_alive and not done.cancelled() and done.exception() is None:
                    then(done.result())

            task.add_done_callback(finished)

    def close(self) -> None:
        self.is_alive = False
        for task in self._loads.values():
            task.cancel()
        self._loads.clear()
        while self._closers:
            self._closers.pop()()
