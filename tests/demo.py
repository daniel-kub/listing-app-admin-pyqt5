"""A small in-memory server with one of everything, for UI tests and screenshots."""

from __future__ import annotations

import re
from typing import Any

from support import (
    NO_PROFILE, STATS, Call, Reply, category_json, coded, filter_json, listing_json, message_json, ok, page,
    person_json, report_json, user_json,
)

LONG = "Bardzo długa nazwa, która nie mieści się w jednej linii " * 2


def _users() -> list[dict[str, Any]]:
    return [
        user_json("u1", avatar_url="/media/avatars/1.webp", class_name="3a"),
        user_json("u2", state="verified", username="ola", first_name="Ola", last_name="Lis", email="ola@example.com"),
        user_json("u3", state="admin", username="szef", first_name="Ewa", last_name="Szef", email="ewa@example.com"),
        user_json("u4", is_banned=True, state="verified", first_name=LONG[:90], email="dlugi." * 9 + "@example.com"),
        user_json("u5", is_active=False, email="nowy@example.com", **NO_PROFILE),
        user_json("u6", is_active=False, is_banned=True, username="zly", email="zly@example.com"),
    ]


def _listings() -> list[dict[str, Any]]:
    return [
        listing_json("l1", main_image="/media/listings/a.webp", price=1234.5),
        listing_json("l2", name="Telefon", status="processing", verification_attempts=1, main_image=None),
        listing_json("l3", name="Plecak & piórnik", status="accepted", author=person_json("u2", username="ola")),
        listing_json("l4", name="Kosiarka", status="rejected", verification_note="Zabroniony przedmiot"),
        listing_json("l5", name=LONG, verification_attempts=3, author=person_json("u6", username="zly", is_banned=True)),
    ]


def _reports() -> list[dict[str, Any]]:
    handled = {"handled_at": "2026-12-22T18:00:00", "handled_by": person_json("me", email="admin@example.com")}
    listing = {"id": "l1", "name": "Rower"}
    return [
        report_json("r1", listing=listing),
        report_json("r2", target_type="listing", reason="scam", listing=listing, has_messages=False),
        report_json("r3", target_type="user", listing=None, has_messages=False, status="resolved", admin_note="Ok", **handled),
        report_json("r4", status="dismissed", reported_user=person_json("u6", username="zly", is_banned=True), **handled),
    ]


CATEGORIES = [
    category_json(1, name="Elektronika", selectable=False, filter_ids=[5]),
    category_json(2, name="Telefony", parent_id=1, listing_count=5, filter_ids=[6], inherited_filter_ids=[5]),
    category_json(3, name="Komputery", parent_id=1, listing_count=0, filter_ids=[], inherited_filter_ids=[5]),
    category_json(4, name="Sport i rekreacja", listing_count=2, filter_ids=[7]),
    category_json(5, name="Pusta", filter_ids=[]),
]
FILTERS = [
    filter_json(5),
    filter_json(6, name="Przebieg", definition={"type": "range", "unit": "km", "min": 0, "max": 12345.5}, category_ids=[2]),
    filter_json(7, name="Sprawny", definition={"type": "boolean"}, category_ids=[4], listing_count=0),
    filter_json(8, name="Kolor", definition={"type": "select", "options": ["biały", "czarny", "czerwony", "zielony", "niebieski"]}, category_ids=[]),
]


class Demo:
    def __init__(self) -> None:
        self.is_empty = False
        self.error: Reply | None = None
        self.users = {item["id"]: item for item in _users()}
        self.listings = {item["id"]: item for item in _listings()}
        self.reports = {item["id"]: item for item in _reports()}
        self.categories = [dict(item) for item in CATEGORIES]
        self.filters = [dict(item) for item in FILTERS]
        # Replaces the answer to one request, e.g. {("PUT", "/api/…"): coded(409, …)}.
        self.replies: dict[tuple[str, str], Reply] = {}

    def __call__(self, call: Call) -> Reply:
        if reply := self.replies.get((call.method, call.path)):
            return reply
        if self.error is not None:
            return self.error
        return self._change(call) if call.method != "GET" else self._get(call)

    def _get(self, call: Call) -> Reply:
        path = call.path.removeprefix("/api/admin/")
        lists = {"users": self.users, "listings": self.listings, "reports": self.reports}
        if path in lists:
            items = [] if self.is_empty else list(lists[path].values())
            if status := call.query.get("status"):
                items = [item for item in items if item["status"] == status]
            return page(*items, next_offset=20 if items and call.query.get("offset", "0") == "0" else None)
        if match := re.fullmatch(r"(users|listings|reports)/(\w+)", path):
            item = lists[match[1]].get(match[2])
            code = {"users": "USER", "listings": "LISTING", "reports": "REPORT"}[match[1]]
            return ok(item) if item else coded(404, f"{code}_NOT_FOUND")
        if path.endswith("/messages"):
            if self.is_empty:
                return ok({"items": [], "has_more": False})
            if "before" in call.query:
                return ok({"items": [message_json(1, "u2", body="Starsza")], "has_more": False})
            return ok({
                "items": [message_json(3, "u2", body="Nie"), message_json(4, "u1", body="Oddawaj pieniądze! " * 12)],
                "has_more": True,
            })
        if path == "stats":
            return ok(STATS)
        if path == "categories":
            return ok([] if self.is_empty else self.categories)
        if path == "filters":
            return ok([] if self.is_empty else self.filters)
        if call.path == "/api/user/class":
            return ok([{"id": 1, "name": "3a"}, {"id": 2, "name": "3b"}])
        raise AssertionError(f"Unexpected request: {call.method} {call.path}")

    def _change(self, call: Call) -> Reply:
        path = call.path.removeprefix("/api/admin/")
        if call.method == "DELETE":
            return Reply(204)
        if re.fullmatch(r"users/\w+/ban", path):
            return Reply(204)
        if match := re.fullmatch(r"users/(\w+)/state", path):
            return ok(self.users[match[1]] | call.json)
        if match := re.fullmatch(r"listings/(\w+)/\w+", path):
            return ok(self.listings[match[1]] | {"status": call.json["status"]})
        if match := re.fullmatch(r"reports/(\w+)/status", path):
            return ok(self.reports[match[1]] | {"status": call.json["status"], "admin_note": call.json.get("note")})
        if path == "users":
            return ok(self.users["u1"], 201)
        raise AssertionError(f"Unexpected request: {call.method} {call.path}")
