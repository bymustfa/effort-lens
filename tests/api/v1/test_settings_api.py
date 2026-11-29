"""/api/v1/settings: read, save, mode switch, history, undo, simulate, live preview."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api import auth
from effortlens.config import AppConfig, Secrets
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LabelResult,
    LLMLabels,
    Signals,
)
from effortlens.core.scoring import compute_score
from effortlens.db.models import AuditLog, Decision, Setting
from effortlens.db.session import SessionFactory, session_scope

CSRF = {auth.CSRF_HEADER: "1"}


@pytest.fixture
def dev_client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    return TestClient(app)


def _login(client: TestClient, role: str) -> None:
    resp = client.post("/api/v1/auth/dev-login", json={"role": role}, headers=CSRF)
    assert resp.status_code == 200


def _escalation(**changes: Any) -> dict[str, Any]:
    data = AppConfig().escalation.model_dump(mode="json")
    data.update(changes)
    return data


def _result(ticket_id: str = "T1", messages: int = 3) -> dict[str, Any]:
    label = LabelResult(
        labels=LLMLabels(
            category=Category.BILLING,
            business_impact=BusinessImpact.BLOCKED,
            frustration=2,
            customer_repeating_info=False,
            confidence=0.9,
            reason="r",
        ),
        model="m",
        prompt_version="v1",
    )
    scored = compute_score(ticket_id, Signals(customer_message_count=messages), label, AppConfig())
    return scored.model_dump(mode="json")


def _add_decision(
    factory: SessionFactory,
    *,
    ticket_id: str = "T1",
    mode: str = "shadow",
    status: str = "scored",
    days_ago: float = 1,
    result: dict[str, Any] | None = None,
) -> None:
    with session_scope(factory) as s:
        s.add(
            Decision(
                ticket_id=ticket_id,
                status=status,
                mode=mode,
                result=result if result is not None else _result(ticket_id),
                created_at=datetime.now(UTC) - timedelta(days=days_ago),
            )
        )


# ---------------------------------------------------------------- read


def test_get_settings_defaults(dev_client: TestClient) -> None:
    _login(dev_client, "viewer")
    body = dev_client.get("/api/v1/settings").json()
    assert body["version"] == 0
    assert body["override"] == {}
    assert body["editable_keys"] == ["escalation", "mode", "weights"]
    assert body["effective"] == body["base"]
    assert body["effective"]["mode"] == "dry-run"
    assert set(body["readonly"]) == {"mask_pii", "llm", "source", "notifier", "ui"}


def test_roles_are_enforced(dev_client: TestClient) -> None:
    assert dev_client.get("/api/v1/settings").status_code == 401
    _login(dev_client, "viewer")
    assert dev_client.get("/api/v1/settings").status_code == 200
    assert (
        dev_client.put(
            "/api/v1/settings", json={"version": 0, "escalation": _escalation()}, headers=CSRF
        ).status_code
        == 403
    )
    assert dev_client.get("/api/v1/settings/history").status_code == 403
    assert dev_client.get("/api/v1/settings/live-preview").status_code == 403
    assert dev_client.post("/api/v1/settings/simulate", json={}, headers=CSRF).status_code == 403
    _login(dev_client, "lead")
    assert dev_client.post("/api/v1/settings/simulate", json={}, headers=CSRF).status_code == 200
    assert dev_client.get("/api/v1/settings/history").status_code == 403


# ---------------------------------------------------------------- save


def test_save_bumps_version_audits_and_needs_current_version(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    _login(dev_client, "admin")
    resp = dev_client.put(
        "/api/v1/settings",
        json={"version": 0, "escalation": _escalation(threshold=6.0)},
        headers=CSRF,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == 1
    assert body["effective"]["escalation"]["threshold"] == 6.0
    assert body["base"]["escalation"]["threshold"] == 5.0
    assert set(body["override"]) == {"escalation"}

    stale = dev_client.put(
        "/api/v1/settings",
        json={"version": 0, "escalation": _escalation(threshold=7.0)},
        headers=CSRF,
    )
    assert stale.status_code == 409

    ok = dev_client.put(
        "/api/v1/settings",
        json={"version": 1, "escalation": _escalation(threshold=7.0)},
        headers=CSRF,
    )
    assert ok.json()["version"] == 2

    with session_scope(session_factory) as s:
        entries = list(s.scalars(select(AuditLog).order_by(AuditLog.id)))
        assert [e.action for e in entries if e.target == "settings"] == [
            "settings.update",
            "settings.update",
        ]
        assert entries[-1].before is not None
        assert entries[-1].before["escalation"]["threshold"] == 6.0


def test_save_rejects_empty_and_invalid(dev_client: TestClient) -> None:
    _login(dev_client, "admin")
    assert dev_client.put("/api/v1/settings", json={"version": 0}, headers=CSRF).status_code == 422
    bad = dev_client.put(
        "/api/v1/settings",
        json={"version": 0, "escalation": {"threshold": 5.0, "nonsense": 1}},
        headers=CSRF,
    )
    assert bad.status_code == 422
    assert dev_client.get("/api/v1/settings").json()["version"] == 0


def test_saving_weights_keeps_mode_override(dev_client: TestClient) -> None:
    _login(dev_client, "admin")
    dev_client.put("/api/v1/settings/mode", json={"version": 0, "mode": "shadow"}, headers=CSRF)
    weights = AppConfig().weights.model_dump(mode="json")
    weights["reopen"] = 2.0
    body = dev_client.put(
        "/api/v1/settings", json={"version": 1, "weights": weights}, headers=CSRF
    ).json()
    assert body["effective"]["mode"] == "shadow"
    assert body["effective"]["weights"]["reopen"] == 2.0


# ---------------------------------------------------------------- mode


def test_live_needs_typed_confirmation(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    _login(dev_client, "admin")
    for confirm in (None, "yes", "LIVE"):
        resp = dev_client.put(
            "/api/v1/settings/mode",
            json={"version": 0, "mode": "live", "confirm": confirm},
            headers=CSRF,
        )
        assert resp.status_code == 422
    assert dev_client.get("/api/v1/settings").json()["version"] == 0

    ok = dev_client.put(
        "/api/v1/settings/mode",
        json={"version": 0, "mode": "live", "confirm": "live"},
        headers=CSRF,
    )
    assert ok.status_code == 200
    assert ok.json()["effective"]["mode"] == "live"
    with session_scope(session_factory) as s:
        assert s.scalars(select(AuditLog.action).where(AuditLog.target == "settings")).all() == [
            "settings.mode"
        ]

    # Leaving live needs no confirmation; staying put is rejected.
    same = dev_client.put(
        "/api/v1/settings/mode", json={"version": 1, "mode": "live"}, headers=CSRF
    )
    assert same.status_code == 400
    back = dev_client.put(
        "/api/v1/settings/mode", json={"version": 1, "mode": "dry-run"}, headers=CSRF
    )
    assert back.json()["effective"]["mode"] == "dry-run"


def test_mode_version_conflict(dev_client: TestClient) -> None:
    _login(dev_client, "admin")
    resp = dev_client.put(
        "/api/v1/settings/mode", json={"version": 3, "mode": "shadow"}, headers=CSRF
    )
    assert resp.status_code == 409


# ---------------------------------------------------------------- history and undo


def test_history_and_undo(dev_client: TestClient, session_factory: SessionFactory) -> None:
    _login(dev_client, "admin")
    dev_client.put(
        "/api/v1/settings",
        json={"version": 0, "escalation": _escalation(threshold=6.0)},
        headers=CSRF,
    )
    dev_client.put("/api/v1/settings/mode", json={"version": 1, "mode": "shadow"}, headers=CSRF)

    page = dev_client.get("/api/v1/settings/history").json()
    assert [e["action"] for e in page["items"]] == ["settings.mode", "settings.update"]
    assert page["items"][0]["changed"] == ["mode"]
    assert page["items"][1]["before"] is None
    assert page["next_cursor"] is None

    small = dev_client.get("/api/v1/settings/history", params={"limit": 1}).json()
    assert len(small["items"]) == 1 and small["next_cursor"]

    mode_entry = page["items"][0]["id"]
    undone = dev_client.post(
        f"/api/v1/settings/history/{mode_entry}/undo", json={"version": 2}, headers=CSRF
    )
    assert undone.status_code == 200
    assert undone.json()["version"] == 3
    assert undone.json()["effective"]["mode"] == "dry-run"
    assert undone.json()["effective"]["escalation"]["threshold"] == 6.0

    # Undoing the very first save removes all overrides.
    first = page["items"][1]["id"]
    reset = dev_client.post(
        f"/api/v1/settings/history/{first}/undo", json={"version": 3}, headers=CSRF
    ).json()
    assert reset["override"] == {}
    assert reset["effective"] == reset["base"]

    actions = dev_client.get("/api/v1/settings/history").json()["items"]
    assert [e["action"] for e in actions[:2]] == ["settings.undo", "settings.undo"]

    with session_scope(session_factory) as s:
        assert s.scalars(select(Setting.version)).one() == 4


def test_undo_errors(dev_client: TestClient) -> None:
    _login(dev_client, "admin")
    assert (
        dev_client.post(
            "/api/v1/settings/history/999/undo", json={"version": 0}, headers=CSRF
        ).status_code
        == 404
    )
    dev_client.put("/api/v1/settings/mode", json={"version": 0, "mode": "shadow"}, headers=CSRF)
    dev_client.put(
        "/api/v1/settings/mode",
        json={"version": 1, "mode": "live", "confirm": "live"},
        headers=CSRF,
    )
    dev_client.put("/api/v1/settings/mode", json={"version": 2, "mode": "dry-run"}, headers=CSRF)
    entries = dev_client.get("/api/v1/settings/history").json()["items"]
    # The last entry went live -> dry-run; undoing it returns to live and must be confirmed.
    needs = dev_client.post(
        f"/api/v1/settings/history/{entries[0]['id']}/undo", json={"version": 3}, headers=CSRF
    )
    assert needs.status_code == 422
    stale = dev_client.post(
        f"/api/v1/settings/history/{entries[0]['id']}/undo",
        json={"version": 1, "confirm": "live"},
        headers=CSRF,
    )
    assert stale.status_code == 409
    done = dev_client.post(
        f"/api/v1/settings/history/{entries[0]['id']}/undo",
        json={"version": 3, "confirm": "live"},
        headers=CSRF,
    )
    assert done.json()["effective"]["mode"] == "live"


# ---------------------------------------------------------------- simulate


def test_simulate_shows_changes_and_writes_nothing(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    _add_decision(session_factory, ticket_id="T1", days_ago=2)
    _add_decision(session_factory, ticket_id="T2", days_ago=1)
    _add_decision(session_factory, ticket_id="T3", status="unscored", result={}, days_ago=1)
    _add_decision(session_factory, ticket_id="T4", days_ago=40)  # outside the window
    _login(dev_client, "lead")

    resp = dev_client.post(
        "/api/v1/settings/simulate",
        json={"escalation": _escalation(threshold=7.0)},
        headers=CSRF,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["days"] == 30
    assert body["summary"]["evaluated"] == 2
    assert body["summary"]["no_longer_alerting"] == 2
    assert body["summary"]["alerts_before"] == 2
    assert body["summary"]["alerts_after"] == 0
    assert body["skipped_unscored"] == 1
    assert body["truncated"] is False
    assert {c["ticket_id"] for c in body["changes"]} == {"T1", "T2"}
    assert "reason" in body["changes"][0]["before"]
    assert body["changes"][0]["before"]["notify"] is True
    assert body["changes"][0]["after"]["notify"] is False

    wide = dev_client.post(
        "/api/v1/settings/simulate",
        json={"escalation": _escalation(threshold=7.0), "days": 60},
        headers=CSRF,
    ).json()
    assert wide["summary"]["evaluated"] == 3

    with session_scope(session_factory) as s:
        assert s.scalars(select(Setting)).first() is None
        assert s.scalars(select(AuditLog).where(AuditLog.target == "settings")).first() is None


def test_simulate_score_change_and_validation(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    _add_decision(session_factory)
    _login(dev_client, "lead")
    weights = AppConfig().weights.model_dump(mode="json")
    weights["customer_messages"] = 0.0
    body = dev_client.post(
        "/api/v1/settings/simulate", json={"weights": weights}, headers=CSRF
    ).json()
    assert body["summary"]["score_changed"] == 1
    change = body["changes"][0]
    assert change["after"]["ces"] < change["before"]["ces"]

    assert (
        dev_client.post("/api/v1/settings/simulate", json={"days": 0}, headers=CSRF).status_code
        == 422
    )
    empty = dev_client.post("/api/v1/settings/simulate", json={}, headers=CSRF).json()
    assert empty["changes"] == []


# ---------------------------------------------------------------- live preview


def test_live_preview_counts_shadow_alerts_per_channel(
    dev_client: TestClient, session_factory: SessionFactory
) -> None:
    _add_decision(session_factory, ticket_id="T1", mode="shadow", days_ago=1)
    _add_decision(session_factory, ticket_id="T2", mode="shadow", days_ago=2)
    _add_decision(session_factory, ticket_id="T3", mode="dry-run", days_ago=1)
    _add_decision(session_factory, ticket_id="T4", mode="shadow", days_ago=10)
    _login(dev_client, "admin")
    dev_client.put(
        "/api/v1/settings",
        json={"version": 0, "escalation": _escalation(routes={"billing": "#billing"})},
        headers=CSRF,
    )
    body = dev_client.get("/api/v1/settings/live-preview").json()
    assert body["days"] == 7
    assert body["shadow_decisions"] == 2
    assert body["would_alert"] == 2
    assert body["by_channel"] == {"#billing": 2}
