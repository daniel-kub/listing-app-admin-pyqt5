"""Polish formats that do not depend on the system locale."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal

NBSP = "\u00a0"
MISSING = "—"
_MONTHS = ("sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru")
_DATE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(\.[0-9]+)?")


def parse_date(text: str) -> datetime | None:
    """API dates are UTC without a trailing `Z` and with an optional fraction."""
    match = _DATE.fullmatch(text)
    if match is None:
        return None
    try:
        date = datetime.strptime(match[1], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return date + timedelta(seconds=float(match[2])) if match[2] else date


def format_date(text: str, zone: tzinfo | None = None) -> str:
    """Local time in Polish format. An unexpected format is shown as is rather than hidden."""
    date = parse_date(text)
    if date is None:
        return text
    try:
        local = date.astimezone(zone)
    except (OverflowError, ValueError, OSError):
        return text
    return f"{local.day} {_MONTHS[local.month - 1]} {local.year}, {local:%H:%M}"


def _localized(digits: str) -> str:
    """Adds the decimal comma and hard spaces. Polish does not group four-digit numbers."""
    sign = "-" if digits.startswith("-") else ""
    whole, _, fraction = digits.removeprefix("-").partition(".")
    if len(whole) > 4:
        whole = f"{int(whole):,}".replace(",", NBSP)
    return sign + whole + (f",{fraction}" if fraction else "")


def format_price(price: Decimal) -> str:
    return f"{_localized(format(price, '.2f'))}{NBSP}zł"


def format_number(number: Decimal | int) -> str:
    digits = format(Decimal(number), "f")
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".")
    return _localized("0" if digits == "-0" else digits)


def plural(count: int, one: str, few: str, many: str) -> str:
    """"1 ogłoszenie", "2 ogłoszenia", "5 ogłoszeń"."""
    if count == 1:
        form = one
    elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        form = few
    else:
        form = many
    return f"{count} {form}"


def plural_listings(count: int) -> str:
    return plural(count, "ogłoszenie", "ogłoszenia", "ogłoszeń")
