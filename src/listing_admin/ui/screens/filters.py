"""The list of filters and their form."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QScrollArea, QStackedLayout, QWidget

from ...core.app_model import AppModel
from ...core.catalog import Catalog, CatalogFilter, FilterKind
from ...core.catalog_changes import CatalogChangeRunner, FilterFormModel, Option, delete_filter
from ...core.resource import Resource
from ...core.router import Router
from ...core.user_actions import Question
from ..components.basic import Button, ComboBox, Label, TextField
from ..components.feedback import EmptyState, FieldError, Hint, ResourceView
from ..components.forms import Dialog, DialogFooter, LabeledField, confirm, warn_about_data_loss
from ..components.layout import Divider, ScrollPage, column, labeled, row
from ..components.lists import Cell, Column, DataTable, LinkCell, TextCell
from ..tasks import Lifetime
from .base import Screen


class FiltersScreen(Screen):
    def __init__(self, app: AppModel, router: Router) -> None:
        super().__init__(app, router)
        self.catalog: Resource[Catalog] = Resource()
        self.runner = CatalogChangeRunner(app)
        self.set_title("Filtry")

        layout = column(self, 0)
        header = QWidget()
        header_layout = row(header, 12, (16, 12, 16, 12))
        header_layout.addWidget(Label(
            "Filtry opisują cechy ogłoszeń. Do kategorii przypina się je na ekranie „Kategorie”.",
            tone="muted", wrap=True,
        ), 1)
        self.add_button = Button("Dodaj filtr", "primary", "plus")
        self.add_button.clicked.connect(lambda: self.open_form(None))
        header_layout.addWidget(self.add_button)
        layout.addWidget(header)
        layout.addWidget(Divider())

        content = QWidget()
        self._stack = QStackedLayout(content)
        self.table = DataTable("Filtry", (
            Column("Nazwa", 90, 160, lambda: LinkCell(lambda item: item.name, self.open_form)),
            Column("Typ", 110, 240, lambda: TextCell(
                lambda item: item.definition.kind.label, lambda item: item.definition.summary
            )),
            Column("Kategorie", 105, 240, lambda: TextCell(self._category_paths)),
            Column("Ogłoszenia", 84, 90, lambda: TextCell(lambda item: str(item.listing_count))),
            Column("Akcje", 150, 155, lambda: _ActionsCell(self)),
        ), key=lambda item: item.id)
        self.table.opened.connect(self.open_form)
        self.table.menu_actions = lambda item: [
            ("Edytuj…", lambda: self.open_form(item)), ("Usuń…", lambda: self.ask_to_delete(item)),
        ]
        self.empty = EmptyState(
            "filter-outline", "Brak filtrów", "Dodaj pierwszy filtr, a potem przypnij go do kategorii."
        )
        self._stack.addWidget(self.table)
        self._stack.addWidget(self.empty)
        self.view = ResourceView(self.catalog, content, self.reload, self.life)
        layout.addWidget(self.view, 1)

        warn_about_data_loss(self, self.life, self.runner, self.runner.confirm_or_notify)
        self.life.watch(self.catalog, self._show)
        self.life.watch(self.runner, self.table.refresh_cells)
        self.reload()

    def reload(self) -> None:
        self.life.load(self.catalog.load(self.app.api.catalog))

    def open_form(self, item: CatalogFilter | None) -> None:
        if not self.runner.is_busy:
            FilterFormDialog(self, self.app, item, self.life).open()

    def ask_to_delete(self, item: CatalogFilter) -> None:
        confirm(
            self, self.life, Question(
                "Usunąć filtr?", f"Filtr „{item.name}” zniknie ze wszystkich kategorii. Tego nie da się cofnąć."
            ), "Usuń filtr", True, lambda: self.life.change(self.runner.submit_or_notify(delete_filter(item))),
        )

    def _category_paths(self, item: CatalogFilter) -> str:
        catalog = self.catalog.value
        paths = [catalog.path(category_id) for category_id in item.category_ids] if catalog else []
        return ", ".join(path for path in paths if path) or "Nieprzypięty"

    def _show(self) -> None:
        catalog = self.catalog.value
        if catalog is not None:
            self.table.set_items(catalog.filters)
            # Paths depend on the names of categories too.
            self.table.refresh_cells()
            self._stack.setCurrentWidget(self.table if catalog.filters else self.empty)


class _ActionsCell(Cell):
    def __init__(self, screen: FiltersScreen) -> None:
        super().__init__()
        self._screen = screen
        self._item: CatalogFilter | None = None
        self.edit_button, self.delete_button = Button("Edytuj"), Button("Usuń", "danger")
        self.edit_button.clicked.connect(lambda: screen.open_form(self._item))
        self.delete_button.clicked.connect(lambda: screen.ask_to_delete(self._item))
        layout = row(self, 6, (6, 4, 6, 4))
        layout.addWidget(self.edit_button)
        layout.addWidget(self.delete_button)
        layout.addStretch(1)

    def show_item(self, item: CatalogFilter) -> None:
        self._item = item
        for button, action in ((self.edit_button, "Edytuj"), (self.delete_button, "Usuń")):
            button.setAccessibleName(f"{action}: {item.name}")
            button.setEnabled(not self._screen.runner.is_busy)


class FilterFormDialog(Dialog):
    def __init__(self, parent: QWidget, app: AppModel, editing: CatalogFilter | None, life: Lifetime) -> None:
        self.model = FilterFormModel(app, editing)
        model = self.model
        super().__init__(parent, model.title, 460, life)
        self.body.addWidget(Label(model.title, role="subtitle"))
        self.form = QWidget()
        form = column(self.form, 14)
        self.name = TextField(model.name)
        self.name.textEdited.connect(model.set_name)
        self._name_field = LabeledField("Nazwa", self.name)
        form.addWidget(self._name_field)
        self.kind = ComboBox("Typ", [(kind, kind.label) for kind in FilterKind])
        self.kind.select(model.kind)
        self.kind.chosen.connect(model.set_kind)
        form.addWidget(labeled("Typ", self.kind), 0, Qt.AlignLeft)
        self.options = _OptionsEditor(model)
        self._parts = {
            FilterKind.SELECT: self.options,
            FilterKind.RANGE: self._make_range(),
            FilterKind.BOOLEAN: Hint("W ogłoszeniu będzie można wybrać „tak” albo „nie”."),
        }
        for part in self._parts.values():
            form.addWidget(part)
        self._definition_error = FieldError()
        form.addWidget(self._definition_error)
        form.addStretch(1)
        self.body.addWidget(self.form, 1)
        self.footer = DialogFooter(self, "Zapisz", self._submit)
        self.body.addWidget(self.footer)
        warn_about_data_loss(self, self.life, model.runner, model.confirm, self._submitted)
        self.life.watch(model, self._show)
        self._show()
        self.name.setFocus()

    def _make_range(self) -> QWidget:
        widget = QWidget()
        layout = column(widget, 8)
        fields = row(spacing=10)
        self.range_inputs: dict[str, TextField] = {}
        for name, title in (("min", "Minimum"), ("max", "Maksimum"), ("unit", "Jednostka")):
            field = self.range_inputs[name] = TextField(getattr(self.model, name))
            field.textEdited.connect(lambda text, name=name: self.model.set_range(**{name: text}))
            fields.addWidget(LabeledField(title, field), 1)
        layout.addLayout(fields)
        layout.addWidget(Hint("Wszystkie trzy pola są opcjonalne."))
        return widget

    def _submit(self) -> None:
        self.life.change(self.model.submit(), self._submitted)

    def _submitted(self, is_done: bool) -> None:
        if is_done:
            self.set_busy(False)
            self.accept()

    def _show(self) -> None:
        model, is_busy = self.model, self.model.runner.is_busy
        for kind, part in self._parts.items():
            part.setVisible(kind is model.kind)
        self._name_field.set_error(model.name_error)
        self._definition_error.set_text(model.definition_error)
        self.options.show_options()
        self.form.setEnabled(not is_busy)
        self.footer.show_state(model.general_error, is_busy)


class _OptionRow(QWidget):
    def __init__(self, option: Option, model: FilterFormModel) -> None:
        super().__init__()
        layout = row(self, 4)
        self.field = TextField(option.text)
        self.field.textEdited.connect(lambda text: model.set_option(option.id, text))
        self.up_button = Button("Przenieś wyżej", "icon", "arrow-up")
        self.up_button.clicked.connect(lambda: model.move_option(option.id, -1))
        self.down_button = Button("Przenieś niżej", "icon", "arrow-down")
        self.down_button.clicked.connect(lambda: model.move_option(option.id, 1))
        self.remove_button = Button("Usuń opcję", "icon", "minus-circle-outline")
        self.remove_button.clicked.connect(lambda: model.remove_option(option.id))
        layout.addWidget(self.field, 1)
        for button in (self.up_button, self.down_button, self.remove_button):
            layout.addWidget(button)

    def show_position(self, index: int, count: int) -> None:
        self.field.setPlaceholderText(f"Opcja {index + 1}")
        self.field.setAccessibleName(f"Opcja {index + 1}")
        self.up_button.setEnabled(index > 0)
        self.down_button.setEnabled(index < count - 1)
        self.remove_button.setEnabled(count > 1)


class _OptionsEditor(QWidget):
    """Rows follow the options of the model by their ids, so a moved row keeps its field and focus."""

    def __init__(self, model: FilterFormModel) -> None:
        super().__init__()
        self._model = model
        self.rows: dict[int, _OptionRow] = {}
        self._order: list[int] = []
        layout = column(self, 8)
        layout.addWidget(Label("Opcje", role="medium"))
        self._page: QScrollArea = ScrollPage(1000, margin=2, spacing=6)
        self._page.setFixedHeight(210)
        layout.addWidget(self._page)
        self.add_button = Button("Dodaj opcję", icon="plus")
        self.add_button.clicked.connect(self._add)
        layout.addWidget(self.add_button, 0, Qt.AlignLeft)
        if model.editing is not None:
            layout.addWidget(Hint(
                "Zmiana nazwy opcji działa jak usunięcie starej i dodanie nowej: ogłoszenia ze starą opcją "
                "stracą wartość tego filtra."
            ))

    def _add(self) -> None:
        self._model.add_option()
        last = self.rows[self._model.options[-1].id]
        last.field.setFocus()
        self._page.widget().layout().activate()
        self._page.ensureWidgetVisible(last)

    def show_options(self) -> None:
        options = self._model.options
        self.add_button.setEnabled(self._model.can_add_option)
        order = [option.id for option in options]
        if order == self._order:
            return
        self._order = order
        rows = self._page.body
        for option_id in self.rows.keys() - set(order):
            removed = self.rows.pop(option_id)
            rows.removeWidget(removed)
            removed.hide()
            removed.deleteLater()
        for index, option in enumerate(options):
            if option.id not in self.rows:
                self.rows[option.id] = _OptionRow(option, self._model)
            widget = self.rows[option.id]
            if rows.indexOf(widget) != index:
                rows.removeWidget(widget)
                rows.insertWidget(index, widget)
            widget.show_position(index, len(options))
