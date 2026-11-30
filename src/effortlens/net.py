"""Small network helpers shared by the CLI and the HTTP app."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


def is_loopback(host: str) -> bool:
    """True for "localhost" and loopback addresses (IPv6 may be in brackets)."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def is_local_url(url: str) -> bool:
    """True when the URL points at this machine."""
    return is_loopback(urlsplit(url).hostname or "")
