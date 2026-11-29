"""Shared fixtures.

Database tests get a private, throwaway database per test session, so
several test runs can share one Postgres without stepping on each other.
They are skipped when Postgres is not reachable (`docker compose up -d`).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from effortlens.core.models import AuthorRole, Comment, TicketHistory
from effortlens.db.models import Base
from effortlens.db.session import SessionFactory, make_session_factory

ADMIN_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://effortlens:effortlens@localhost:54329/effortlens_test",
)

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    name = f"effortlens_test_{uuid.uuid4().hex[:10]}"
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    except OperationalError:
        pytest.skip("Postgres is not reachable; run `docker compose up -d`")
    eng = create_engine(make_url(ADMIN_URL).set(database=name))
    Base.metadata.create_all(eng)
    try:
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> Iterator[SessionFactory]:
    """A session factory on an empty database."""
    yield make_session_factory(engine)
    with engine.begin() as conn:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def session(session_factory: SessionFactory) -> Iterator[Session]:
    with session_factory() as s:
        yield s


@pytest.fixture
def make_history() -> Callable[..., TicketHistory]:
    """Build a TicketHistory from a compact script.

    messages: list of (role, body) or (role, body, hours_after_T0).
    Without explicit hours, messages are one hour apart starting at T0.
    """

    def _make(
        messages: list[tuple[Any, ...]] | None = None,
        *,
        ticket_id: str = "1001",
        subject: str = "Card reader keeps disconnecting",
        **fields: Any,
    ) -> TicketHistory:
        comments = []
        for i, msg in enumerate(messages or [("customer", "The reader will not pair.")]):
            role, body = msg[0], msg[1]
            hours = msg[2] if len(msg) > 2 else i
            comments.append(
                Comment(
                    id=f"c{i + 1}",
                    author_role=AuthorRole(role),
                    body=body,
                    created_at=T0 + timedelta(hours=hours),
                    channel=msg[3] if len(msg) > 3 else "email",
                )
            )
        return TicketHistory(
            ticket_id=ticket_id,
            subject=subject,
            created_at=T0,
            requester_id="u1",
            comments=comments,
            **fields,
        )

    return _make
