"""The login form."""

from __future__ import annotations

from PyQt5.QtCore import QEvent, Qt, QTimer
from PyQt5.QtWidgets import QWidget

from ...core.app_model import AppModel
from ...core.login_model import LoginModel
from .. import theme
from ..components.basic import Button, Label, TextField
from ..components.feedback import Banner, FieldError
from ..components.forms import LabeledField
from ..components.layout import Frame, column
from ..tasks import Lifetime


class LoginScreen(QWidget):
    def __init__(self, app: AppModel, message: str | None) -> None:
        super().__init__()
        self.life = Lifetime()
        self.model = LoginModel(app)
        self._message = message

        outer = column(self)
        outer.addStretch(1)
        card = Frame(theme.panel_background, theme.border, 12)
        card.setFixedWidth(380)
        outer.addWidget(card, 0, Qt.AlignHCenter)
        outer.addStretch(1)

        layout = column(card, 14, (28, 28, 28, 28))
        heading = column(spacing=4)
        heading.addWidget(Label("Panel administracyjny", role="subtitle"))
        heading.addWidget(Label("Listing App", tone="muted"))
        layout.addLayout(heading)
        self.banner = Banner("information-outline")
        layout.addWidget(self.banner)
        self.email = TextField()
        self.password = TextField()
        self.password.setEchoMode(TextField.Password)
        layout.addWidget(LabeledField("E-mail", self.email))
        layout.addWidget(LabeledField("Hasło", self.password))
        self.error = FieldError()
        layout.addWidget(self.error)
        self.button = Button("Zaloguj się", "primary", large=True)
        layout.addWidget(self.button)

        self.email.textChanged.connect(lambda text: setattr(self.model, "email", text))
        self.password.textChanged.connect(lambda text: setattr(self.model, "password", text))
        for field in (self.email, self.password):
            field.returnPressed.connect(self._submit)
        self.button.clicked.connect(self._submit)
        # Updates the countdown after too many attempts.
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._refresh)
        self.life.watch(self.model, self._refresh)
        self._refresh()

    def showEvent(self, event: QEvent) -> None:
        super().showEvent(event)
        self.email.setFocus()

    def dispose(self) -> None:
        self._timer.stop()
        self.life.close()

    def _submit(self) -> None:
        # Not cancelled when this screen closes, which happens as soon as the password is accepted.
        self.life.change(self.model.submit())

    def _refresh(self) -> None:
        model = self.model
        if self.password.text() != model.password:
            self.password.setText(model.password)
        seconds = model.seconds_blocked()
        if seconds:
            text = f"Spróbuj ponownie za {seconds // 60}:{seconds % 60:02}"
        else:
            text = "Zaloguj się"
        if self.button.accessibleName() != text:
            self.button.set_text(text)
        self.button.set_busy(model.is_submitting)
        self.button.setEnabled(not model.is_submitting and not seconds)
        self.banner.set_text(self._message if model.error is None else None)
        self.error.set_text(model.error)
        if bool(seconds) != self._timer.isActive():
            self._timer.start() if seconds else self._timer.stop()
