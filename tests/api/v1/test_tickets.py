"""GET /tickets/{id}/history: live fetch, masking, cache, unmasked audit."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api.app import create_app
from effortlens.api.v1 import tickets
from effortlens.config import AppConfig, Secrets
from effortlens.core.errors import SourceUnavailable, TicketNotFound
from effortlens.core.models import AuthorRole, Comment, TicketHistory
from effortlens.db.models import AuditLog, Decision
from effortlens.db.session import SessionFactory, session_scope

CSRF = {"X-EffortLens-CSRF": "1"}


class FakeSource:
    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        self.calls += 1
        if self.error:
            raise self.error
        return TicketHistory(
            ticket_id=ticket_id,
            subject="Refund for ayse@example.com",
            created_at=datetime(2026, 11, 2, tzinfo=UTC),
            url="https://zd.example/tickets/" + ticket_id,
            comments=[
                Comment(
                    id="c1",
                    author_role=AuthorRole.CUSTOMER,
                    body="Write to ayse@example.com please",
                    created_at=datetime(2026, 11, 2, 1, tzinfo=UTC),
                )
            ],
        )


@pytest.fixture(autouse=True)
def _clear_state() -> Iterator[None]:
    tickets._cache.clear()
    tickets._limiter.clear()
    yield
    tickets._cache.clear()
    tickets._limiter.clear()


@pytest.fixture(autouse=True)
def _decisions(session_factory: SessionFactory) -> None:
    """The ticket ids these tests ask for have been scored."""
    with session_scope(session_factory) as s:
        for ticket_id in ("1", "42", "43"):
            s.add(Decision(ticket_id=ticket_id, mode="live", ces=4.0))


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def client_for(
    make_secrets: Callable[..., Secrets], session_factory: SessionFactory, source: FakeSource
) -> Callable[[str], TestClient]:
    def build(role: str) -> TestClient:
        app = create_app(
            config=AppConfig(),
            secrets=make_secrets(effortlens_dev_login=True),
            session_factory=session_factory,
            source=source,
        )
        client = TestClient(app)
        resp = client.post("/api/v1/auth/dev-login", json={"role": role}, headers=CSRF)
        assert resp.status_code in (200, 204)
        return client

    return build


def test_history_needs_a_session(
    make_app: Callable[..., Any], session_factory: SessionFactory
) -> None:
    client = TestClient(make_app(session_factory=session_factory))
    assert client.get("/api/v1/tickets/1/history").status_code == 401


def test_history_is_masked_by_default(client_for: Callable[[str], TestClient]) -> None:
    resp = client_for("viewer").get("/api/v1/tickets/42/history")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert "ayse@example.com" not in resp.text
    assert body["comments"][0]["body"] == "Write to [EMAIL] please"
    assert body["url"] == "https://zd.example/tickets/42"


def test_masked_copy_is_cached_for_a_minute(
    client_for: Callable[[str], TestClient], source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_for("viewer")
    client.get("/api/v1/tickets/42/history")
    client.get("/api/v1/tickets/42/history")
    assert source.calls == 1
    client.get("/api/v1/tickets/43/history")
    assert source.calls == 2
    # Past the 60 s lifetime the source is asked again.
    real = tickets.time.monotonic
    monkeypatch.setattr(tickets.time, "monotonic", lambda: real() + tickets.CACHE_SECONDS + 1)
    client.get("/api/v1/tickets/42/history")
    assert source.calls == 3


def test_unmasked_needs_admin_and_refusals_are_audited(
    client_for: Callable[[str], TestClient], session_factory: SessionFactory
) -> None:
    for role in ("viewer", "lead"):
        resp = client_for(role).get("/api/v1/tickets/42/history", params={"unmasked": 1})
        assert resp.status_code == 403
    with session_scope(session_factory) as s:
        rows = list(s.scalars(select(AuditLog).where(AuditLog.action.startswith("tickets."))))
    assert [(r.action, r.target) for r in rows] == [("tickets.unmasked.refused", "42")] * 2


def test_unmasked_is_audited_and_never_cached(
    client_for: Callable[[str], TestClient], source: FakeSource, session_factory: SessionFactory
) -> None:
    admin = client_for("admin")
    resp = admin.get("/api/v1/tickets/42/history", params={"unmasked": 1})
    assert resp.status_code == 200
    assert resp.json()["comments"][0]["body"] == "Write to ayse@example.com please"
    with session_scope(session_factory) as s:
        rows = list(s.scalars(select(AuditLog).where(AuditLog.action == "tickets.unmasked")))
    assert [(r.action, r.target) for r in rows] == [("tickets.unmasked", "42")]
    # The unmasked copy did not land in the cache: the next default read is masked.
    masked = admin.get("/api/v1/tickets/42/history").json()
    assert "ayse@example.com" not in str(masked)
    assert source.calls == 2


def test_source_errors_map_to_http_codes(
    client_for: Callable[[str], TestClient], source: FakeSource
) -> None:
    client = client_for("viewer")
    source.error = TicketNotFound("x")
    assert client.get("/api/v1/tickets/1/history").status_code == 404
    source.error = SourceUnavailable("x")
    assert client.get("/api/v1/tickets/1/history").status_code == 502


def test_unknown_ticket_is_404_without_calling_the_source(
    client_for: Callable[[str], TestClient], source: FakeSource
) -> None:
    resp = client_for("viewer").get("/api/v1/tickets/999/history")
    assert resp.status_code == 404
    assert source.calls == 0


def test_history_is_rate_limited_per_user(
    client_for: Callable[[str], TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tickets._limiter, "limit", 3)
    client = client_for("viewer")
    for _ in range(3):
        assert client.get("/api/v1/tickets/42/history").status_code == 200
    resp = client.get("/api/v1/tickets/42/history")
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1
