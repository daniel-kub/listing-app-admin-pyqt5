"""Categories and the filters attached to them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from functools import cached_property
from typing import Any

from .formatting import format_number, plural_listings
from .models import (
    JSONObject, as_decimal, as_int, as_list, as_object, as_str, opt_str, optional, req_bool, req_enum, req_int, req_str,
)


class FilterKind(Enum):
    SELECT = "select"
    RANGE = "range"
    BOOLEAN = "boolean"

    @property
    def label(self) -> str:
        return {
            FilterKind.SELECT: "Lista opcji", FilterKind.RANGE: "Liczba", FilterKind.BOOLEAN: "Tak/nie",
        }[self]


@dataclass(frozen=True)
class SelectDefinition:
    options: tuple[str, ...]
    kind = FilterKind.SELECT

    @property
    def summary(self) -> str:
        return ", ".join(self.options)

    def to_json(self) -> JSONObject:
        return {"type": self.kind.value, "options": list(self.options)}


@dataclass(frozen=True)
class RangeDefinition:
    unit: str | None = None
    min: Decimal | None = None
    max: Decimal | None = None
    kind = FilterKind.RANGE

    @property
    def summary(self) -> str:
        """E.g. "od 0 do 100 km"."""
        parts = [
            f"od {format_number(self.min)}" if self.min is not None else None,
            f"do {format_number(self.max)}" if self.max is not None else None,
            self.unit,
        ]
        return " ".join(part for part in parts if part)

    def to_json(self) -> JSONObject:
        values = {"type": self.kind.value, "unit": self.unit, "min": self.min, "max": self.max}
        return {name: value for name, value in values.items() if value is not None}


@dataclass(frozen=True)
class BooleanDefinition:
    kind = FilterKind.BOOLEAN
    summary = ""

    def to_json(self) -> JSONObject:
        return {"type": self.kind.value}


FilterDefinition = SelectDefinition | RangeDefinition | BooleanDefinition


def parse_definition(value: Any) -> FilterDefinition:
    data = as_object(value)
    kind = req_enum(data, "type", FilterKind)
    if kind is FilterKind.SELECT:
        return SelectDefinition(as_list(data.get("options"), as_str))
    if kind is FilterKind.RANGE:
        return RangeDefinition(
            opt_str(data, "unit"), optional(data, "min", as_decimal), optional(data, "max", as_decimal)
        )
    return BooleanDefinition()


@dataclass(frozen=True)
class CatalogFilter:
    id: int
    name: str
    definition: FilterDefinition
    # Categories it is attached to directly.
    category_ids: tuple[int, ...]
    listing_count: int

    @staticmethod
    def parse(value: Any) -> CatalogFilter:
        data = as_object(value)
        return CatalogFilter(
            req_int(data, "id"), req_str(data, "name"), parse_definition(data.get("definition")),
            as_list(data.get("category_ids"), as_int), req_int(data, "listing_count"),
        )


@dataclass(frozen=True)
class Category:
    id: int
    name: str
    parent_id: int | None
    # Listings directly in this category, without subcategories.
    listing_count: int
    # Its own filters; only these can be edited.
    filter_ids: tuple[int, ...]
    inherited_filter_ids: tuple[int, ...]
    # True when it has no subcategories, so listings can be added here.
    selectable: bool

    @property
    def filter_ids_for_children(self) -> frozenset[int]:
        """Filters a new subcategory would inherit."""
        return frozenset(self.filter_ids) | frozenset(self.inherited_filter_ids)

    @property
    def deletion_blocker(self) -> str | None:
        """Why it cannot be deleted, or None when it can."""
        if not self.selectable:
            return "Nie można usunąć: najpierw usuń podkategorie."
        if self.listing_count > 0:
            return f"Nie można usunąć: w tej kategorii są ogłoszenia ({plural_listings(self.listing_count)})."
        return None

    @property
    def subcategory_blocker(self) -> str | None:
        if self.listing_count > 0:
            return (
                "Nie można dodać podkategorii: w tej kategorii są ogłoszenia "
                f"({plural_listings(self.listing_count)})."
            )
        return None

    @staticmethod
    def parse(value: Any) -> Category:
        data = as_object(value)
        return Category(
            id=req_int(data, "id"),
            name=req_str(data, "name"),
            parent_id=optional(data, "parent_id", as_int),
            listing_count=req_int(data, "listing_count"),
            filter_ids=as_list(data.get("filter_ids"), as_int),
            inherited_filter_ids=as_list(data.get("inherited_filter_ids"), as_int),
            selectable=req_bool(data, "selectable"),
        )


@dataclass(frozen=True)
class CategoryNode:
    category: Category
    children: tuple[CategoryNode, ...]


@dataclass(frozen=True)
class Catalog:
    categories: tuple[Category, ...]
    filters: tuple[CatalogFilter, ...]

    @cached_property
    def _by_id(self) -> Mapping[int, Category]:
        return {category.id: category for category in self.categories}

    def category(self, category_id: int | None) -> Category | None:
        return None if category_id is None else self._by_id.get(category_id)

    @cached_property
    def tree(self) -> tuple[CategoryNode, ...]:
        """Built from the flat list. A category whose parent is missing is shown at the top level."""
        by_parent: dict[int | None, list[Category]] = {}
        for category in self.categories:
            parent = category.parent_id if category.parent_id in self._by_id else None
            by_parent.setdefault(parent, []).append(category)
        placed: set[int] = set()

        def node(category: Category) -> CategoryNode:
            placed.add(category.id)
            children = [child for child in by_parent.get(category.id, []) if child.id not in placed]
            return CategoryNode(category, tuple(node(child) for child in children))

        roots = [node(category) for category in by_parent.get(None, [])]
        # Members of a cycle cannot be reached from any root; show them anyway.
        roots += [node(category) for category in self.categories if category.id not in placed]
        return tuple(roots)

    def path(self, category_id: int) -> str:
        """"Elektronika › Telefony"."""
        names: list[str] = []
        visited: set[int] = set()
        current = self.category(category_id)
        while current is not None and current.id not in visited:
            visited.add(current.id)
            names.insert(0, current.name)
            current = self.category(current.parent_id)
        return " › ".join(names)
