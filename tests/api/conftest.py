"""Fixtures for the HTTP tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from effortlens.api.app import create_app
from effortlens.api.v1 import corrections, decisions, playground, tickets
from effortlens.api.zendesk import compute_signature
from effortlens.config import AppConfig, Secrets
from effortlens.db.session import SessionFactory

WEBHOOK_SECRET = "test-secret"
BOT_EMAIL = "effortlens-bot@example.com"


def _make_secrets(**overrides: Any) -> Secrets:
    values: dict[str, Any] = {
        "zendesk_webhook_secret": WEBHOOK_SECRET,
        "zendesk_email": BOT_EMAIL,
    }
    values.update(overrides)
    return Secrets(_env_file=None, **values)  # type: ignore[call-arg]


def _build_app(
    *, secrets: Secrets | None = None, session_factory: SessionFactory | None = None
) -> FastAPI:
    return create_app(
        config=AppConfig(),
        secrets=secrets if secrets is not None else _make_secrets(),
        # An unbound factory: fine for tests that never reach the database.
        session_factory=session_factory or sessionmaker[Session](),
    )


def _signed_headers(
    body: bytes,
    *,
    secret: str = WEBHOOK_SECRET,
    timestamp: str | None = None,
    **extra: str,
) -> dict[str, str]:
    ts = timestamp or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "Content-Type": "application/json",
        "X-Zendesk-Webhook-Signature-Timestamp": ts,
        "X-Zendesk-Webhook-Signature": compute_signature(secret, ts, body),
        **extra,
    }


@pytest.fixture
def make_secrets() -> Callable[..., Secrets]:
    return _make_secrets


@pytest.fixture
def make_app() -> Callable[..., FastAPI]:
    return _build_app


@pytest.fixture
def sign() -> Callable[..., dict[str, str]]:
    """Headers that carry a valid Zendesk signature for `body`."""
    return _signed_headers


_LIMITERS = (
    playground._limiter,
    tickets._limiter,
    corrections._rescore_limiter,
    decisions._export_limiter,
)


@pytest.fixture(autouse=True)
def _clear_rate_limits() -> Iterator[None]:
    """Rate limiters are module globals: start and leave every test with none used."""
    for limiter in _LIMITERS:
        limiter.clear()
    yield
    for limiter in _LIMITERS:
        limiter.clear()
