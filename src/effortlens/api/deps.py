"""What request handlers may ask for.

Everything is read from `app.state`, which `create_app` fills in. Tests
build an app with their own state or use `app.dependency_overrides`.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast

from fastapi import Request
from sqlalchemy.orm import Session

from effortlens.config import AppConfig, Secrets
from effortlens.core.ports import TicketSource
from effortlens.db.session import SessionFactory, session_scope


def get_config(request: Request) -> AppConfig:
    return cast(AppConfig, request.app.state.config)


def get_secrets(request: Request) -> Secrets:
    return cast(Secrets, request.app.state.secrets)


def get_session_factory(request: Request) -> SessionFactory:
    return cast(SessionFactory, request.app.state.session_factory)


def get_session(request: Request) -> Iterator[Session]:
    """A session that commits when the handler returns normally."""
    with session_scope(get_session_factory(request)) as session:
        yield session


def get_source(request: Request) -> TicketSource:
    return cast(TicketSource, request.app.state.source)
