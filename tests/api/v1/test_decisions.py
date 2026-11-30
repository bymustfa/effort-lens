"""GET /decisions, /decisions/export.csv and /decisions/{id}."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api.v1 import decisions
from effortlens.config import Secrets
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LLMLabels,
    ScoreResult,
    Signals,
)
from effortlens.db.models import AuditLog, Correction, Decision, Notification
from effortlens.db.session import SessionFactory, session_scope

CSRF = {"X-EffortLens-CSRF": "1"}
NOW = datetime.now(UTC)


def _result(ticket_id: str, ces: float) -> dict[str, Any]:
    return ScoreResult(
        ticket_id=ticket_id,
        ces=ces,
        breakdown={"base": 1.0, "customer_messages": 1.5, "transfers": 0.0, "impact": 2.0},
        signals=Signals(customer_message_count=3),
        labels=LLMLabels(
            category=Category.BILLING,
            business_impact=BusinessImpact.BLOCKED,
            frustration=1,
            customer_repeating_info=False,
            confidence=0.9,
            reason="Customer cannot pay.",
        ),
        uncertain=False,
        model="m",
        prompt_version="v1",
    ).model_dump(mode="json")


def _decision(ticket_id: str, ces: float | None, age_hours: float, **fields: Any) -> Decision:
    values: dict[str, Any] = {
        "ticket_id": ticket_id,
        "status": "scored" if ces is not None else "unscored",
        "mode": "shadow",
        "ces": ces,
        "uncertain": False,
        "category": "billing",
        "business_impact": "blocked",
        "confidence": 0.9,
        "result": _result(ticket_id, ces) if ces is not None else None,
        "model": "m",
        "prompt_version": "v1",
        "created_at": NOW - timedelta(hours=age_hours),
    }
    values.update(fields)
    return Decision(**values)


@pytest.fixture
def seeded(session_factory: SessionFactory) -> dict[str, int]:
    """T1 scored twice (3.0 then 6.0), T2 once (2.0, uncertain), T3 unscored."""
    with session_scope(session_factory) as s:
        old = _decision("T1", 3.0, 30)
        new = _decision("T1", 6.0, 20, escalation_reason="threshold")
        t2 = _decision("T2", 2.0, 10, uncertain=True, category="technical", mode="live")
        t3 = _decision("T3", None, 5, category=None, business_impact=None)
        s.add_all([old, new, t2, t3])
        s.flush()
        s.add(
            Notification(
                decision_id=new.id, ticket_id="T1", channel="#leads", score=6.0, reason="threshold"
            )
        )
        s.add(
            Correction(
                decision_id=new.id,
                ticket_id="T1",
                old_score=6.0,
                new_score=4.0,
                corrected_by="U1",
                origin="web",
                note="not so bad",
            )
        )
        return {"old": old.id, "new": new.id, "t2": t2.id, "t3": t3.id}


@pytest.fixture
def client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    return TestClient(app)


def _sign_in(client: TestClient, role: str = "viewer") -> None:
    resp = client.post("/api/v1/auth/dev-login", json={"role": role}, headers=CSRF)
    assert resp.status_code in (200, 204)


def test_every_route_needs_a_session(client: TestClient, seeded: dict[str, int]) -> None:
    assert client.get("/api/v1/decisions").status_code == 401
    assert client.get("/api/v1/decisions/export.csv").status_code == 401
    assert client.get(f"/api/v1/decisions/{seeded['new']}").status_code == 401


def test_list_shows_the_newest_decision_per_ticket(
    client: TestClient, seeded: dict[str, int]
) -> None:
    _sign_in(client)
    body = client.get("/api/v1/decisions").json()
    assert [(d["ticket_id"], d["id"]) for d in body["items"]] == [
        ("T3", seeded["t3"]),
        ("T2", seeded["t2"]),
        ("T1", seeded["new"]),
    ]
    assert body["next_cursor"] is None
    assert "result" not in body["items"][0]


def test_list_can_show_every_decision(client: TestClient, seeded: dict[str, int]) -> None:
    _sign_in(client)
    items = client.get("/api/v1/decisions", params={"all": True}).json()["items"]
    assert len(items) == 4


def test_filters(client: TestClient, seeded: dict[str, int]) -> None:
    _sign_in(client)

    def ids(**params: Any) -> list[str]:
        resp = client.get("/api/v1/decisions", params={"all": True, **params})
        assert resp.status_code == 200
        return sorted(d["ticket_id"] + ":" + str(d["ces"]) for d in resp.json()["items"])

    assert ids(mode="live") == ["T2:2.0"]
    assert ids(category="technical") == ["T2:2.0"]
    assert ids(impact="blocked") == ["T1:3.0", "T1:6.0", "T2:2.0"]
    assert ids(uncertain=True) == ["T2:2.0"]
    assert ids(min_ces=3, max_ces=5) == ["T1:3.0"]
    assert ids(ticket_id="T3") == ["T3:None"]
    assert ids(alerted=True) == ["T1:6.0"]
    assert ids(corrected=True) == ["T1:6.0"]
    assert ids(corrected=False, ticket_id="T1") == ["T1:3.0"]
    since = (NOW - timedelta(hours=12)).isoformat()
    assert ids(since=since) == ["T2:2.0", "T3:None"]
    assert client.get("/api/v1/decisions", params={"min_ces": 9}).status_code == 422


def test_filters_apply_to_the_newest_decision_only(
    client: TestClient, seeded: dict[str, int]
) -> None:
    _sign_in(client)
    # T1's 3.0 decision matches, but its newest one (6.0) does not.
    items = client.get("/api/v1/decisions", params={"max_ces": 4}).json()["items"]
    assert [d["ticket_id"] for d in items] == ["T2"]


def test_keyset_pagination(client: TestClient, seeded: dict[str, int]) -> None:
    _sign_in(client)
    first = client.get("/api/v1/decisions", params={"all": True, "limit": 3}).json()
    assert len(first["items"]) == 3 and first["next_cursor"]
    second = client.get(
        "/api/v1/decisions", params={"all": True, "limit": 3, "cursor": first["next_cursor"]}
    ).json()
    assert [d["id"] for d in second["items"]] == [seeded["old"]]
    assert second["next_cursor"] is None
    assert client.get("/api/v1/decisions", params={"cursor": "x!"}).status_code == 400


def test_csv_streams_the_filtered_rows_without_text(
    client: TestClient, seeded: dict[str, int], session_factory: SessionFactory
) -> None:
    with session_scope(session_factory) as s:
        s.add(_decision("=cmd", 4.0, 1, reason="secret customer words"))
    _sign_in(client)
    resp = client.get("/api/v1/decisions/export.csv", params={"all": True, "min_ces": 4})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(resp.text)))
    assert sorted(r["ticket_id"] for r in rows) == ["'=cmd", "T1"]
    assert "reason" not in rows[0]
    assert "secret customer words" not in resp.text


def test_detail_explains_the_score(client: TestClient, seeded: dict[str, int]) -> None:
    _sign_in(client)
    body = client.get(f"/api/v1/decisions/{seeded['new']}").json()
    assert body["decision"]["ces"] == 6.0
    assert body["threshold"] == 5.0
    assert body["uncapped_score"] == 4.5
    items = {i["key"]: i for i in body["breakdown"]}
    assert items["customer_messages"]["points"] == 1.5
    assert items["impact"]["label"] == "Business impact: blocked"
    assert items["transfers"]["points"] == 0.0
    assert body["signals"]["customer_message_count"] == 3
    assert body["labels"]["confidence"] == 0.9
    assert [d["id"] for d in body["other_decisions"]] == [seeded["old"]]
    assert body["corrections"][0]["note"] == "not so bad"
    assert body["notifications"][0]["channel"] == "#leads"


def test_detail_of_an_unscored_decision_has_no_breakdown(
    client: TestClient, seeded: dict[str, int]
) -> None:
    _sign_in(client)
    body = client.get(f"/api/v1/decisions/{seeded['t3']}").json()
    assert body["breakdown"] == [] and body["labels"] is None and body["uncapped_score"] is None


def test_detail_404(client: TestClient, seeded: dict[str, int]) -> None:
    _sign_in(client)
    assert client.get("/api/v1/decisions/99999").status_code == 404


def test_csv_export_is_audited_capped_and_rate_limited(
    client: TestClient,
    seeded: dict[str, int],
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(decisions, "EXPORT_MAX_ROWS", 2)
    monkeypatch.setattr(decisions._export_limiter, "limit", 2)
    _sign_in(client)
    resp = client.get("/api/v1/decisions/export.csv", params={"all": True})
    assert resp.status_code == 200
    assert len(list(csv.DictReader(io.StringIO(resp.text)))) == 2
    with session_scope(session_factory) as s:
        log = s.scalars(select(AuditLog).where(AuditLog.action == "decisions.export")).one()
        assert (log.action, log.target, log.after) == (
            "decisions.export",
            "decisions.csv",
            {"all": True},
        )
    assert client.get("/api/v1/decisions/export.csv").status_code == 200
    resp = client.get("/api/v1/decisions/export.csv")
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


def test_detail_error_text_is_for_admins_only(
    client: TestClient, session_factory: SessionFactory
) -> None:
    with session_scope(session_factory) as s:
        row = _decision("T9", None, 1, error="LLMUnavailable: http://10.0.0.5 refused")
        s.add(row)
        s.flush()
        did = row.id
    _sign_in(client, "lead")
    assert client.get(f"/api/v1/decisions/{did}").json()["error"] is None
    _sign_in(client, "admin")
    assert client.get(f"/api/v1/decisions/{did}").json()["error"].startswith("LLMUnavailable")
