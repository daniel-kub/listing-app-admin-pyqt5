"""Server address and the description of this device."""

from __future__ import annotations

import ipaddress
import re
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import simplejson

DEFAULT_URL = "http://localhost:8000"
APP_ID = "pl.listingapp.admin.pyqt"
# Written next to the package by scripts/build_app.py.
BUNDLED_FILE = Path(__file__).resolve().parent.parent / "bundled_config.json"

_LOCAL_NETWORKS = [
    ipaddress.ip_network(network)
    for network in (
        "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
        "::1/128", "fc00::/7", "fe80::/10",
    )
]


class AddressProblem(Enum):
    INVALID = "Ustaw BACKEND_URL na pełny adres, np. https://example.com."
    INSECURE = "Poza siecią lokalną wymagany jest HTTPS."


@dataclass(frozen=True)
class Device:
    name: str
    type: str


def current_device() -> Device:
    """The only place that describes this device to the server.

    "macos" is the value used by the original app. The values expected for other systems are not
    part of the API contract, so a plain system name is sent there.
    """
    name, kind = {
        "darwin": ("macOS", "macos"),
        "win32": ("Windows", "windows"),
    }.get(sys.platform, ("Linux", "linux"))
    return Device(name=f"Panel administracyjny na {name}"[:100], type=kind)


def bundled_url() -> str | None:
    """The address built into the packaged app, if any."""
    try:
        value = simplejson.loads(BUNDLED_FILE.read_text(encoding="utf-8")).get("backend_url")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def resolve_server(environment: str | None, bundled: str | None) -> str | AddressProblem:
    """`BACKEND_URL` from the environment wins over the address built into the app."""
    candidates = ((text or "").strip() for text in (environment, bundled))
    return parse_server(next((text for text in candidates if text), DEFAULT_URL))


def parse_server(text: str) -> str | AddressProblem:
    if re.search(r"[\s\\?#@]", text):
        return AddressProblem.INVALID
    try:
        parts = urlsplit(text)
        host, _ = parts.hostname, parts.port  # `port` raises for a malformed one
        httpx.URL(text)
    except (ValueError, httpx.InvalidURL):
        return AddressProblem.INVALID
    if parts.scheme not in ("http", "https") or not host:
        return AddressProblem.INVALID
    if parts.scheme == "http" and not _is_local(host):
        return AddressProblem.INSECURE
    return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"


def _is_local(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # A bare number, also hexadecimal, is an IPv4 address in disguise and not a local name.
        if re.fullmatch(r"0x[0-9a-f]*|[0-9]+", host):
            return False
        return "." not in host or host.endswith(".local")
    return any(address in network for network in _LOCAL_NETWORKS if network.version == address.version)
