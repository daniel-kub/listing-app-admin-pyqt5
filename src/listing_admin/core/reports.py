"""Reports sent by users and the conversations attached to them."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from .models import PublicPerson, as_list, as_object, opt_str, optional, req_bool, req_enum, req_int, req_str


class ReportStatus(Enum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"

    @property
    def label(self) -> str:
        return {
            ReportStatus.OPEN: "Otwarte",
            ReportStatus.RESOLVED: "Rozwiązane",
            ReportStatus.DISMISSED: "Odrzucone",
        }[self]


class ReportTarget(Enum):
    USER = "user"
    LISTING = "listing"
    CONVERSATION = "conversation"

    @property
    def label(self) -> str:
        return {
            ReportTarget.USER: "Osoba",
            ReportTarget.LISTING: "Ogłoszenie",
            ReportTarget.CONVERSATION: "Rozmowa",
        }[self]


class ReportReason(Enum):
    SPAM = "spam"
    SCAM = "scam"
    HARASSMENT = "harassment"
    INAPPROPRIATE = "inappropriate"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {
            ReportReason.SPAM: "Spam",
            ReportReason.SCAM: "Oszustwo",
            ReportReason.HARASSMENT: "Nękanie",
            ReportReason.INAPPROPRIATE: "Nieodpowiednie treści",
            ReportReason.OTHER: "Inne",
        }[self]


@dataclass(frozen=True)
class ReportHandler:
    id: str
    email: str

    @staticmethod
    def parse(value: Any) -> ReportHandler:
        data = as_object(value)
        return ReportHandler(req_str(data, "id"), req_str(data, "email"))


@dataclass(frozen=True)
class ReportedListing:
    # None means the listing has been deleted.
    id: str | None
    name: str

    @staticmethod
    def parse(value: Any) -> ReportedListing:
        data = as_object(value)
        return ReportedListing(opt_str(data, "id"), req_str(data, "name"))


@dataclass(frozen=True)
class Report:
    id: str
    target_type: ReportTarget
    reason: ReportReason
    description: str | None
    status: ReportStatus
    admin_note: str | None
    created_at: str
    handled_at: str | None
    handled_by: ReportHandler | None
    reporter: PublicPerson
    # The person, the author of the listing or the other side of the conversation.
    reported_user: PublicPerson
    listing: ReportedListing | None
    has_messages: bool

    @property
    def title(self) -> str:
        if self.target_type is ReportTarget.LISTING:
            return self.listing.name if self.listing else ReportTarget.LISTING.label
        return self.reported_user.display_name

    @staticmethod
    def parse(value: Any) -> Report:
        data = as_object(value)
        return Report(
            id=req_str(data, "id"),
            target_type=req_enum(data, "target_type", ReportTarget),
            reason=req_enum(data, "reason", ReportReason),
            description=opt_str(data, "description"),
            status=req_enum(data, "status", ReportStatus),
            admin_note=opt_str(data, "admin_note"),
            created_at=req_str(data, "created_at"),
            handled_at=opt_str(data, "handled_at"),
            handled_by=optional(data, "handled_by", ReportHandler.parse),
            reporter=PublicPerson.parse(data.get("reporter")),
            reported_user=PublicPerson.parse(data.get("reported_user")),
            listing=optional(data, "listing", ReportedListing.parse),
            has_messages=req_bool(data, "has_messages"),
        )


@dataclass(frozen=True)
class ReportMessage:
    id: int
    body: str
    created_at: str
    sender_id: str
    sender_username: str | None

    @staticmethod
    def parse(value: Any) -> ReportMessage:
        data = as_object(value)
        sender = as_object(data.get("sender"))
        return ReportMessage(
            req_int(data, "id"), req_str(data, "body"), req_str(data, "created_at"),
            req_str(sender, "id"), opt_str(sender, "username"),
        )


@dataclass(frozen=True)
class ReportMessages:
    items: tuple[ReportMessage, ...]
    has_more: bool

    @staticmethod
    def parse(value: Any) -> ReportMessages:
        data = as_object(value)
        return ReportMessages(as_list(data.get("items"), ReportMessage.parse), req_bool(data, "has_more"))
