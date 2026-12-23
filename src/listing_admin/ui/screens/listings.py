"""The list of listings."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PyQt5.QtWidgets import QWidget

from ...core.filters import ListingFilter, ListSort
from ...core.formatting import format_date, format_price
from ...core.models import Listing, ListingStatus
from ...core.router import ListingRoute, ListingsRoute, UserRoute
from ..components.basic import Button, ComboBox, SegmentedControl, tooltip
from ..components.feedback import BANNED, MANUAL_DECISION, listing_badge
from ..components.layout import column, flow, labeled
from ..components.lists import BadgesCell, Column, LinkCell, SearchField, TextCell
from ..components.remote_image import RemoteImage
from .base import ListScreen

TABS = [
    (None, "Wszystkie"), (ListingStatus.PENDING, "Oczekujące"), (ListingStatus.PROCESSING, "Sprawdza AI"),
    (ListingStatus.ACCEPTED, "Aktywne"), (ListingStatus.REJECTED, "Odrzucone"),
]


def _thumbnail() -> RemoteImage:
    image = RemoteImage(120, cover=True, radius=6, icon_size=22)
    image.setFixedSize(48, 48)
    return image


class ListingsScreen(ListScreen[ListingFilter]):
    def make_filters(self) -> QWidget:
        bar = QWidget()
        layout = column(bar, 10, (16, 12, 16, 12))
        self.tabs = SegmentedControl("Status", TABS)
        # Each tab starts with its own default order.
        self.tabs.chosen.connect(lambda status: self.change(status=status, sort=None))
        layout.addWidget(self.tabs)
        filters, filters_layout = flow()
        self.search = SearchField("Nazwa lub opis", self.filter.query)
        self.search.searched.connect(self.search_for)
        self.sort = ComboBox("Kolejność", [(sort, sort.label) for sort in ListSort])
        self.sort.chosen.connect(lambda sort: self.change(sort=sort))
        self.author = Button("", icon="close-circle-outline")
        self.author.setToolTip(tooltip("Pokaż ogłoszenia wszystkich autorów"))
        self.author.clicked.connect(lambda: self.change(user_id=None, user_label=None))
        for widget in (self.search, labeled("Kolejność", self.sort), self.author):
            filters_layout.addWidget(widget)
        layout.addWidget(filters)
        return bar

    def make_columns(self) -> Sequence[Column]:
        return (
            Column("Ogłoszenie", 200, 300, lambda: LinkCell(
                lambda listing: listing.name, self.open_item,
                image=(_thumbnail(), lambda listing: self.app.media_url(listing.main_image)),
            )),
            Column("Cena", 100, 110, lambda: TextCell(lambda listing: format_price(listing.price))),
            Column("Kategoria", 90, 130, lambda: TextCell(lambda listing: listing.category_name)),
            Column("Autor", 120, 150, lambda: LinkCell(
                lambda listing: listing.author.display_name,
                lambda listing: self.router.open(UserRoute(listing.author.id)),
                badge=lambda listing: BANNED if listing.author.is_banned else None,
            )),
            Column("Status", 205, 210, lambda: BadgesCell(lambda listing: (
                listing_badge(listing.status), MANUAL_DECISION if listing.needs_manual_decision else None,
            ))),
            Column("Dodano", 145, 155, lambda: TextCell(lambda listing: format_date(listing.created_at))),
        )

    def show_filter(self, filter: ListingFilter) -> None:
        self.tabs.select(filter.status)
        self.sort.select(filter.effective_sort)
        self.author.set_text(f"Autor: {(filter.user_label or 'wybrany')[:60]}")
        self.author.setVisible(filter.user_id is not None)

    def fetch(self, filter: ListingFilter) -> Any:
        return self.app.api.listings(filter)

    def open_item(self, item: Listing) -> None:
        self.router.open(ListingRoute(item.id))

    def empty_message(self, filter: ListingFilter) -> tuple[str, str, str, str | None]:
        icon, title = "tag-off-outline", "Brak ogłoszeń"
        if filter.is_filtering:
            return icon, title, "Żadne ogłoszenie nie pasuje do wybranych filtrów.", "Wyczyść filtry"
        return icon, title, "Nie ma jeszcze żadnych ogłoszeń.", None

    def clear_filters(self) -> None:
        self.router.open(ListingsRoute())
