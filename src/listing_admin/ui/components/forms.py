"""Form fields and dialogs. Dialogs are always opened with `open()`, never with a nested event loop."""

from __future__ import annotations

from collections.abc import Callable, Collection, Coroutine, Sequence
from typing import Any

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QCloseEvent
from PyQt5.QtWidgets import QCheckBox, QDialog, QMenu, QWidget

from ...core.catalog import CatalogFilter
from ...core.catalog_changes import CatalogChangeRunner, PendingChange
from ...core.user_actions import Question
from ..tasks import Lifetime
from .basic import Button, ElidedLabel, IconLabel, Label, Spinner, TextArea, TextBlock, button_text, clear_layout
from .feedback import FieldError
from .layout import column, flow, row


class LabeledField(QWidget):
    """A caption above a field and an error under it."""

    def __init__(self, text: str, field: QWidget) -> None:
        super().__init__()
        layout = column(self, 4)
        caption = Label(text, role="medium")
        caption.setBuddy(field)
        field.setAccessibleName(text)
        layout.addWidget(caption)
        layout.addWidget(field)
        self._error = FieldError()
        layout.addWidget(self._error)
        self._field = field

    def error(self) -> str:
        return self._error.text()

    def set_error(self, text: str | None) -> None:
        self._error.set_text(text)
        self._field.setAccessibleDescription(text or "")


class NoteField(QWidget):
    """A multi-line note with a character counter."""

    edited = pyqtSignal(str)

    def __init__(self, text: str, limit: int) -> None:
        super().__init__()
        self._limit = limit
        layout = column(self, 4)
        caption = Label(text, role="medium", wrap=True)
        self.editor = TextArea(lines=5)
        self.editor.setPlaceholderText("Powód lub uwagi")
        self.editor.setAccessibleName(text)
        caption.setBuddy(self.editor)
        layout.addWidget(caption)
        layout.addWidget(self.editor)
        footer = row()
        self._error = FieldError()
        self._counter = Label(tone="muted", role="small")
        footer.addWidget(self._error, 1)
        footer.addStretch(0)
        footer.addWidget(self._counter, 0, Qt.AlignRight | Qt.AlignTop)
        layout.addLayout(footer)
        self.editor.textChanged.connect(lambda: self.edited.emit(self.editor.toPlainText()))

    def error(self) -> str:
        return self._error.text()

    def counter(self) -> str:
        return self._counter.text()

    def show_note(self, text: str, length: int, error: str | None) -> None:
        # Replacing equal text would move the cursor while the admin is typing.
        if text != self.editor.toPlainText():
            self.editor.setPlainText(text)
            self.editor.moveCursor(self.editor.textCursor().End)
        self._counter.setText(f"{length}/{self._limit}")
        self._counter.set_tone("red" if length > self._limit else "muted")
        self._error.set_text(error)


class MenuButton(Button):
    """Opens a list of texts under the button."""

    chosen = pyqtSignal(str)

    def __init__(self, text: str, choices: Sequence[str]) -> None:
        super().__init__(text, icon="chevron-down")
        self.setLayoutDirection(Qt.RightToLeft)  # the arrow goes after the text
        self._menu = QMenu(self)
        for choice in choices:
            self._menu.addAction(button_text(choice)).triggered.connect(lambda _, text=choice: self.chosen.emit(text))
        self.clicked.connect(lambda: self._menu.popup(self.mapToGlobal(self.rect().bottomLeft())))


class FilterChecklist(QWidget):
    """Inherited filters are ticked and locked; they can be changed only in the parent category."""

    changed = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._layout = column(self, 8)
        self._filters: tuple[CatalogFilter, ...] | None = None
        self._inherited: frozenset[int] = frozenset()
        self._selected: frozenset[int] = frozenset()
        self.boxes: dict[int, QCheckBox] = {}

    def show_filters(
        self, filters: tuple[CatalogFilter, ...], inherited: Collection[int], selected: frozenset[int],
    ) -> None:
        self._selected = selected
        if (filters, frozenset(inherited)) != (self._filters, self._inherited) or self._filters is None:
            self._filters, self._inherited = filters, frozenset(inherited)
            self._rebuild(filters)
        for filter_id, box in self.boxes.items():
            box.blockSignals(True)
            box.setChecked(filter_id in self._inherited or filter_id in selected)
            box.blockSignals(False)

    def _rebuild(self, filters: tuple[CatalogFilter, ...]) -> None:
        focused = next((filter_id for filter_id, box in self.boxes.items() if box.hasFocus()), None)
        clear_layout(self._layout)
        self.boxes = {}
        if not filters:
            self._layout.addWidget(Label("Nie ma jeszcze żadnych filtrów.", tone="muted"))
        for item in filters:
            self._layout.addWidget(self._make_row(item))
        self._layout.addStretch(1)
        if focused in self.boxes:
            self.boxes[focused].setFocus()

    def _make_row(self, item: CatalogFilter) -> QWidget:
        is_inherited = item.id in self._inherited
        box = QCheckBox()
        box.setFocusPolicy(Qt.StrongFocus)
        box.setEnabled(not is_inherited)
        box.setAccessibleName(f"{item.name}, odziedziczony" if is_inherited else item.name)
        box.toggled.connect(lambda is_on, filter_id=item.id: self._toggle(filter_id, is_on))
        self.boxes[item.id] = box
        name = _ClickableLabel(item.name, box)
        widget, layout = flow(8)
        parts = [(box, name), (Label(item.definition.kind.label, tone="muted", role="small"),)]
        if is_inherited:
            parts.append((IconLabel("lock-outline", "muted", 14), Label("odziedziczony", tone="muted", role="small")))
        for widgets in parts:
            part = QWidget()
            part_layout = row(part, 6)
            for child in widgets:
                part_layout.addWidget(child)
            layout.addWidget(part)
        return widget

    def _toggle(self, filter_id: int, is_on: bool) -> None:
        self._selected = self._selected | {filter_id} if is_on else self._selected - {filter_id}
        self.changed.emit(self._selected)


class _ClickableLabel(ElidedLabel):
    """The text of a checkbox: separate, because `QCheckBox` can neither shorten it nor keep `&`."""

    def __init__(self, text: str, box: QCheckBox) -> None:
        super().__init__(text)
        self._box = box

    def mouseReleaseEvent(self, event: QEvent) -> None:
        self._box.click()


# Dialogs

class Dialog(QDialog):
    """A window-modal dialog. While busy it cannot be closed by the user."""

    def __init__(self, parent: QWidget, title: str, width: int, life: Lifetime) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMinimumWidth(width)
        self.life = Lifetime()
        self._is_busy = False
        self._was_closed = False
        self.body = column(self, 14, (20, 20, 20, 20))
        life.on_close(self._parent_closed)
        self.finished.connect(lambda _: self._closed())

    def set_busy(self, is_busy: bool) -> None:
        self._is_busy = is_busy

    def event(self, event: QEvent) -> bool:
        result = super().event(event)
        # Makes room for errors that appear under the fields.
        if event.type() in (QEvent.LayoutRequest, QEvent.Show) and self.body.hasHeightForWidth():
            needed = self.body.totalHeightForWidth(self.width())
            if self.height() < needed:
                self.resize(self.width(), needed)
        return result

    def reject(self) -> None:
        if not self._is_busy:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._is_busy:
            event.ignore()
        else:
            super().closeEvent(event)

    def _closed(self) -> None:
        self._was_closed = True
        self.life.close()

    def _parent_closed(self) -> None:
        """The screen under the dialog is going away, e.g. because the session has ended."""
        if not self._was_closed:
            self._is_busy = False
            super().reject()


def confirm(
    parent: QWidget, life: Lifetime, question: Question, button: str, is_destructive: bool,
    accepted: Callable[[], None], rejected: Callable[[], None] | None = None,
) -> Dialog:
    """Asks before running an action."""
    dialog = Dialog(parent, question.title, 420, life)
    dialog.body.addWidget(Label(question.title, role="subtitle", wrap=True))
    # Names of people and listings are shown literally here, unlike in `QMessageBox`.
    dialog.body.addWidget(TextBlock(question.message))
    buttons = row()
    buttons.addStretch(1)
    cancel = Button("Anuluj")
    act = Button(button, "danger" if is_destructive else "primary")
    cancel.clicked.connect(dialog.reject)
    act.clicked.connect(dialog.accept)
    buttons.addWidget(cancel)
    buttons.addWidget(act)
    dialog.body.addLayout(buttons)
    default = cancel if is_destructive else act
    default.setDefault(True)
    default.setFocus()
    dialog.accepted.connect(accepted)
    if rejected is not None:
        dialog.rejected.connect(rejected)
    dialog.open()
    return dialog


class DialogFooter(QWidget):
    """The error of the whole form, progress and buttons."""

    def __init__(self, dialog: Dialog, save_text: str, save: Callable[[], None]) -> None:
        super().__init__()
        layout = column(self, 10)
        self._error = FieldError()
        layout.addWidget(self._error)
        buttons = row()
        self._spinner = Spinner()
        self._spinner.hide()
        buttons.addWidget(self._spinner)
        buttons.addStretch(1)
        self.cancel_button = Button("Anuluj")
        self.cancel_button.clicked.connect(dialog.reject)
        self.save_button = Button(save_text, "primary")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(lambda: save())
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)
        self._dialog = dialog

    def error(self) -> str:
        return self._error.text()

    def show_state(self, error: str | None, is_busy: bool) -> None:
        self._error.set_text(error)
        self._spinner.setVisible(is_busy)
        self.cancel_button.setEnabled(not is_busy)
        self.save_button.setEnabled(not is_busy)
        self._dialog.set_busy(is_busy)


def warn_about_data_loss(
    parent: QWidget, life: Lifetime, runner: CatalogChangeRunner, confirm_change: Callable[[], Coroutine[Any, Any, Any]],
    then: Callable[[Any], None] | None = None,
) -> None:
    """Asks whenever a change of the catalog would erase values from listings."""
    asked: PendingChange | None = None

    def check() -> None:
        nonlocal asked
        pending = runner.pending
        if pending is None or pending is asked:
            asked = pending
            return
        asked = pending
        confirm(
            parent, life, Question("Ogłoszenia stracą dane", pending.message), "Zapisz mimo to", True,
            accepted=lambda: life.change(confirm_change(), then), rejected=runner.cancel,
        )

    life.watch(runner, check)
