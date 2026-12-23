"""The parts of a list screen: search, table and pagination."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from typing import Any

from PyQt5.QtCore import QEvent, QModelIndex, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeyEvent, QPalette
from PyQt5.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QMenu, QTableWidget, QTableWidgetItem, QWidget,
)

from ...core.filters import PAGE_SIZE
from .. import theme
from .basic import Button, ElidedLabel, Label, LinkButton, Spinner, TextField
from .feedback import Badge, Badges
from .layout import column, row
from .remote_image import RemoteImage

SEARCH_DELAY_MS = 300


class SearchField(TextField):
    """Reports the phrase 300 ms after the last keystroke, or at once after Enter."""

    searched = pyqtSignal(str)

    def __init__(self, prompt: str, query: str) -> None:
        super().__init__(query)
        self._query = query
        self.setPlaceholderText(prompt)
        self.setAccessibleName("Szukaj")
        self.setClearButtonEnabled(True)
        self.setFixedWidth(270)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SEARCH_DELAY_MS)
        self._timer.timeout.connect(self._search)
        self.textEdited.connect(lambda _: self._timer.start())
        # The clear button does not count as editing.
        self.textChanged.connect(lambda text: None if text else self._timer.start())
        self.returnPressed.connect(self._search)

    def set_query(self, query: str) -> None:
        """The phrase of the current route. Differs from the text only when changed elsewhere, e.g. by "back"."""
        if query == self._query:
            return
        self._query = query
        if query != self.text():
            self.setText(query)
        self._timer.stop()

    def _search(self) -> None:
        self._timer.stop()
        if self.text() != self._query:
            self._query = self.text()
            self.searched.emit(self._query)


class PaginationBar(QWidget):
    """The API gives no total count, so there are only "previous" and "next"."""

    went = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()
        self._offset = 0
        self._next_offset: int | None = None
        layout = row(self, 8, (16, 10, 16, 10))
        self._range = Label(tone="muted")
        self._spinner = Spinner(16)
        self.previous_button = Button("Poprzednia")
        self.next_button = Button("Następna")
        layout.addWidget(self._range)
        layout.addWidget(self._spinner)
        layout.addStretch(1)
        layout.addWidget(self.previous_button)
        layout.addWidget(self.next_button)
        self.previous_button.clicked.connect(lambda: self.went.emit(max(0, self._offset - PAGE_SIZE)))
        self.next_button.clicked.connect(self._go_next)

    def _go_next(self) -> None:
        if self._next_offset is not None:
            self.went.emit(self._next_offset)

    def text(self) -> str:
        return self._range.text()

    def show_page(self, offset: int, count: int, next_offset: int | None, is_loading: bool) -> None:
        self._offset, self._next_offset = offset, next_offset
        self._range.setText(f"Pozycje {offset + 1}–{offset + count}" if count else "Brak pozycji")
        self._spinner.setVisible(is_loading)
        self.previous_button.setEnabled(offset > 0 and not is_loading)
        self.next_button.setEnabled(next_offset is not None and not is_loading)


# Table

class Cell(QWidget):
    """A widget in the table. Shows whichever item is currently in its row."""

    def show_item(self, item: Any) -> None:
        raise NotImplementedError


@dataclass(frozen=True)
class Column:
    title: str
    min_width: int
    ideal_width: int
    make_cell: Callable[[], Cell]


class TextCell(Cell):
    def __init__(self, text: Callable[[Any], str], detail: Callable[[Any], str | None] | None = None) -> None:
        super().__init__()
        self._get_text, self._get_detail = text, detail
        layout = column(self, 1, (8, 3, 8, 3))
        layout.addStretch(1)
        self._text = ElidedLabel()
        layout.addWidget(self._text)
        self._detail = ElidedLabel(tone="muted", role="small")
        if detail:
            layout.addWidget(self._detail)
        layout.addStretch(1)

    def show_item(self, item: Any) -> None:
        self._text.set_text(self._get_text(item))
        if self._get_detail:
            detail = self._get_detail(item)
            self._detail.set_text(detail or "")
            self._detail.setVisible(bool(detail))


class LinkCell(Cell):
    """A link with an optional picture before it, a second line and badges under it."""

    def __init__(
        self, title: Callable[[Any], str], open_item: Callable[[Any], None],
        detail: Callable[[Any], str | None] | None = None,
        image: tuple[RemoteImage, Callable[[Any], str | None]] | None = None,
        badge: Callable[[Any], Badge | None] | None = None,
    ) -> None:
        super().__init__()
        self._item: Any = None
        self._title, self._detail, self._badge = title, detail, badge
        self._image = image
        layout = row(self, 8, (8, 4, 8, 4))
        if image:
            layout.addWidget(image[0], 0, Qt.AlignVCenter)
        texts = column(spacing=2)
        texts.addStretch(1)
        self.link = LinkButton()
        self.link.clicked.connect(lambda: open_item(self._item))
        line = row()
        line.addWidget(self.link)
        line.addStretch(1)
        texts.addLayout(line)
        self._detail_label = ElidedLabel(tone="muted", role="small")
        self._badges = Badges()
        if detail:
            # In line with the link, which leaves room for its focus frame.
            indented = row(margins=(2, 0, 0, 0))
            indented.addWidget(self._detail_label)
            texts.addLayout(indented)
        if badge:
            texts.addWidget(self._badges)
        texts.addStretch(1)
        layout.addLayout(texts, 1)

    def show_item(self, item: Any) -> None:
        self._item = item
        self.link.set_text(self._title(item))
        if self._image:
            self._image[0].set_url(self._image[1](item))
        if self._detail:
            detail = self._detail(item)
            self._detail_label.set_text(detail or "")
            self._detail_label.setVisible(bool(detail))
        if self._badge:
            self._badges.set_badges(self._badge(item))


class BadgesCell(Cell):
    def __init__(self, badges: Callable[[Any], Sequence[Badge | None]]) -> None:
        super().__init__()
        self._get_badges = badges
        self._badges = Badges(vertical=True)
        column(self, 0, (8, 4, 8, 4)).addWidget(self._badges, 0, Qt.AlignVCenter)

    def show_item(self, item: Any) -> None:
        self._badges.set_badges(*self._get_badges(item))


class DataTable(QTableWidget):
    """Rows of widgets, updated in place: a refresh keeps the selection, the scroll position and focus."""

    opened = pyqtSignal(object)

    def __init__(self, name: str, columns: Sequence[Column], key: Callable[[Any], Hashable]) -> None:
        super().__init__(0, len(columns))
        self._columns, self._key = columns, key
        self._items: list[Any] = []
        # What the context menu offers for an item: texts and what they do.
        self.menu_actions: Callable[[Any], list[tuple[str, Callable[[], None]]]] = (
            lambda item: [("Otwórz", lambda: self.opened.emit(item))]
        )
        self.setAccessibleName(name)
        self.setHorizontalHeaderLabels([item.title for item in columns])
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionsClickable(False)
        self.verticalHeader().hide()
        self.setFrameShape(QFrame.NoFrame)
        self.setShowGrid(False)
        self.setAlternatingRowColors(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setTabKeyNavigation(False)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)
        self.doubleClicked.connect(self._open_index)
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)

    def items(self) -> list[Any]:
        return list(self._items)

    def selected_item(self) -> Any | None:
        rows = self.selectionModel().selectedRows()
        return self._items[rows[0].row()] if rows else None

    def set_items(self, items: Sequence[Any]) -> None:
        items = list(items)
        if items == self._items:
            return
        selected = self.selected_item()
        self._items = items
        self.setRowCount(len(items))
        for number, item in enumerate(items):
            height = 0
            for index, spec in enumerate(self._columns):
                cell = self.cellWidget(number, index)
                if cell is None:
                    self.setItem(number, index, QTableWidgetItem())
                    cell = spec.make_cell()
                    cell.show_item(item)
                    self.setCellWidget(number, index, cell)
                else:
                    cell.show_item(item)
                height = max(height, cell.sizeHint().height())
            self.setRowHeight(number, max(height + 4, 40))
        self._restore_selection(selected)

    def refresh_cells(self) -> None:
        """For cells that also depend on something else than their item."""
        for number, item in enumerate(self._items):
            for index in range(len(self._columns)):
                self.cellWidget(number, index).show_item(item)

    def _restore_selection(self, selected: Any | None) -> None:
        if selected is None:
            return
        keys = [self._key(item) for item in self._items]
        self.clearSelection()
        if self._key(selected) in keys:
            index = self.model().index(keys.index(self._key(selected)), 0)
            model = self.selectionModel()
            self.setAutoScroll(False)  # a refresh must not move the list to the selected row
            model.setCurrentIndex(index, model.ClearAndSelect | model.Rows)
            self.setAutoScroll(True)

    def _open_index(self, index: QModelIndex) -> None:
        self.opened.emit(self._items[index.row()])

    def keyPressEvent(self, event: QKeyEvent) -> None:
        item = self.selected_item()
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and item is not None:
            self.opened.emit(item)
        else:
            super().keyPressEvent(event)

    def _show_menu(self, position: QPoint) -> None:
        index = self.indexAt(position)
        if not index.isValid():
            return
        self.selectRow(index.row())
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        for text, action in self.menu_actions(self._items[index.row()]):
            menu.addAction(text).triggered.connect(lambda _, run=action: run())
        menu.popup(self.viewport().mapToGlobal(position))

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        self._fit_columns()

    def _fit_columns(self) -> None:
        """Shares the width between the ideal and minimum sizes; scrolls sideways only below the minimum."""
        available = self.viewport().width()
        ideal = [spec.ideal_width for spec in self._columns]
        minimum = [spec.min_width for spec in self._columns]
        if available >= sum(ideal):
            extra = available - sum(ideal)
            widths = [width + extra * width // sum(ideal) for width in ideal]
        else:
            room = sum(ideal) - sum(minimum)
            share = max(0.0, (available - sum(minimum)) / room) if room else 0.0
            widths = [low + int((high - low) * share) for low, high in zip(minimum, ideal)]
        for index, width in enumerate(widths):
            self.setColumnWidth(index, width)

    def _apply_theme(self) -> None:
        # Cells draw their own text, so the selection has to stay light enough for any colour.
        palette = QPalette()
        highlight = theme.mix(theme.panel_background(), theme.color("brand"), 0.18)
        for group in (QPalette.Active, QPalette.Inactive):
            palette.setColor(group, QPalette.Highlight, highlight)
            palette.setColor(group, QPalette.HighlightedText, QColor(theme.opaque_text()))
            palette.setColor(group, QPalette.Base, theme.panel_background())
        self.setPalette(palette)
        self.setStyleSheet(
            f"QTableView::item {{ border-bottom: 1px solid {theme.border().name()}; }}"
            f"QTableView::item:selected {{ background: {highlight.name()}; }}"
            f"QHeaderView::section {{ background: {theme.panel_background().name()}; border: none;"
            f" border-bottom: 1px solid {theme.border().name()}; padding: 6px 10px; }}"
        )
