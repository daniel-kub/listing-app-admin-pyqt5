"""Minimal change notifications, so that the core does not depend on Qt signals."""

from __future__ import annotations

from collections.abc import Callable

Listener = Callable[[], None]
Unsubscribe = Callable[[], None]


class Observable:
    """Calls every listener after a change. Listeners read the current state themselves."""

    def __init__(self) -> None:
        self._listeners: dict[object, Listener] = {}

    def subscribe(self, listener: Listener) -> Unsubscribe:
        key = object()
        self._listeners[key] = listener

        def unsubscribe() -> None:
            self._listeners.pop(key, None)

        return unsubscribe

    def _changed(self) -> None:
        for key in list(self._listeners):
            # An earlier listener may have closed the view that owns this one.
            listener = self._listeners.get(key)
            if listener is not None:
                listener()
