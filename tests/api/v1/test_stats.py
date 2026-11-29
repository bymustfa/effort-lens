"""GET /stats/overview and /stats/score-distribution."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from effortlens.config import Secrets
from effortlens.db.models import Correction, Decision, Notification
from effortlens.db.session import SessionFactory, session_scope

CSRF = {"X-EffortLens-CSRF": "1"}
NOW = datetime.now(UTC)


def _decision(ticket_id: str, ces: float | None, age_hours: float, **fields: Any) -> Decision:
    values: dict[str, Any] = {
        "ticket_id": ticket_id,
        "status": "scored" if ces is not None else "unscored",
        "mode": "shadow",
        "ces": ces,
        "uncertain": False,
        "category": "billing",
        "business_impact": "blocked",
        "latency_ms": 1000,
        "cost_usd": 0.01,
        "created_at": NOW - timedelta(hours=age_hours),
    }
    values.update(fields)
    return Decision(**values)


@pytest.fixture
def seeded(session_factory: SessionFactory) -> None:
    with session_scope(session_factory) as s:
        a = _decision("A", 3.0, 2)
        b = _decision("A", 6.0, 1)  # newest of A
        c = _decision("B", 5.0, 30, category="technical", business_impact="none", uncertain=True)
        d = _decision("C", None, 3, category=None, business_impact=None)
        e = _decision("D", 6.5, 24 * 20)  # outside a 7-day window
        s.add_all([a, b, c, d, e])
        s.flush()
        s.add(
            Notification(
                decision_id=b.id, ticket_id="A", channel="#l", score=6.0, reason="threshold"
            )
        )
        s.add(
            Notification(
                decision_id=c.id, ticket_id="B", channel="#l", score=5.0, reason="threshold"
            )
        )
        s.add(
            Correction(
                decision_id=b.id,
                ticket_id="A",
                old_score=6.0,
                new_score=4.0,
                corrected_by="U1",
                origin="web",
            )
        )


@pytest.fixture
def client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    test_client = TestClient(app)
    resp = test_client.post("/api/v1/auth/dev-login", json={"role": "viewer"}, headers=CSRF)
    assert resp.status_code in (200, 204)
    return test_client


def test_stats_need_a_session(
    make_app: Callable[..., FastAPI], session_factory: SessionFactory
) -> None:
    anonymous = TestClient(make_app(session_factory=session_factory))
    assert anonymous.get("/api/v1/stats/overview").status_code == 401
    assert anonymous.get("/api/v1/stats/score-distribution").status_code == 401


def test_overview_counts_the_window(client: TestClient, seeded: None) -> None:
    body = client.get("/api/v1/stats/overview", params={"days": 7}).json()
    assert body["scored"] == 3 and body["unscored"] == 1
    assert body["threshold"] == 5.0 and body["mode"] == "dry-run"
    assert body["high_effort"] == 2  # 6.0 and 5.0
    assert body["uncertain"] == 1
    assert body["alerts_sent"] == 2
    assert body["cost_usd"] == pytest.approx(0.04)
    assert body["avg_latency_ms"] == 1000
    assert body["by_category"] == {"billing": 2, "technical": 1}
    assert body["by_impact"] == {"blocked": 2, "none": 1}
    assert {
        (r["category"], r["business_impact"], r["count"]) for r in body["category_by_impact"]
    } == {
        ("billing", "blocked", 2),
        ("technical", "none", 1),
    }
    assert len(body["trend"]) == 7
    assert sum(p["scored"] for p in body["trend"]) == 3
    assert [d["ticket_id"] for d in body["top_open"]] == ["A", "B"]
    assert body["top_open"][0]["ces"] == 6.0
    assert body["corrected_alert_share"] == 0.5
    assert body["avg_correction_delta"] == -2.0
    assert body["corrections"] == 1


def test_overview_window_is_adjustable(client: TestClient, seeded: None) -> None:
    body = client.get("/api/v1/stats/overview", params={"days": 30}).json()
    assert body["scored"] == 4
    assert client.get("/api/v1/stats/overview", params={"days": 0}).status_code == 422


def test_overview_of_an_empty_database(client: TestClient) -> None:
    body = client.get("/api/v1/stats/overview").json()
    assert body["scored"] == 0 and body["cost_usd"] == 0
    assert body["avg_latency_ms"] is None and body["corrected_alert_share"] is None
    assert body["top_open"] == []


def test_score_distribution_gives_raw_scores(client: TestClient, seeded: None) -> None:
    body = client.get("/api/v1/stats/score-distribution", params={"days": 30}).json()
    assert body["threshold"] == 5.0 and body["days"] == 30
    # Newest decision per ticket: A 6.0, B 5.0, D 6.5 (C is unscored).
    assert body["ces"] == [5.0, 6.0, 6.5]
    assert body["corrections"] == [{"ces": 6.0, "new_score": 4.0}]
    narrow = client.get("/api/v1/stats/score-distribution", params={"days": 7}).json()
    assert narrow["ces"] == [5.0, 6.0]
