"""Every endpoint of the admin API used by the app."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .api_client import APIClient
from .catalog import Catalog, CatalogFilter, Category
from .errors import APIError
from .filters import ListingFilter, ReportFilter, UserFilter
from .models import (
    JSONObject, Listing, ListingDetails, Me, Page, SchoolClass, Stats, User, UserDetails, UserState, Verdict, as_list,
)
from .reports import Report, ReportMessages, ReportStatus

_ADMIN = "/api/admin"
MESSAGE_PAGE_SIZE = 50


@dataclass(frozen=True)
class NewUser:
    email: str
    username: str
    first_name: str
    last_name: str
    class_id: int | None
    state: UserState


def _segment(identifier: str) -> str:
    # `quote` never encodes dots, but ".." as a path segment would lead to another endpoint.
    return quote(identifier, safe="-_", errors="replace").replace(".", "%2E")


def _present(values: Mapping[str, Any]) -> JSONObject:
    return {name: value for name, value in values.items() if value is not None}


def _first(errors: BaseExceptionGroup[APIError]) -> APIError:
    error = errors.exceptions[0]
    return _first(error) if isinstance(error, BaseExceptionGroup) else error


class AdminAPI:
    def __init__(self, client: APIClient) -> None:
        self.client = client

    async def me(self) -> Me:
        return await self.client.get("/api/user/me", Me.parse)

    async def classes(self) -> tuple[SchoolClass, ...]:
        return await self.client.get("/api/user/class", lambda value: as_list(value, SchoolClass.parse))

    async def stats(self) -> Stats:
        return await self.client.get(f"{_ADMIN}/stats", Stats.parse)

    # Users

    async def users(self, filter: UserFilter) -> Page[User]:
        return await self.client.get(f"{_ADMIN}/users", Page.parser(User.parse), filter.params)

    async def create_user(self, user: NewUser) -> UserDetails:
        body = _present({
            "email": user.email, "username": user.username, "first_name": user.first_name,
            "last_name": user.last_name, "class_id": user.class_id, "state": user.state.value,
        })
        return await self.client.send("POST", f"{_ADMIN}/users", body, UserDetails.parse)

    async def user(self, user_id: str) -> UserDetails:
        return await self.client.get(f"{_ADMIN}/users/{_segment(user_id)}", UserDetails.parse)

    async def set_state(self, user_id: str, state: UserState) -> UserDetails:
        path = f"{_ADMIN}/users/{_segment(user_id)}/state"
        return await self.client.send("PUT", path, {"state": state.value}, UserDetails.parse)

    async def ban(self, user_id: str) -> None:
        await self.client.send_empty("PUT", f"{_ADMIN}/users/{_segment(user_id)}/ban")

    async def unban(self, user_id: str) -> None:
        await self.client.send_empty("DELETE", f"{_ADMIN}/users/{_segment(user_id)}/ban")

    async def revoke_sessions(self, user_id: str) -> None:
        await self.client.send_empty("DELETE", f"{_ADMIN}/users/{_segment(user_id)}/sessions")

    # Listings

    async def listings(self, filter: ListingFilter) -> Page[Listing]:
        return await self.client.get(f"{_ADMIN}/listings", Page.parser(Listing.parse), filter.params)

    async def listing(self, listing_id: str) -> ListingDetails:
        return await self.client.get(f"{_ADMIN}/listings/{_segment(listing_id)}", ListingDetails.parse)

    async def decide(self, listing_id: str, verdict: Verdict, note: str | None, updated_at: str) -> ListingDetails:
        """`updated_at` must be the untouched text from the details the admin has seen."""
        path = f"{_ADMIN}/listings/{_segment(listing_id)}/verdict"
        body = _present({"status": verdict.value, "note": note, "updated_at": updated_at})
        return await self.client.send("PUT", path, body, ListingDetails.parse)

    async def delete_listing(self, listing_id: str) -> None:
        await self.client.send_empty("DELETE", f"{_ADMIN}/listings/{_segment(listing_id)}")

    # Reports

    async def reports(self, filter: ReportFilter) -> Page[Report]:
        return await self.client.get(f"{_ADMIN}/reports", Page.parser(Report.parse), filter.params)

    async def report(self, report_id: str) -> Report:
        return await self.client.get(f"{_ADMIN}/reports/{_segment(report_id)}", Report.parse)

    async def report_messages(self, report_id: str, before: int | None) -> ReportMessages:
        """The newest messages, or the ones before the given id; always oldest first."""
        query = [("limit", str(MESSAGE_PAGE_SIZE))]
        if before is not None:
            query.append(("before", str(before)))
        path = f"{_ADMIN}/reports/{_segment(report_id)}/messages"
        return await self.client.get(path, ReportMessages.parse, query)

    async def set_report_status(self, report_id: str, status: ReportStatus, note: str | None) -> Report:
        """Leaving out the note clears it."""
        path = f"{_ADMIN}/reports/{_segment(report_id)}/status"
        return await self.client.send("PUT", path, _present({"status": status.value, "note": note}), Report.parse)

    # Categories and filters

    async def catalog(self) -> Catalog:
        failure: APIError | None = None
        try:
            async with asyncio.TaskGroup() as group:
                categories = group.create_task(
                    self.client.get(f"{_ADMIN}/categories", lambda value: as_list(value, Category.parse))
                )
                filters = group.create_task(
                    self.client.get(f"{_ADMIN}/filters", lambda value: as_list(value, CatalogFilter.parse))
                )
        except* APIError as errors:
            failure = _first(errors)  # raised here, it would be wrapped in a group again
        if failure is not None:
            raise failure
        return Catalog(categories.result(), filters.result())
