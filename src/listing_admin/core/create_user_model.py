"""The form for a new account."""

from __future__ import annotations

import re
from enum import Enum

from .app_model import AppModel
from .endpoints import NewUser
from .errors import APIError
from .models import SchoolClass, UserDetails, UserState
from .observable import Observable
from .resource import Resource


class Field(Enum):
    """Values are the names used by the API."""

    EMAIL = "email"
    USERNAME = "username"
    FIRST_NAME = "first_name"
    LAST_NAME = "last_name"
    CLASS_ID = "class_id"
    STATE = "state"

    @property
    def invalid_message(self) -> str:
        return {
            Field.EMAIL: "Podaj poprawny adres e-mail.",
            Field.USERNAME: "3–50 znaków: litery bez polskich znaków, cyfry oraz _ . -",
            Field.FIRST_NAME: "Podaj imię (maks. 100 znaków).",
            Field.LAST_NAME: "Podaj nazwisko (maks. 100 znaków).",
            Field.CLASS_ID: "Wybierz klasę z listy.",
            Field.STATE: "Wybierz stan konta.",
        }[self]


TEXT_FIELDS = (Field.EMAIL, Field.USERNAME, Field.FIRST_NAME, Field.LAST_NAME)
_FIELD_BY_CODE = {
    "EMAIL_TAKEN": Field.EMAIL, "USERNAME_TAKEN": Field.USERNAME, "CLASS_NOT_FOUND": Field.CLASS_ID,
}


class CreateUserModel(Observable):
    def __init__(self, app: AppModel) -> None:
        super().__init__()
        self.texts: dict[Field, str] = {field: "" for field in TEXT_FIELDS}
        self.class_id: int | None = None
        self.state = UserState.VERIFIED
        self.errors: dict[Field, str] = {}
        self.general_error: str | None = None
        self.is_submitting = False
        self.classes: Resource[tuple[SchoolClass, ...]] = Resource()
        self._app = app

    def set_text(self, field: Field, text: str) -> None:
        self.texts[field] = text
        self._edited(field)

    def set_class(self, class_id: int | None) -> None:
        self.class_id = class_id
        self._edited(Field.CLASS_ID)

    def set_state(self, state: UserState) -> None:
        self.state = state
        self._edited(Field.STATE)

    def _edited(self, field: Field) -> None:
        self.errors.pop(field, None)
        self._changed()

    async def load_classes(self) -> None:
        await self.classes.load(self._app.api.classes)

    async def submit(self) -> UserDetails | None:
        """Returns the created account, or None after showing what went wrong."""
        if self.is_submitting:
            return None
        texts = {field: text.strip() for field, text in self.texts.items()}
        self.general_error = None
        self.errors = {field: field.invalid_message for field in _invalid_fields(texts)}
        if self.errors:
            self._changed()
            return None

        self.is_submitting = True
        self._changed()
        try:
            created = await self._app.api.create_user(NewUser(
                email=texts[Field.EMAIL], username=texts[Field.USERNAME], first_name=texts[Field.FIRST_NAME],
                last_name=texts[Field.LAST_NAME], class_id=self.class_id, state=self.state,
            ))
        except APIError as error:
            self._show(error)
            return None
        finally:
            self.is_submitting = False
            self._changed()
        self._app.notify(f"Utworzono konto. Na adres {created.user.email} wysłano instrukcję ustawienia hasła.")
        self._app.data_changed()
        return created

    def _show(self, error: APIError) -> None:
        if error.code in _FIELD_BY_CODE:
            self.errors[_FIELD_BY_CODE[error.code]] = error.message
            return
        for field in Field:
            if field.value in error.invalid_fields:
                self.errors[field] = field.invalid_message
        if not self.errors and not error.is_silent:
            self.general_error = error.message


def _invalid_fields(texts: dict[Field, str]) -> list[Field]:
    invalid = []
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", texts[Field.EMAIL]):
        invalid.append(Field.EMAIL)
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,50}", texts[Field.USERNAME]):
        invalid.append(Field.USERNAME)
    invalid += [field for field in (Field.FIRST_NAME, Field.LAST_NAME) if not 1 <= len(texts[field]) <= 100]
    return invalid
