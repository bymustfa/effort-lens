"""POST /playground/score: score a ticket without saving, writing or sending anything."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from effortlens.adapters.llm.fake import FakeLLM
from effortlens.api import auth
from effortlens.api.app import create_app
from effortlens.api.v1 import playground
from effortlens.config import AppConfig, LLMConfig, Secrets
from effortlens.core.errors import (
    LLMInvalidOutput,
    LLMUnavailable,
    SourceUnavailable,
    TicketNotFound,
)
from effortlens.core.models import TicketHistory
from effortlens.db.models import Decision, Job, Notification
from effortlens.db.session import SessionFactory, session_scope

CSRF = {auth.CSRF_HEADER: "1"}
SECRET_TEXT = "my card is 4111 1111 1111 1111 and the store is completely down"


def _ticket(ticket_id: str = "555") -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "ticket_id": ticket_id,
        "subject": "POS down",
        "created_at": (now - timedelta(hours=30)).isoformat(),
        "comments": [
            {
                "id": "c1",
                "author_role": "customer",
                "body": SECRET_TEXT,
                "created_at": (now - timedelta(hours=30)).isoformat(),
            },
            {
                "id": "c2",
                "author_role": "customer",
                "body": "still nobody answered, this is unacceptable",
                "created_at": (now - timedelta(hours=5)).isoformat(),
            },
        ],
    }


class FakeSource:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        if self.error:
            raise self.error
        return TicketHistory.model_validate(_ticket(ticket_id))


@pytest.fixture(autouse=True)
def _reset_rate_limit() -> Iterator[None]:
    playground._limiter.clear()
    yield
    playground._limiter.clear()


@pytest.fixture
def make_client(
    make_secrets: Callable[..., Secrets], session_factory: SessionFactory
) -> Callable[..., TestClient]:
    def build(source: Any = None, role: str = "lead") -> TestClient:
        app = create_app(
            config=AppConfig(llm=LLMConfig(provider="fake")),
            secrets=make_secrets(effortlens_dev_login=True),
            session_factory=session_factory,
            source=source,
        )
        client = TestClient(app)
        assert (
            client.post("/api/v1/auth/dev-login", json={"role": role}, headers=CSRF).status_code
            == 200
        )
        return client

    return build


def test_requires_lead(make_client: Callable[..., TestClient]) -> None:
    assert (
        make_client(role="developer")
        .post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
        .status_code
        == 200
    )
    playground._limiter.clear()
    assert (
        make_client(role="viewer")
        .post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
        .status_code
        == 403
    )


def test_scores_a_pasted_ticket_without_ticket_text(
    make_client: Callable[..., TestClient], session_factory: SessionFactory
) -> None:
    client = make_client()
    resp = client.post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert 1 <= body["score"] <= 7
    assert body["ticket_id"] == "555"
    assert body["pii_masked"] is True
    assert body["model"] == "fake"
    assert body["cost_usd"] == 0.0
    assert set(body["breakdown"]) and body["labels"]["category"]
    assert body["escalation_reason"]
    assert body["would_escalate"] == bool(body["channels"])
    assert "4111" not in resp.text and "unacceptable" not in resp.text

    with session_scope(session_factory) as s:
        for model in (Decision, Notification, Job):
            assert s.scalar(select(func.count()).select_from(model)) == 0


def test_scores_by_ticket_id_through_the_source(make_client: Callable[..., TestClient]) -> None:
    client = make_client(FakeSource())
    resp = client.post("/api/v1/playground/score", json={"ticket_id": "777"}, headers=CSRF)
    assert resp.status_code == 200
    assert resp.json()["ticket_id"] == "777"


@pytest.mark.parametrize(
    ("error", "status"),
    [(TicketNotFound("x"), 404), (SourceUnavailable("x"), 502)],
)
def test_source_errors(
    make_client: Callable[..., TestClient], error: Exception, status: int
) -> None:
    client = make_client(FakeSource(error))
    resp = client.post("/api/v1/playground/score", json={"ticket_id": "1"}, headers=CSRF)
    assert resp.status_code == status


def test_ticket_id_without_a_source(make_client: Callable[..., TestClient]) -> None:
    resp = make_client(None).post("/api/v1/playground/score", json={"ticket_id": "1"}, headers=CSRF)
    assert resp.status_code == 503


@pytest.mark.parametrize("body", [{}, {"ticket_id": "1", "ticket": _ticket()}])
def test_exactly_one_input(make_client: Callable[..., TestClient], body: dict[str, Any]) -> None:
    resp = make_client(FakeSource()).post("/api/v1/playground/score", json=body, headers=CSRF)
    assert resp.status_code == 422


def test_rate_limit_is_five_per_minute_per_user(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    for _ in range(5):
        assert (
            client.post(
                "/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF
            ).status_code
            == 200
        )
    resp = client.post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


def test_rate_limit_window_expires(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client()
    for _ in range(5):
        client.post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
    monkeypatch.setattr(playground._limiter, "window_seconds", 0.0)
    assert (
        client.post(
            "/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF
        ).status_code
        == 200
    )


@pytest.mark.parametrize("error", [LLMUnavailable("down"), LLMInvalidOutput("bad")])
def test_model_failures_are_502(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    class Failing:
        def label(self, history: TicketHistory) -> Any:
            raise error

    monkeypatch.setattr(playground, "build_llm", lambda config, secrets: Failing())
    resp = make_client().post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
    assert resp.status_code == 502


def test_slow_model_times_out_with_504(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Slow(FakeLLM):
        def label(self, history: TicketHistory) -> Any:
            time.sleep(1.0)
            return super().label(history)

    monkeypatch.setattr(playground, "build_llm", lambda config, secrets: Slow())
    monkeypatch.setattr(playground, "TIMEOUT_GRACE_SECONDS", -29.9)  # 30s timeout -> 0.1s
    resp = make_client().post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
    assert resp.status_code == 504


def test_missing_llm_configuration_is_503(
    make_app: Callable[..., Any],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> None:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    client = TestClient(app)
    client.post("/api/v1/auth/dev-login", json={"role": "lead"}, headers=CSRF)
    resp = client.post("/api/v1/playground/score", json={"ticket": _ticket()}, headers=CSRF)
    assert resp.status_code == 503
