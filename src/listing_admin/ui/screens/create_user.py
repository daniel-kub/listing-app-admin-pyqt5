"""The dialog for a new account."""

from __future__ import annotations

from collections.abc import Callable

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget

from ...core.app_model import AppModel
from ...core.create_user_model import CreateUserModel, Field
from ...core.models import ASSIGNABLE_STATES, UserDetails, UserState
from ..components.basic import Button, ComboBox, Label, TextField
from ..components.feedback import FieldError, Hint
from ..components.forms import Dialog, DialogFooter, LabeledField
from ..components.layout import row
from ..tasks import Lifetime

_LABELS = {
    Field.EMAIL: "E-mail", Field.USERNAME: "Nick", Field.FIRST_NAME: "Imię", Field.LAST_NAME: "Nazwisko",
    Field.CLASS_ID: "Klasa", Field.STATE: "Stan konta",
}
NO_CLASS = (None, "Brak (np. nauczyciel)")


class CreateUserDialog(Dialog):
    def __init__(self, parent: QWidget, app: AppModel, created: Callable[[UserDetails], None], life: Lifetime) -> None:
        super().__init__(parent, "Nowy użytkownik", 500, life)
        self.model = CreateUserModel(app)
        self._created = created
        self.body.setSpacing(10)
        self.body.addWidget(Label("Nowy użytkownik", role="subtitle"))

        self.inputs: dict[Field, TextField] = {}
        self.classes = ComboBox("Klasa", [NO_CLASS])
        self.classes.chosen.connect(self.model.set_class)
        self.state = ComboBox("Stan konta", [(state, state.label) for state in ASSIGNABLE_STATES])
        self.state.select(self.model.state)
        self.state.chosen.connect(self.model.set_state)
        self.fields: dict[Field, LabeledField] = {}
        for pair in (
            (Field.EMAIL, Field.USERNAME), (Field.FIRST_NAME, Field.LAST_NAME), (Field.CLASS_ID, Field.STATE),
        ):
            line = row(spacing=12)
            for field in pair:
                line.addWidget(self._make_field(field), 1, Qt.AlignTop)
            self.body.addLayout(line)

        self._classes_error = FieldError()
        self._classes_retry = Button("Spróbuj ponownie")
        self._classes_retry.clicked.connect(self._load_classes)
        problem = row()
        problem.addWidget(self._classes_error, 1)
        problem.addWidget(self._classes_retry)
        self.body.addLayout(problem)
        self._admin_hint = Hint("Ta osoba uzyska pełny dostęp do panelu.", "shield-outline")
        self.body.addWidget(self._admin_hint)
        self.body.addWidget(Hint(
            "Hasła się tu nie ustawia. Nowa osoba dostanie e-mail z instrukcją ustawienia hasła. "
            "Do tego czasu adres pozostanie niepotwierdzony i nie da się zalogować.", "email-outline",
        ))
        self.footer = DialogFooter(self, "Utwórz konto", self._submit)
        self.body.addWidget(self.footer)

        self.life.watch(self.model, self._show)
        self.life.watch(self.model.classes, self._show_classes)
        self._show()
        self._show_classes()
        self._load_classes()
        self.inputs[Field.EMAIL].setFocus()

    def _make_field(self, field: Field) -> LabeledField:
        if field is Field.CLASS_ID:
            widget: QWidget = self.classes
        elif field is Field.STATE:
            widget = self.state
        else:
            widget = self.inputs[field] = TextField()
            widget.textEdited.connect(lambda text: self.model.set_text(field, text))
        self.fields[field] = LabeledField(_LABELS[field], widget)
        return self.fields[field]

    def _load_classes(self) -> None:
        self.life.load(self.model.load_classes())

    def _submit(self) -> None:
        self.life.change(self.model.submit(), self._submitted)

    def _submitted(self, user: UserDetails | None) -> None:
        if user is not None:
            self.set_busy(False)
            self.accept()
            self._created(user)

    def _show(self) -> None:
        model = self.model
        for field, widget in self.fields.items():
            widget.set_error(model.errors.get(field))
            widget.setEnabled(not model.is_submitting)
        self._admin_hint.setVisible(model.state is UserState.ADMIN)
        self.footer.show_state(model.general_error, model.is_submitting)

    def _show_classes(self) -> None:
        classes, error = self.model.classes.value, self.model.classes.error
        self.classes.set_choices([NO_CLASS, *((item.id, item.name) for item in classes or ())])
        self.classes.setEnabled(classes is not None)
        self._classes_error.set_text(f"Nie udało się wczytać klas. {error.message}" if error else None)
        self._classes_retry.setVisible(error is not None)
        self._classes_retry.setEnabled(not self.model.classes.is_loading)
