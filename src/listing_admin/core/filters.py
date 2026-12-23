"""List filters. They are part of the route, so they also know how to be saved."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .models import ListingStatus, UserState
from .reports import ReportStatus, ReportTarget

PAGE_SIZE = 20
MAX_QUERY_LENGTH = 100


class ListSort(Enum):
    NEWEST = "newest"
    OLDEST = "oldest"

    @property
    def label(self) -> str:
        return "Od najnowszych" if self is ListSort.NEWEST else "Od najstarszych"


def _trimmed(query: str) -> str | None:
    return query.strip()[:MAX_QUERY_LENGTH] or None


def _params(*pairs: tuple[str, str | None]) -> list[tuple[str, str]]:
    """Keeps only parameters that have a value: the API answers 422 to `?state=`."""
    return [(name, value) for name, value in pairs if value is not None]


def _value(choice: Enum | None) -> str | None:
    return None if choice is None else choice.value


@dataclass(frozen=True)
class UserFilter:
    query: str = ""
    state: UserState | None = None
    banned: bool | None = None
    offset: int = 0

    @property
    def is_filtering(self) -> bool:
        return _trimmed(self.query) is not None or self.state is not None or self.banned is not None

    @property
    def params(self) -> list[tuple[str, str]]:
        return _params(
            ("q", _trimmed(self.query)),
            ("state", _value(self.state)),
            ("banned", None if self.banned is None else str(self.banned).lower()),
            ("limit", str(PAGE_SIZE)),
            ("offset", str(self.offset)),
        )


@dataclass(frozen=True)
class ListingFilter:
    query: str = ""
    status: ListingStatus | None = None
    user_id: str | None = None
    # Author's name shown next to the filter; never sent to the API.
    user_label: str | None = None
    # None means the default order for the selected status.
    sort: ListSort | None = None
    offset: int = 0

    @property
    def effective_sort(self) -> ListSort:
        """Pending listings are a queue, so the ones waiting longest come first."""
        return self.sort or (ListSort.OLDEST if self.status is ListingStatus.PENDING else ListSort.NEWEST)

    @property
    def is_filtering(self) -> bool:
        return _trimmed(self.query) is not None or self.status is not None or self.user_id is not None

    @property
    def params(self) -> list[tuple[str, str]]:
        return _params(
            ("q", _trimmed(self.query)),
            ("status", _value(self.status)),
            ("user_id", self.user_id),
            ("sort", self.effective_sort.value),
            ("limit", str(PAGE_SIZE)),
            ("offset", str(self.offset)),
        )


@dataclass(frozen=True)
class ReportFilter:
    # Open reports by default; None means every status.
    status: ReportStatus | None = ReportStatus.OPEN
    target: ReportTarget | None = None
    # The reported person.
    user_id: str | None = None
    # Name shown next to the filter; never sent to the API.
    user_label: str | None = None
    # None means the default order for the selected status.
    sort: ListSort | None = None
    offset: int = 0

    @property
    def effective_sort(self) -> ListSort:
        """Open reports are a queue, so the ones waiting longest come first."""
        return self.sort or (ListSort.OLDEST if self.status is ReportStatus.OPEN else ListSort.NEWEST)

    @property
    def params(self) -> list[tuple[str, str]]:
        return _params(
            ("status", _value(self.status)),
            ("target_type", _value(self.target)),
            ("user_id", self.user_id),
            ("sort", self.effective_sort.value),
            ("limit", str(PAGE_SIZE)),
            ("offset", str(self.offset)),
        )
