"""Data received from the API, parsed explicitly.

A missing field or a wrong type raises `APIError(invalid_response)`, never `KeyError`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any, Generic, Protocol, TypeVar

from .errors import APIError
from .formatting import format_number

T = TypeVar("T")
E = TypeVar("E", bound=Enum)
JSONObject = Mapping[str, Any]


# Parsing helpers. `opt_*` treat null and a missing field alike.

def as_object(value: Any) -> JSONObject:
    if not isinstance(value, dict):
        raise APIError.invalid_response()
    return value


def as_list(value: Any, parse: Callable[[Any], T]) -> tuple[T, ...]:
    if not isinstance(value, list):
        raise APIError.invalid_response()
    return tuple(parse(item) for item in value)


def as_str(value: Any) -> str:
    if not isinstance(value, str):
        raise APIError.invalid_response()
    return value


def as_int(value: Any) -> int:
    # `bool` is a subclass of `int`.
    if not isinstance(value, int) or isinstance(value, bool):
        raise APIError.invalid_response()
    return value


def as_bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise APIError.invalid_response()
    return value


def as_decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        return value
    return Decimal(as_int(value))


def req_str(data: JSONObject, key: str) -> str:
    return as_str(data.get(key))


def req_int(data: JSONObject, key: str) -> int:
    return as_int(data.get(key))


def req_bool(data: JSONObject, key: str) -> bool:
    return as_bool(data.get(key))


def req_enum(data: JSONObject, key: str, kind: type[E]) -> E:
    try:
        return kind(req_str(data, key))
    except ValueError:
        raise APIError.invalid_response() from None


def optional(data: JSONObject, key: str, parse: Callable[[Any], T]) -> T | None:
    value = data.get(key)
    return None if value is None else parse(value)


def opt_str(data: JSONObject, key: str) -> str | None:
    return optional(data, key, as_str)


# Enumerations

class UserState(Enum):
    UNCREATED_ACCOUNT = "uncreated_account"
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    ADMIN = "admin"

    @property
    def label(self) -> str:
        return {
            UserState.UNCREATED_ACCOUNT: "Bez profilu",
            UserState.UNVERIFIED: "Czeka na weryfikację",
            UserState.VERIFIED: "Zweryfikowany",
            UserState.ADMIN: "Administrator",
        }[self]


# States an admin can assign.
ASSIGNABLE_STATES = (UserState.UNVERIFIED, UserState.VERIFIED, UserState.ADMIN)


class ListingStatus(Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    ACCEPTED = "accepted"
    REJECTED = "rejected"

    @property
    def label(self) -> str:
        return {
            ListingStatus.PENDING: "Oczekuje",
            ListingStatus.PROCESSING: "Sprawdza AI",
            ListingStatus.ACCEPTED: "Aktywne",
            ListingStatus.REJECTED: "Odrzucone",
        }[self]


class Verdict(Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"


# Lists

@dataclass(frozen=True)
class Page(Generic[T]):
    items: tuple[T, ...]
    next_offset: int | None

    @staticmethod
    def parser(parse_item: Callable[[Any], T]) -> Callable[[Any], Page[T]]:
        def parse(value: Any) -> Page[T]:
            data = as_object(value)
            return Page(as_list(data.get("items"), parse_item), optional(data, "next_offset", as_int))

        return parse


# People

def person_name(first: str | None, last: str | None) -> str | None:
    return " ".join(part for part in (first, last) if part) or None


class Account(Protocol):
    """What account actions need to know about a person."""

    @property
    def id(self) -> str: ...
    @property
    def email(self) -> str: ...
    @property
    def username(self) -> str | None: ...
    @property
    def is_banned(self) -> bool: ...
    @property
    def display_name(self) -> str: ...


@dataclass(frozen=True)
class Me:
    id: str
    email: str
    username: str | None
    first_name: str | None
    last_name: str | None
    class_name: str | None
    avatar_url: str | None

    @property
    def display_name(self) -> str:
        return person_name(self.first_name, self.last_name) or self.username or self.email

    @staticmethod
    def parse(value: Any) -> Me:
        data = as_object(value)
        return Me(
            id=req_str(data, "id"),
            email=req_str(data, "email"),
            username=opt_str(data, "username"),
            first_name=opt_str(data, "first_name"),
            last_name=opt_str(data, "last_name"),
            class_name=opt_str(data, "class_name"),
            avatar_url=opt_str(data, "avatar_url"),
        )


@dataclass(frozen=True)
class User:
    id: str
    email: str
    state: UserState
    # False means the e-mail address is unconfirmed and the user cannot log in.
    is_active: bool
    is_banned: bool
    created_at: str
    username: str | None
    first_name: str | None
    last_name: str | None
    class_id: int | None
    class_name: str | None
    avatar_url: str | None

    @property
    def display_name(self) -> str:
        return person_name(self.first_name, self.last_name) or self.username or self.email

    @staticmethod
    def parse(value: Any) -> User:
        data = as_object(value)
        return User(
            id=req_str(data, "id"),
            email=req_str(data, "email"),
            state=req_enum(data, "state", UserState),
            is_active=req_bool(data, "is_active"),
            is_banned=req_bool(data, "is_banned"),
            created_at=req_str(data, "created_at"),
            username=opt_str(data, "username"),
            first_name=opt_str(data, "first_name"),
            last_name=opt_str(data, "last_name"),
            class_id=optional(data, "class_id", as_int),
            class_name=opt_str(data, "class_name"),
            avatar_url=opt_str(data, "avatar_url"),
        )


@dataclass(frozen=True)
class OAuthAccount:
    provider: str
    provider_email: str | None

    @property
    def provider_label(self) -> str:
        return {"google": "Google", "gorkaapi": "GorkaAPI"}.get(self.provider, self.provider)

    @staticmethod
    def parse(value: Any) -> OAuthAccount:
        data = as_object(value)
        return OAuthAccount(req_str(data, "provider"), opt_str(data, "provider_email"))


@dataclass(frozen=True)
class UserDetails:
    user: User
    listing_count: int
    active_sessions: int
    oauth_accounts: tuple[OAuthAccount, ...]

    @staticmethod
    def parse(value: Any) -> UserDetails:
        # The API returns one flat object: the user's fields plus the counters.
        data = as_object(value)
        return UserDetails(
            user=User.parse(data),
            listing_count=req_int(data, "listing_count"),
            active_sessions=req_int(data, "active_sessions"),
            oauth_accounts=as_list(data.get("oauth_accounts"), OAuthAccount.parse),
        )


@dataclass(frozen=True)
class PublicPerson:
    """An author or a person in a report."""

    id: str
    email: str
    username: str | None
    is_banned: bool

    @property
    def display_name(self) -> str:
        return self.username or self.email

    @staticmethod
    def parse(value: Any) -> PublicPerson:
        data = as_object(value)
        return PublicPerson(
            req_str(data, "id"), req_str(data, "email"), opt_str(data, "username"), req_bool(data, "is_banned")
        )


@dataclass(frozen=True)
class SchoolClass:
    id: int
    name: str

    @staticmethod
    def parse(value: Any) -> SchoolClass:
        data = as_object(value)
        return SchoolClass(req_int(data, "id"), req_str(data, "name"))


# Listings

@dataclass(frozen=True)
class Listing:
    id: str
    name: str
    price: Decimal
    status: ListingStatus
    verification_note: str | None
    verification_attempts: int
    created_at: str
    # Kept as the raw server text: it must be sent back unchanged with a verdict.
    updated_at: str
    category_id: int
    category_name: str
    author: PublicPerson
    # Only present in lists.
    main_image: str | None

    @property
    def needs_manual_decision(self) -> bool:
        """The AI gives up after three attempts, so the listing stays pending until an admin decides."""
        return self.status is ListingStatus.PENDING and self.verification_attempts >= 3

    @staticmethod
    def parse(value: Any) -> Listing:
        data = as_object(value)
        return Listing(
            id=req_str(data, "id"),
            name=req_str(data, "name"),
            price=as_decimal(data.get("price")),
            status=req_enum(data, "status", ListingStatus),
            verification_note=opt_str(data, "verification_note"),
            verification_attempts=req_int(data, "verification_attempts"),
            created_at=req_str(data, "created_at"),
            updated_at=req_str(data, "updated_at"),
            category_id=req_int(data, "category_id"),
            category_name=req_str(data, "category_name"),
            author=PublicPerson.parse(data.get("author")),
            main_image=opt_str(data, "main_image"),
        )


@dataclass(frozen=True)
class ListingFilterValue:
    filter_id: int
    name: str
    value: str | Decimal | bool

    @property
    def label(self) -> str:
        if isinstance(self.value, bool):
            return "Tak" if self.value else "Nie"
        return format_number(self.value) if isinstance(self.value, Decimal) else self.value

    @staticmethod
    def parse(value: Any) -> ListingFilterValue:
        data = as_object(value)
        raw = data.get("value")
        # Text and bool first: `as_decimal` rejects everything that is not a number.
        parsed = raw if isinstance(raw, (str, bool)) else as_decimal(raw)
        return ListingFilterValue(req_int(data, "filter_id"), req_str(data, "name"), parsed)


@dataclass(frozen=True)
class ListingImage:
    url: str
    position: int

    @staticmethod
    def parse(value: Any) -> ListingImage:
        data = as_object(value)
        return ListingImage(req_str(data, "url"), req_int(data, "position"))


@dataclass(frozen=True)
class ListingDetails:
    listing: Listing
    description: str | None
    verification_finished_at: str | None
    filters: tuple[ListingFilterValue, ...]
    images: tuple[ListingImage, ...]

    @staticmethod
    def parse(value: Any) -> ListingDetails:
        data = as_object(value)
        images = as_list(data.get("images"), ListingImage.parse)
        return ListingDetails(
            listing=Listing.parse(data),
            description=opt_str(data, "description"),
            verification_finished_at=opt_str(data, "verification_finished_at"),
            filters=as_list(data.get("filters"), ListingFilterValue.parse),
            images=tuple(sorted(images, key=lambda image: image.position)),
        )


# Statistics

@dataclass(frozen=True)
class UserStats:
    uncreated_account: int
    unverified: int
    verified: int
    admin: int


@dataclass(frozen=True)
class ListingStats:
    pending: int
    processing: int
    accepted: int
    rejected: int


@dataclass(frozen=True)
class Stats:
    users: UserStats
    banned_users: int
    open_reports: int
    listings: ListingStats

    @staticmethod
    def parse(value: Any) -> Stats:
        data = as_object(value)
        users, listings = as_object(data.get("users")), as_object(data.get("listings"))
        return Stats(
            users=UserStats(*(req_int(users, state.value) for state in UserState)),
            banned_users=req_int(data, "banned_users"),
            open_reports=req_int(data, "open_reports"),
            listings=ListingStats(*(req_int(listings, status.value) for status in ListingStatus)),
        )
