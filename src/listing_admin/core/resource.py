"""Loaded data together with its loading and error state."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Hashable
from typing import Generic, TypeVar

from .errors import APIError
from .observable import Observable

T = TypeVar("T")


class Resource(Observable, Generic[T]):
    """Only the latest load may change the value; older responses are ignored."""

    def __init__(self) -> None:
        super().__init__()
        self.value: T | None = None
        self.error: APIError | None = None
        self.is_loading = False
        self._latest_load = 0
        self._value_key: Hashable = None

    async def load(self, operation: Callable[[], Awaitable[T]], key: Hashable = None) -> bool:
        """Returns True when this load has stored its value.

        `key` identifies what is being loaded (e.g. the filter). If a load for a new key fails, the old
        value is dropped, so results of a previous filter are never shown under the current one.
        """
        self._latest_load += 1
        load = self._latest_load
        self.is_loading = True
        self._changed()
        try:
            value = await operation()
        except APIError as error:
            if load == self._latest_load:
                self.is_loading = False
                if not error.is_silent:
                    if key != self._value_key or error.is_not_found:
                        self.value = None
                    self.error = error
                self._changed()
            return False
        except BaseException:  # cancelled, or a bug that is reported elsewhere
            if load == self._latest_load:
                self.is_loading = False
                self._changed()
            raise
        if load != self._latest_load:
            return False
        self.set(value, key)
        return True

    def set(self, value: T, key: Hashable = None) -> None:
        """Stores a value confirmed by the server and discards loads still in flight."""
        self._latest_load += 1
        self.value = value
        self._value_key = key
        self.error = None
        self.is_loading = False
        self._changed()
