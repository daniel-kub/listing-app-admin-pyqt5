"""Actions on accounts, shared by the user list, user details and report details."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .app_model import AppModel
from .errors import APIError
from .models import Account, User, UserState
from .observable import Observable

OWN_ACCOUNT_REASON = "Nie możesz zbanować siebie ani zmienić stanu własnego konta."
NO_PROFILE_REASON = "Użytkownik nie uzupełnił jeszcze profilu, więc stanu konta nie da się zmienić."


@dataclass(frozen=True)
class Question:
    title: str
    message: str


class UserAction(Enum):
    VERIFY = "verify"
    UNVERIFY = "unverify"
    GRANT_ADMIN = "grant_admin"
    REVOKE_ADMIN = "revoke_admin"
    BAN = "ban"
    UNBAN = "unban"
    LOGOUT_EVERYWHERE = "logout_everywhere"

    @property
    def title(self) -> str:
        return {
            UserAction.VERIFY: "Zweryfikuj",
            UserAction.UNVERIFY: "Cofnij weryfikację",
            UserAction.GRANT_ADMIN: "Nadaj rolę administratora",
            UserAction.REVOKE_ADMIN: "Odbierz rolę administratora",
            UserAction.BAN: "Zbanuj",
            UserAction.UNBAN: "Odbanuj",
            UserAction.LOGOUT_EVERYWHERE: "Wyloguj ze wszystkich urządzeń",
        }[self]

    @property
    def is_destructive(self) -> bool:
        return self in (UserAction.BAN, UserAction.REVOKE_ADMIN, UserAction.LOGOUT_EVERYWHERE)

    @property
    def target_state(self) -> UserState | None:
        """The state set by this action, or None when it does not touch the state."""
        return {
            UserAction.VERIFY: UserState.VERIFIED,
            UserAction.REVOKE_ADMIN: UserState.VERIFIED,
            UserAction.UNVERIFY: UserState.UNVERIFIED,
            UserAction.GRANT_ADMIN: UserState.ADMIN,
        }.get(self)

    def disabled_reason(self, user: Account, my_id: str | None) -> str | None:
        """Why the action is unavailable, or None when it can be used."""
        changes_state = self.target_state is not None
        if user.id == my_id and (changes_state or self is UserAction.BAN):
            return OWN_ACCOUNT_REASON
        if changes_state and user.username is None:
            return NO_PROFILE_REASON
        return None

    def question(self, user: Account, my_id: str | None) -> Question | None:
        """Consequences to confirm, naming the person; None when the action needs no confirmation."""
        name = user.display_name
        person = user.email if name == user.email else f"{name} ({user.email})"
        if self is UserAction.GRANT_ADMIN:
            return Question(
                "Nadać rolę administratora?",
                f"{person} uzyska pełny dostęp do panelu: będzie zarządzać kontami i ogłoszeniami.",
            )
        if self is UserAction.REVOKE_ADMIN:
            return Question(
                "Odebrać rolę administratora?",
                f"{person} natychmiast straci dostęp do panelu. Konto pozostanie zweryfikowane.",
            )
        if self is UserAction.BAN:
            return Question(
                "Zbanować użytkownika?",
                f"{person} zostanie wylogowany/a ze wszystkich urządzeń i nie zaloguje się, dopóki nie zdejmiesz bana.",
            )
        if self is UserAction.LOGOUT_EVERYWHERE:
            me = " To Twoje konto, więc ten panel też Cię wyloguje." if user.id == my_id else ""
            return Question(
                "Wylogować ze wszystkich urządzeń?",
                f"Wszystkie sesje konta {person} zostaną zakończone. Można zalogować się ponownie.{me}",
            )
        return None

    def success_message(self, user: Account) -> str:
        done = {
            UserAction.VERIFY: "Zweryfikowano konto",
            UserAction.UNVERIFY: "Cofnięto weryfikację konta",
            UserAction.GRANT_ADMIN: "Nadano rolę administratora",
            UserAction.REVOKE_ADMIN: "Odebrano rolę administratora",
            UserAction.BAN: "Zbanowano",
            UserAction.UNBAN: "Zdjęto bana",
            UserAction.LOGOUT_EVERYWHERE: "Wylogowano ze wszystkich urządzeń",
        }[self]
        return f"{done}: {user.display_name}."


def state_actions(user: User) -> tuple[UserAction, ...]:
    if user.state is UserState.ADMIN:
        return (UserAction.REVOKE_ADMIN,)
    if user.state is UserState.VERIFIED:
        return (UserAction.UNVERIFY, UserAction.GRANT_ADMIN)
    # Shown even without a profile, but disabled together with an explanation.
    return (UserAction.VERIFY, UserAction.GRANT_ADMIN)


def ban_action(user: Account) -> UserAction:
    return UserAction.UNBAN if user.is_banned else UserAction.BAN


def available_actions(user: User) -> tuple[UserAction, ...]:
    return (*state_actions(user), ban_action(user), UserAction.LOGOUT_EVERYWHERE)


class UserActionRunner(Observable):
    """Runs account actions one at a time per user."""

    def __init__(self, app: AppModel) -> None:
        super().__init__()
        self.busy_user_ids: frozenset[str] = frozenset()
        self._app = app

    async def run(self, action: UserAction, user: Account) -> bool:
        """Returns True when the server confirmed the change."""
        if action.disabled_reason(user, self._app.my_id) or user.id in self.busy_user_ids:
            return False
        self._set_busy(self.busy_user_ids | {user.id})
        api = self._app.api
        try:
            if action.target_state is not None:
                await api.set_state(user.id, action.target_state)
            elif action is UserAction.BAN:
                await api.ban(user.id)
            elif action is UserAction.UNBAN:
                await api.unban(user.id)
            else:
                await api.revoke_sessions(user.id)
        except APIError as error:
            self._app.notify_error(error)
            # A conflict or a missing account means the screen shows outdated data.
            if error.code is not None:
                self._app.data_changed()
            return False
        finally:
            self._set_busy(self.busy_user_ids - {user.id})
        self._app.notify(action.success_message(user))
        self._app.data_changed()
        return True

    def _set_busy(self, user_ids: frozenset[str]) -> None:
        self.busy_user_ids = user_ids
        self._changed()
