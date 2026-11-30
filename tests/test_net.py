"""Loopback checks used for the dev-login guard and the session cookie."""

from __future__ import annotations

import pytest

from effortlens.net import is_local_url, is_loopback


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.8.0.1", "::1", "[::1]"])
def test_loopback_hosts(host: str) -> None:
    assert is_loopback(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "10.0.0.5", "effort.example", ""])
def test_other_hosts(host: str) -> None:
    assert not is_loopback(host)


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:8000", True),
        ("http://127.0.0.1:5173/", True),
        ("http://[::1]:8000", True),
        ("https://effort.example", False),
        ("http://effort.internal:8000", False),
        ("http://localhost.effort.example", False),
        ("not a url", False),
    ],
)
def test_is_local_url(url: str, local: bool) -> None:
    assert is_local_url(url) is local
