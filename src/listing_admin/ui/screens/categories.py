"""The tree of categories and the filters attached to them."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QStackedLayout, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from ...core.app_model import AppModel
from ...core.catalog import Catalog, Category, CategoryNode
from ...core.catalog_changes import (
    CatalogChangeRunner, CategoryFormModel, delete_category, set_category_filters,
)
from ...core.formatting import plural_listings
from ...core.resource import Resource
from ...core.router import Router
from ...core.user_actions import Question
from .. import theme
from ..components.basic import Button, Label, Spinner, TextBlock, TextField, tooltip
from ..components.feedback import EmptyState, Hint, ResourceView
from ..components.forms import Dialog, DialogFooter, FilterChecklist, LabeledField, confirm, warn_about_data_loss
from ..components.layout import Divider, InfoRow, Panel, ScrollPage, column, flow, row
from ..tasks import Lifetime
from .base import Screen


class CategoryTree(QTreeWidget):
    """Texts are updated in place; selection and expanded branches survive also a change of the structure."""

    def __init__(self, selected: Callable[[], None]) -> None:
        super().__init__()
        self._structure: object = None
        self._items: dict[int, QTreeWidgetItem] = {}
        self.setAccessibleName("Kategorie")
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.setFrameShape(QFrame.NoFrame)
        self.setUniformRowHeights(True)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setTabKeyNavigation(False)
        self.setTextElideMode(Qt.ElideRight)
        self.itemSelectionChanged.connect(selected)
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)

    def _apply_theme(self) -> None:
        highlight = theme.tint("brand", 0.2).name()
        self.setStyleSheet(
            f"QTreeView {{ background: {theme.panel_background().name()}; padding: 6px 4px; }}"
            f"QTreeView::item {{ padding: 6px 6px 6px 2px; color: {theme.opaque_text().name()}; }}"
            f"QTreeView::item:selected, QTreeView::branch:selected {{ background: {highlight}; }}"
        )

    def selected_id(self) -> int | None:
        items = self.selectedItems()
        return items[0].data(0, Qt.UserRole) if items else None

    def select(self, category_id: int) -> None:
        self.setCurrentItem(self._items[category_id])

    def show_categories(self, nodes: Sequence[CategoryNode]) -> None:
        structure = _structure(nodes)
        if structure != self._structure:
            self._structure = structure
            self._rebuild(nodes)
        self._update(nodes)

    def _rebuild(self, nodes: Sequence[CategoryNode]) -> None:
        selected = self.selected_id()
        expanded = {category_id for category_id, item in self._items.items() if item.isExpanded()}
        scroll = self.verticalScrollBar().value()
        self.blockSignals(True)
        self.clear()
        self._items = {}

        def add(parent: QTreeWidgetItem, children: Sequence[CategoryNode]) -> None:
            for node in children:
                item = QTreeWidgetItem(parent)
                item.setData(0, Qt.UserRole, node.category.id)
                item.setTextAlignment(1, int(Qt.AlignRight | Qt.AlignVCenter))
                self._items[node.category.id] = item
                add(item, node.children)

        add(self.invisibleRootItem(), nodes)
        for category_id in expanded & self._items.keys():
            self._items[category_id].setExpanded(True)
        if selected in self._items:
            self.setCurrentItem(self._items[selected])
        self.blockSignals(False)
        self.verticalScrollBar().setValue(scroll)

    def _update(self, nodes: Sequence[CategoryNode]) -> None:
        for node in nodes:
            category = node.category
            item = self._items[category.id]
            item.setText(0, " ".join(category.name.split()))
            item.setToolTip(0, tooltip(category.name))
            item.setText(1, str(category.listing_count))
            item.setData(0, Qt.AccessibleTextRole, f"{category.name}, {plural_listings(category.listing_count)}")
            self._update(node.children)


def _structure(nodes: Sequence[CategoryNode]) -> object:
    return tuple((node.category.id, _structure(node.children)) for node in nodes)


class CategoriesScreen(Screen):
    def __init__(self, app: AppModel, router: Router) -> None:
        super().__init__(app, router)
        self.catalog: Resource[Catalog] = Resource()
        self.panel: CategoryPanel | None = None
        self.set_title("Kategorie")

        content = QWidget()
        layout = row(content, 0)
        left = QWidget()
        left.setFixedWidth(300)
        left_layout = column(left, 0)
        self.tree = CategoryTree(self._show_selected)
        self._no_categories = EmptyState("folder-outline", "Brak kategorii")
        self._tree_stack = QStackedLayout()
        self._tree_stack.addWidget(self.tree)
        self._tree_stack.addWidget(self._no_categories)
        left_layout.addLayout(self._tree_stack, 1)
        left_layout.addWidget(Divider())
        self.add_button = Button("Dodaj kategorię główną", icon="plus")
        self.add_button.clicked.connect(lambda: self.open_form(None, None))
        footer = row(margins=(10, 10, 10, 10))
        footer.addWidget(self.add_button)
        footer.addStretch(1)
        left_layout.addLayout(footer)
        layout.addWidget(left)
        layout.addWidget(Divider(vertical=True))
        self._right: QVBoxLayout = column()
        self._unselected = EmptyState(
            "folder-outline", "Wybierz kategorię",
            "Po wybraniu możesz zmienić jej nazwę i filtry albo dodać podkategorię.",
        )
        self._right.addWidget(self._unselected)
        layout.addLayout(self._right, 1)

        self.view = ResourceView(self.catalog, content, self.reload, self.life)
        column(self, 0).addWidget(self.view)
        self.life.watch(self.catalog, self._show)
        self.life.on_close(self._close_panel)
        self.reload()

    def reload(self) -> None:
        self.life.load(self.catalog.load(self.app.api.catalog))

    def open_form(self, parent: Category | None, editing: Category | None) -> None:
        if self.catalog.value is not None:
            CategoryFormDialog(self, self.app, self.catalog.value, parent, editing, self.life).open()

    def _show(self) -> None:
        catalog = self.catalog.value
        if catalog is None:
            return
        self.tree.show_categories(catalog.tree)
        self._tree_stack.setCurrentWidget(self.tree if catalog.categories else self._no_categories)
        self._show_selected()

    def _show_selected(self) -> None:
        catalog = self.catalog.value
        category = catalog.category(self.tree.selected_id()) if catalog else None
        if self.panel is not None and (category is None or self.panel.category.id != category.id):
            self._close_panel()
        if catalog is not None and category is not None:
            if self.panel is None:
                self.panel = CategoryPanel(category, catalog, self.app, self.open_form)
                self._right.addWidget(self.panel)
            else:
                self.panel.show_category(category, catalog)
        self._unselected.setVisible(category is None)

    def _close_panel(self) -> None:
        if self.panel is not None:
            self.panel.life.close()
            self.panel.hide()
            self.panel.deleteLater()
            self.panel = None


class CategoryPanel(ScrollPage):
    """The selected category. An unsaved choice of filters survives a refresh."""

    def __init__(
        self, category: Category, catalog: Catalog, app: AppModel,
        open_form: Callable[[Category | None, Category | None], None],
    ) -> None:
        super().__init__(700)
        self.life = Lifetime()
        self.runner = CatalogChangeRunner(app)
        self.category, self._catalog = category, catalog
        self.chosen = frozenset(category.filter_ids)

        header = column(spacing=4)
        self._path = TextBlock(role="subtitle")
        self._count = Label(tone="muted", wrap=True)
        header.addWidget(self._path)
        header.addWidget(self._count)
        self.body.addLayout(header)

        actions = column(spacing=8)
        buttons, buttons_layout = flow(8)
        self.rename_button = Button("Zmień nazwę…")
        self.rename_button.clicked.connect(lambda: open_form(None, self.category))
        self.add_button = Button("Dodaj podkategorię…")
        self.add_button.clicked.connect(lambda: open_form(self.category, None))
        self.delete_button = Button("Usuń…", "danger")
        self.delete_button.clicked.connect(self._ask_to_delete)
        for button in (self.rename_button, self.add_button, self.delete_button):
            buttons_layout.addWidget(button)
        actions.addWidget(buttons)
        self._subcategory_hint, self._deletion_hint = Hint(), Hint()
        actions.addWidget(self._subcategory_hint)
        actions.addWidget(self._deletion_hint)
        self.body.addLayout(actions)

        filters = Panel("Filtry")
        self.checklist = FilterChecklist()
        self.checklist.changed.connect(self._choose)
        filters.body.addWidget(self.checklist)
        footer, footer_layout = flow(8)
        self.save_button = Button("Zapisz filtry", "primary")
        self.save_button.clicked.connect(self._save)
        self.undo_button = Button("Cofnij zmiany")
        self.undo_button.clicked.connect(lambda: self._choose(frozenset(self.category.filter_ids)))
        self._spinner = Spinner()
        for widget in (self.save_button, self.undo_button, self._spinner):
            footer_layout.addWidget(widget)
        filters.body.addWidget(footer)
        self.body.addWidget(filters)

        warn_about_data_loss(self, self.life, self.runner, self.runner.confirm_or_notify)
        self.life.watch(self.runner, self._show)
        self._show()

    def show_category(self, category: Category, catalog: Catalog) -> None:
        if category.filter_ids != self.category.filter_ids:
            # The saved list changed, here or elsewhere: show what the server has now.
            self.chosen = frozenset(category.filter_ids)
        self.category, self._catalog = category, catalog
        self._show()

    def _choose(self, filter_ids: frozenset[int]) -> None:
        self.chosen = filter_ids
        self._show()

    def _save(self) -> None:
        self.life.change(self.runner.submit_or_notify(set_category_filters(self.category.id, list(self.chosen))))

    def _ask_to_delete(self) -> None:
        category = self.category
        confirm(
            self, self.life, Question("Usunąć kategorię?", f"Kategoria „{category.name}” zniknie na zawsze."),
            "Usuń kategorię", True,
            lambda: self.life.change(self.runner.submit_or_notify(delete_category(category))),
        )

    def _show(self) -> None:
        category, is_busy = self.category, self.runner.is_busy
        self._path.set_text(self._catalog.path(category.id))
        self._count.setText(f"{plural_listings(category.listing_count)} bezpośrednio w tej kategorii")
        self.rename_button.setEnabled(not is_busy)
        self.add_button.setEnabled(not is_busy and category.subcategory_blocker is None)
        self.delete_button.setEnabled(not is_busy and category.deletion_blocker is None)
        self._subcategory_hint.set_text(category.subcategory_blocker)
        self._deletion_hint.set_text(category.deletion_blocker)
        self.checklist.show_filters(self._catalog.filters, category.inherited_filter_ids, self.chosen)
        self.checklist.setEnabled(not is_busy)
        has_changes = self.chosen != frozenset(category.filter_ids)
        self.save_button.setEnabled(has_changes and not is_busy)
        self.undo_button.setEnabled(has_changes and not is_busy)
        self._spinner.setVisible(is_busy)


class CategoryFormDialog(Dialog):
    def __init__(
        self, parent: QWidget, app: AppModel, catalog: Catalog, parent_category: Category | None,
        editing: Category | None, life: Lifetime,
    ) -> None:
        self.model = CategoryFormModel(app, parent_category, editing)
        super().__init__(parent, self.model.title, 440, life)
        self._catalog = catalog
        self.body.addWidget(Label(self.model.title, role="subtitle"))
        self.name = TextField(self.model.name)
        self.name.textEdited.connect(self.model.set_name)
        self._name_field = LabeledField("Nazwa", self.name)
        self.body.addWidget(self._name_field)
        self.checklist: FilterChecklist | None = None
        if editing is None:
            if parent_category is not None:
                self.body.addWidget(InfoRow("Kategoria nadrzędna", catalog.path(parent_category.id)))
            self.body.addWidget(Label("Filtry", role="medium"))
            page = ScrollPage(1000, margin=2, spacing=0)
            page.setFixedHeight(200)
            self.checklist = FilterChecklist()
            self.checklist.changed.connect(self.model.set_filters)
            page.body.addWidget(self.checklist)
            self.body.addWidget(page)
        self.footer = DialogFooter(self, "Zapisz", self._submit)
        self.body.addWidget(self.footer)
        warn_about_data_loss(self, self.life, self.model.runner, self.model.confirm, self._submitted)
        self.life.watch(self.model, self._show)
        self._show()
        self.name.setFocus()

    def _submit(self) -> None:
        self.life.change(self.model.submit(), self._submitted)

    def _submitted(self, is_done: bool) -> None:
        if is_done:
            self.set_busy(False)
            self.accept()

    def _show(self) -> None:
        model, is_busy = self.model, self.model.runner.is_busy
        self._name_field.set_error(model.name_error)
        self._name_field.setEnabled(not is_busy)
        if self.checklist is not None:
            self.checklist.show_filters(self._catalog.filters, model.inherited_filter_ids, model.filter_ids)
            self.checklist.setEnabled(not is_busy)
        self.footer.show_state(model.general_error, is_busy)
