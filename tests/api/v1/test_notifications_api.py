"""GET /notifications: history of sent alerts, filters and paging."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from effortlens.api import auth
from effortlens.config import Secrets
from effortlens.db.models import Decision, Notification
from effortlens.db.session import SessionFactory, session_scope

CSRF = {auth.CSRF_HEADER: "1"}
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


@pytest.fixture
def client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    return TestClient(app)


@pytest.fixture
def seeded(session_factory: SessionFactory) -> None:
    rows = [
        ("1001", "#support-leads", 5.5, "threshold", 0),
        ("1001", "#support-leads", 6.7, "rescore", 1),
        ("1002", "#support-hardware", 5.2, "threshold", 2),
        ("1003", "#support-leads", 6.0, "always_notify", 3),
    ]
    with session_scope(session_factory) as s:
        for ticket, channel, score, reason, day in rows:
            decision = Decision(ticket_id=ticket, mode="live", ces=score, created_at=T0)
            s.add(decision)
            s.flush()
            s.add(
                Notification(
                    decision_id=decision.id,
                    ticket_id=ticket,
                    channel=channel,
                    message_ref=f"C1:{day}",
                    score=score,
                    reason=reason,
                    created_at=T0 + timedelta(days=day),
                )
            )


def _sign_in(client: TestClient, role: str = "viewer") -> None:
    assert (
        client.post("/api/v1/auth/dev-login", json={"role": role}, headers=CSRF).status_code == 200
    )


def test_requires_sign_in(client: TestClient) -> None:
    assert client.get("/api/v1/notifications").status_code == 401


def test_list_newest_first_with_decision_link(client: TestClient, seeded: None) -> None:
    _sign_in(client)
    body = client.get("/api/v1/notifications").json()
    assert [n["ticket_id"] for n in body["items"]] == ["1003", "1002", "1001", "1001"]
    first = body["items"][0]
    assert set(first) == {
        "id",
        "decision_id",
        "ticket_id",
        "channel",
        "message_ref",
        "score",
        "reason",
        "created_at",
    }
    assert first["decision_id"] > 0
    assert body["next_cursor"] is None


def test_filters(client: TestClient, seeded: None) -> None:
    _sign_in(client)
    by_channel = client.get("/api/v1/notifications", params={"channel": "#support-leads"}).json()
    assert len(by_channel["items"]) == 3
    by_ticket = client.get("/api/v1/notifications", params={"ticket_id": "1001"}).json()
    assert [n["reason"] for n in by_ticket["items"]] == ["rescore", "threshold"]
    window = client.get(
        "/api/v1/notifications",
        params={
            "from": (T0 + timedelta(days=1)).isoformat(),
            "to": (T0 + timedelta(days=2)).isoformat(),
        },
    ).json()
    assert [n["ticket_id"] for n in window["items"]] == ["1002", "1001"]


def test_paging(client: TestClient, seeded: None) -> None:
    _sign_in(client)
    first = client.get("/api/v1/notifications", params={"limit": 3}).json()
    assert len(first["items"]) == 3
    rest = client.get(
        "/api/v1/notifications", params={"limit": 3, "cursor": first["next_cursor"]}
    ).json()
    assert [n["ticket_id"] for n in rest["items"]] == ["1001"]
    assert rest["next_cursor"] is None
