"""The list of reports."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PyQt5.QtWidgets import QWidget

from ...core.filters import ListSort, ReportFilter
from ...core.formatting import format_date
from ...core.models import PublicPerson
from ...core.reports import Report, ReportStatus, ReportTarget
from ...core.router import ReportRoute, ReportsRoute, UserRoute
from ..components.basic import Button, ComboBox, SegmentedControl, tooltip
from ..components.feedback import BANNED, report_badge
from ..components.layout import column, flow, labeled
from ..components.lists import BadgesCell, Column, LinkCell, TextCell
from .base import ListScreen

TABS = [*((status, status.label) for status in ReportStatus), (None, "Wszystkie")]


class ReportsScreen(ListScreen[ReportFilter]):
    def make_filters(self) -> QWidget:
        bar = QWidget()
        layout = column(bar, 10, (16, 12, 16, 12))
        self.tabs = SegmentedControl("Status", TABS)
        self.tabs.chosen.connect(lambda status: self.change(status=status, sort=None))
        layout.addWidget(self.tabs)
        filters, filters_layout = flow()
        self.target = ComboBox(
            "Czego dotyczy", [(None, "Wszystko"), *((target, target.label) for target in ReportTarget)]
        )
        self.target.chosen.connect(lambda target: self.change(target=target))
        self.sort = ComboBox("Kolejność", [(sort, sort.label) for sort in ListSort])
        self.sort.chosen.connect(lambda sort: self.change(sort=sort))
        self.person = Button("", icon="close-circle-outline")
        self.person.setToolTip(tooltip("Pokaż zgłoszenia na wszystkich"))
        self.person.clicked.connect(lambda: self.change(user_id=None, user_label=None))
        for widget in (labeled("Czego dotyczy", self.target), labeled("Kolejność", self.sort), self.person):
            filters_layout.addWidget(widget)
        layout.addWidget(filters)
        return bar

    def make_columns(self) -> Sequence[Column]:
        return (
            Column("Zgłoszenie", 160, 240, lambda: LinkCell(
                lambda report: report.title, self.open_item, detail=lambda report: report.target_type.label
            )),
            Column("Powód", 165, 170, lambda: TextCell(lambda report: report.reason.label)),
            Column("Zgłoszona osoba", 125, 150, lambda: self._person_cell(lambda report: report.reported_user)),
            Column("Kto zgłosił", 125, 150, lambda: self._person_cell(lambda report: report.reporter)),
            Column("Status", 130, 135, lambda: BadgesCell(lambda report: (report_badge(report.status),))),
            Column("Data", 145, 155, lambda: TextCell(lambda report: format_date(report.created_at))),
        )

    def _person_cell(self, person: Callable[[Report], PublicPerson]) -> LinkCell:
        return LinkCell(
            lambda report: person(report).display_name,
            lambda report: self.router.open(UserRoute(person(report).id)),
            badge=lambda report: BANNED if person(report).is_banned else None,
        )

    def show_filter(self, filter: ReportFilter) -> None:
        self.tabs.select(filter.status)
        self.target.select(filter.target)
        self.sort.select(filter.effective_sort)
        self.person.set_text(f"Na: {(filter.user_label or 'wybraną osobę')[:60]}")
        self.person.setVisible(filter.user_id is not None)

    def fetch(self, filter: ReportFilter) -> Any:
        return self.app.api.reports(filter)

    def open_item(self, item: Report) -> None:
        self.router.open(ReportRoute(item.id))

    def empty_message(self, filter: ReportFilter) -> tuple[str, str, str, str | None]:
        text = (
            "Nie ma otwartych zgłoszeń dla wybranych filtrów." if filter.status is ReportStatus.OPEN
            else "Żadne zgłoszenie nie pasuje do wybranych filtrów."
        )
        button = "Pokaż wszystkie zgłoszenia" if filter != ReportFilter(status=None) else None
        return "flag-off-outline", "Brak zgłoszeń", text, button

    def clear_filters(self) -> None:
        self.router.open(ReportsRoute(ReportFilter(status=None)))
