"""Changes of categories and filters.

When a change would erase filter values from listings, it stops and waits for `confirm`; only then
the same request is repeated with `force=true`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from itertools import count
from typing import Any

from .app_model import AppModel
from .catalog import (
    BooleanDefinition, CatalogFilter, Category, FilterDefinition, FilterKind, RangeDefinition, SelectDefinition,
)
from .errors import APIError
from .formatting import plural
from .models import JSONObject
from .observable import Observable

MAX_OPTIONS = 200
_CATEGORIES = "/api/admin/categories"
_FILTERS = "/api/admin/filters"
# These mean that someone else has changed the catalog in the meantime.
_OUTDATED_CODES = {"CATEGORY_NOT_FOUND", "FILTER_NOT_FOUND", "CATEGORY_HAS_LISTINGS", "CATEGORY_HAS_CHILDREN"}


@dataclass(frozen=True)
class CatalogChange:
    """One request. `parse` is None for endpoints answering 204."""

    method: str
    path: str
    success_message: str
    body: JSONObject | None = None
    parse: Callable[[Any], object] | None = None


def create_category(name: str, parent_id: int | None, filter_ids: list[int]) -> CatalogChange:
    parent = {} if parent_id is None else {"parent_id": parent_id}
    body = {"name": name, **parent, "filter_ids": sorted(filter_ids)}
    return CatalogChange("POST", _CATEGORIES, f"Dodano kategorię „{name}”.", body, Category.parse)


def rename_category(category_id: int, name: str) -> CatalogChange:
    message = f"Zmieniono nazwę kategorii na „{name}”."
    return CatalogChange("PATCH", f"{_CATEGORIES}/{category_id}", message, {"name": name}, Category.parse)


def set_category_filters(category_id: int, filter_ids: list[int]) -> CatalogChange:
    body = {"filter_ids": sorted(filter_ids)}
    path = f"{_CATEGORIES}/{category_id}/filters"
    return CatalogChange("PUT", path, "Zapisano filtry kategorii.", body, Category.parse)


def delete_category(category: Category) -> CatalogChange:
    return CatalogChange("DELETE", f"{_CATEGORIES}/{category.id}", f"Usunięto kategorię „{category.name}”.")


def create_filter(name: str, definition: FilterDefinition) -> CatalogChange:
    body = {"name": name, "definition": definition.to_json()}
    return CatalogChange("POST", _FILTERS, f"Dodano filtr „{name}”.", body, CatalogFilter.parse)


def update_filter(filter_id: int, name: str | None, definition: FilterDefinition | None) -> CatalogChange:
    """Only the changed parts are sent; None means unchanged."""
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if definition is not None:
        body["definition"] = definition.to_json()
    return CatalogChange("PATCH", f"{_FILTERS}/{filter_id}", "Zapisano filtr.", body, CatalogFilter.parse)


def delete_filter(item: CatalogFilter) -> CatalogChange:
    return CatalogChange("DELETE", f"{_FILTERS}/{item.id}", f"Usunięto filtr „{item.name}”.")


@dataclass(frozen=True)
class PendingChange:
    change: CatalogChange
    listing_count: int | None

    @property
    def message(self) -> str:
        if self.listing_count is None:
            listings = "Część ogłoszeń straci"
        else:
            listings = plural(self.listing_count, "ogłoszenie straci", "ogłoszenia stracą", "ogłoszeń straci")
        return f"{listings} wartość filtra. Tego nie da się cofnąć."


class Outcome(Enum):
    DONE = "done"
    NEEDS_CONFIRMATION = "needs_confirmation"
    IGNORED = "ignored"
    FAILED = "failed"


class CatalogChangeRunner(Observable):
    def __init__(self, app: AppModel) -> None:
        super().__init__()
        self.pending: PendingChange | None = None
        self.is_busy = False
        # The reason of the latest `FAILED`.
        self.error: APIError | None = None
        self._app = app

    async def submit(self, change: CatalogChange) -> Outcome:
        if self.pending is not None:
            return Outcome.IGNORED
        return await self._send(change, force=False)

    async def confirm(self) -> Outcome:
        """Repeats the change the admin has just agreed to."""
        if self.pending is None:
            return Outcome.IGNORED
        change, self.pending = self.pending.change, None
        return await self._send(change, force=True)

    def cancel(self) -> None:
        """Nothing has changed on the server yet, so nothing has to be sent."""
        self.pending = None
        self._changed()

    async def submit_or_notify(self, change: CatalogChange) -> None:
        """For changes made outside a form, where there is no field to show the error at."""
        self._notify_failure(await self.submit(change))

    async def confirm_or_notify(self) -> None:
        self._notify_failure(await self.confirm())

    def _notify_failure(self, outcome: Outcome) -> None:
        if outcome is Outcome.FAILED and self.error is not None:
            self._app.notify_error(self.error)

    async def _send(self, change: CatalogChange, force: bool) -> Outcome:
        if self.is_busy:
            return Outcome.IGNORED
        self.is_busy = True
        self.error = None
        self._changed()
        client = self._app.client
        query = [("force", "true")] if force else []
        try:
            if change.parse is None or change.body is None:
                await client.send_empty(change.method, change.path, query)
            else:
                await client.send(change.method, change.path, change.body, change.parse, query)
        except APIError as error:
            if error.code == "FILTER_IN_USE":
                self.pending = PendingChange(change, error.listing_count)
                return Outcome.NEEDS_CONFIRMATION
            self.error = error
            if error.code in _OUTDATED_CODES:
                self._app.data_changed()
            return Outcome.FAILED
        finally:
            self.is_busy = False
            self._changed()
        self._app.notify(change.success_message)
        self._app.data_changed()
        return Outcome.DONE


# Forms

INVALID_NAME = "Nazwa musi mieć od 1 do 100 znaków."


def _is_valid_name(name: str) -> bool:
    return 1 <= len(name) <= 100


class _CatalogForm(Observable):
    """What both forms share: the name and errors reported by the server."""

    def __init__(self, app: AppModel, name: str) -> None:
        super().__init__()
        self.runner = CatalogChangeRunner(app)
        self.name = name
        self.name_error: str | None = None
        self.general_error: str | None = None
        self.runner.subscribe(self._changed)

    def set_name(self, name: str) -> None:
        self.name = name
        self.name_error = None
        self._changed()

    async def confirm(self) -> bool:
        return self._finish(await self.runner.confirm())

    def _finish(self, outcome: Outcome) -> bool:
        """Returns True when the form can be closed."""
        error = self.runner.error
        if outcome is Outcome.FAILED and error is not None and not error.is_silent:
            if error.code in ("CATEGORY_EXISTS", "FILTER_EXISTS"):
                self.name_error = error.message
            elif "name" in error.invalid_fields:
                self.name_error = INVALID_NAME
            else:
                self.general_error = error.message
        self._changed()
        return outcome is Outcome.DONE


class CategoryFormModel(_CatalogForm):
    """Adding a category (at the top level or under `parent`) or changing the name of `editing`."""

    def __init__(self, app: AppModel, parent: Category | None = None, editing: Category | None = None) -> None:
        super().__init__(app, editing.name if editing else "")
        self.parent = parent
        self.editing = editing
        self.filter_ids: frozenset[int] = frozenset()

    @property
    def title(self) -> str:
        if self.editing:
            return "Zmiana nazwy kategorii"
        return "Nowa podkategoria" if self.parent else "Nowa kategoria główna"

    @property
    def inherited_filter_ids(self) -> frozenset[int]:
        return self.parent.filter_ids_for_children if self.parent else frozenset()

    def set_filters(self, filter_ids: frozenset[int]) -> None:
        self.filter_ids = filter_ids
        self._changed()

    async def submit(self) -> bool:
        """Returns True when the form can be closed."""
        name = self.name.strip()
        self.general_error = None
        if not _is_valid_name(name):
            self.name_error = INVALID_NAME
            self._changed()
            return False
        if self.editing is None:
            chosen = self.filter_ids - self.inherited_filter_ids
            change = create_category(name, self.parent.id if self.parent else None, list(chosen))
        elif name == self.editing.name:
            return True
        else:
            change = rename_category(self.editing.id, name)
        return self._finish(await self.runner.submit(change))


_option_ids = count(1)


@dataclass(frozen=True)
class Option:
    text: str = ""
    id: int = field(default_factory=lambda: next(_option_ids))


class FilterFormModel(_CatalogForm):
    """Adding or editing a filter. Fields depend on `kind`."""

    def __init__(self, app: AppModel, editing: CatalogFilter | None = None) -> None:
        super().__init__(app, editing.name if editing else "")
        self.editing = editing
        self.kind = FilterKind.SELECT
        self.options: tuple[Option, ...] = (Option(),)
        self.unit = ""
        self.min = ""
        self.max = ""
        self.definition_error: str | None = None
        if editing is None:
            return
        definition = editing.definition
        self.kind = definition.kind
        if isinstance(definition, SelectDefinition):
            self.options = tuple(Option(text) for text in definition.options) or self.options
        elif isinstance(definition, RangeDefinition):
            self.unit = definition.unit or ""
            self.min = _number_text(definition.min)
            self.max = _number_text(definition.max)

    @property
    def title(self) -> str:
        return "Edycja filtra" if self.editing else "Nowy filtr"

    @property
    def can_add_option(self) -> bool:
        return len(self.options) < MAX_OPTIONS

    def set_kind(self, kind: FilterKind) -> None:
        self.kind = kind
        self._definition_edited()

    def set_range(self, *, unit: str | None = None, min: str | None = None, max: str | None = None) -> None:
        self.unit = self.unit if unit is None else unit
        self.min = self.min if min is None else min
        self.max = self.max if max is None else max
        self._definition_edited()

    def add_option(self) -> None:
        if self.can_add_option:
            self.options = (*self.options, Option())
            self._definition_edited()

    def set_option(self, option_id: int, text: str) -> None:
        self.options = tuple(Option(text, item.id) if item.id == option_id else item for item in self.options)
        self._definition_edited()

    def remove_option(self, option_id: int) -> None:
        if len(self.options) > 1:
            self.options = tuple(item for item in self.options if item.id != option_id)
            self._definition_edited()

    def move_option(self, option_id: int, step: int) -> None:
        options = list(self.options)
        index = next((index for index, item in enumerate(options) if item.id == option_id), None)
        if index is None or not 0 <= index + step < len(options):
            return
        options[index], options[index + step] = options[index + step], options[index]
        self.options = tuple(options)
        self._definition_edited()

    def _definition_edited(self) -> None:
        self.definition_error = None
        self._changed()

    async def submit(self) -> bool:
        """Returns True when the form can be closed."""
        name = self.name.strip()
        self.general_error = None
        self.name_error = None if _is_valid_name(name) else INVALID_NAME
        definition = self._valid_definition()
        if self.name_error or definition is None:
            self._changed()
            return False
        if self.editing is None:
            change = create_filter(name, definition)
        else:
            new_name = None if name == self.editing.name else name
            new_definition = None if definition == self.editing.definition else definition
            if new_name is None and new_definition is None:
                return True
            change = update_filter(self.editing.id, new_name, new_definition)
        return self._finish(await self.runner.submit(change))

    def _valid_definition(self) -> FilterDefinition | None:
        try:
            self.definition_error = None
            if self.kind is FilterKind.SELECT:
                return self._select_definition()
            if self.kind is FilterKind.RANGE:
                return self._range_definition()
            return BooleanDefinition()
        except _InvalidDefinition as error:
            self.definition_error = error.message
            return None

    def _select_definition(self) -> SelectDefinition:
        # Rows left empty are simply skipped.
        texts = tuple(text for text in (option.text.strip() for option in self.options) if text)
        if not texts:
            raise _InvalidDefinition("Dodaj co najmniej jedną opcję.")
        if len(texts) > MAX_OPTIONS:
            raise _InvalidDefinition(f"Filtr może mieć maks. {MAX_OPTIONS} opcji.")
        seen: set[str] = set()
        for text in texts:
            if not _is_valid_name(text):
                raise _InvalidDefinition(f"Opcja może mieć maks. 100 znaków: „{text[:30]}…”.")
        for text in texts:
            if text in seen:
                raise _InvalidDefinition(f"Opcja „{text}” się powtarza.")
            seen.add(text)
        return SelectDefinition(texts)

    def _range_definition(self) -> RangeDefinition:
        unit = self.unit.strip()
        if len(unit) > 20:
            raise _InvalidDefinition("Jednostka może mieć maks. 20 znaków.")
        low, high = _parse_number(self.min), _parse_number(self.max)
        if low is not None and high is not None and low > high:
            raise _InvalidDefinition("Minimum nie może być większe niż maksimum.")
        return RangeDefinition(unit or None, low, high)


class _InvalidDefinition(Exception):
    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message


def _parse_number(text: str) -> Decimal | None:
    """None for an empty field. Accepts a decimal comma."""
    text = text.strip().replace(",", ".")
    if not text:
        return None
    if not re.fullmatch(r"-?[0-9]{1,15}(\.[0-9]{1,10})?", text):
        raise _InvalidDefinition("Minimum i maksimum muszą być liczbami, np. 10 albo 2,5.")
    return Decimal(text)


def _number_text(number: Decimal | None) -> str:
    return "" if number is None else format(number, "f").replace(".", ",")
