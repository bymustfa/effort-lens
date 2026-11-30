"""Corrections, the uncertain queue, rescore and the audit log over HTTP."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api import auth
from effortlens.api.v1 import corrections
from effortlens.config import Secrets
from effortlens.db.models import AuditLog, Decision, Job, JobKind
from effortlens.db.session import SessionFactory, session_scope

pytestmark = pytest.mark.db

CSRF = {auth.CSRF_HEADER: "1"}
BASE = "/api/v1/corrections"


class FakeSource:
    def __init__(self) -> None:
        self.corrections: list[dict[str, Any]] = []

    def write_correction(self, ticket_id: str, **kwargs: Any) -> None:
        self.corrections.append({"ticket_id": ticket_id, **kwargs})


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
    source: FakeSource,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    app.state.source = source
    return TestClient(app)


def sign_in(client: TestClient, role: str, uid: str = "ULEAD") -> None:
    resp = client.post(
        "/api/v1/auth/dev-login", json={"role": role, "slack_user_id": uid}, headers=CSRF
    )
    assert resp.status_code == 200


@pytest.fixture
def add_decision(session_factory: SessionFactory) -> Callable[..., int]:
    def _add(
        ticket_id: str = "1001",
        *,
        ces: float | None = 4.0,
        uncertain: bool = False,
        category: str = "billing",
        age_hours: float = 1,
    ) -> int:
        with session_scope(session_factory) as session:
            decision = Decision(
                ticket_id=ticket_id,
                mode="live",
                ces=ces,
                uncertain=uncertain,
                category=category,
                business_impact="degraded",
                created_at=datetime.now(UTC) - timedelta(hours=age_hours),
            )
            session.add(decision)
            session.flush()
            return decision.id

    return _add


def test_roles_are_enforced(client: TestClient, add_decision: Callable[..., int]) -> None:
    did = add_decision()
    assert client.get(BASE).status_code == 401
    sign_in(client, "viewer", "UV")
    assert client.get(BASE).status_code == 403
    assert client.get(f"{BASE}/uncertain").status_code == 403
    assert (
        client.post(f"{BASE}/decisions/{did}", json={"confirm": True}, headers=CSRF).status_code
        == 403
    )
    assert client.post(f"{BASE}/tickets/1001/rescore", headers=CSRF).status_code == 403
    sign_in(client, "lead", "UL")
    assert client.get(f"{BASE}/audit").status_code == 403
    sign_in(client, "admin", "UA")
    assert client.get(f"{BASE}/audit").status_code == 200


def test_web_correction_goes_through_apply_correction(
    client: TestClient,
    add_decision: Callable[..., int],
    session_factory: SessionFactory,
    source: FakeSource,
) -> None:
    did = add_decision()
    sign_in(client, "lead", "U123")
    resp = client.post(
        f"{BASE}/decisions/{did}",
        json={"score": 6.5, "note": "angry", "category": "hardware", "business_impact": "blocked"},
        headers=CSRF,
    )
    assert resp.status_code == 201
    body = resp.json()
    assert (body["old_score"], body["new_score"], body["origin"]) == (4.0, 6.5, "web")
    assert (body["corrected_by"], body["note"]) == ("Developer (U123)", "angry")
    assert source.corrections == [
        {
            "ticket_id": "1001",
            "old_score": 4.0,
            "new_score": 6.5,
            "corrected_by": "Developer (U123)",
        }
    ]
    with session_scope(session_factory) as session:
        audit = session.scalars(
            select(AuditLog).where(AuditLog.action == "corrections.labels")
        ).one()
        assert audit.after == {"category": "hardware", "business_impact": "blocked"}


def test_confirm_stores_agreement_without_writing_to_source(
    client: TestClient, add_decision: Callable[..., int], source: FakeSource
) -> None:
    did = add_decision()
    sign_in(client, "lead")
    resp = client.post(f"{BASE}/decisions/{did}", json={"confirm": True}, headers=CSRF)
    assert resp.status_code == 201
    assert resp.json()["old_score"] == resp.json()["new_score"] == 4.0
    assert source.corrections == []


@pytest.mark.parametrize(
    "payload", [{}, {"score": 5, "confirm": True}, {"score": 9}, {"score": 0.5}]
)
def test_invalid_correction_bodies(
    client: TestClient, add_decision: Callable[..., int], payload: dict[str, Any]
) -> None:
    did = add_decision()
    sign_in(client, "lead")
    assert client.post(f"{BASE}/decisions/{did}", json=payload, headers=CSRF).status_code == 422


def test_unknown_and_unscored_decisions(
    client: TestClient, add_decision: Callable[..., int]
) -> None:
    sign_in(client, "lead")
    assert (
        client.post(f"{BASE}/decisions/999", json={"confirm": True}, headers=CSRF).status_code
        == 404
    )
    unscored = add_decision("2002", ces=None)
    assert (
        client.post(f"{BASE}/decisions/{unscored}", json={"score": 3}, headers=CSRF).status_code
        == 422
    )


def test_uncertain_queue_lists_latest_unresolved_oldest_first(
    client: TestClient, add_decision: Callable[..., int]
) -> None:
    old = add_decision("A", uncertain=True, age_hours=5)
    add_decision("B", uncertain=True, age_hours=3)  # superseded below
    newer_b = add_decision("B", uncertain=True, age_hours=2)
    resolved = add_decision("C", uncertain=True, age_hours=4)
    add_decision("D", uncertain=False, age_hours=1)
    sign_in(client, "lead")
    client.post(f"{BASE}/decisions/{resolved}", json={"confirm": True}, headers=CSRF)

    page = client.get(f"{BASE}/uncertain").json()
    assert [d["id"] for d in page["items"]] == [old, newer_b]
    assert "text" not in page["items"][0]

    first = client.get(f"{BASE}/uncertain", params={"limit": 1}).json()
    assert [d["id"] for d in first["items"]] == [old]
    second = client.get(
        f"{BASE}/uncertain", params={"limit": 1, "cursor": first["next_cursor"]}
    ).json()
    assert [d["id"] for d in second["items"]] == [newer_b]
    assert second["next_cursor"] is None

    stats = client.get(f"{BASE}/uncertain/stats").json()
    assert stats["count"] == 2
    assert 2.5 < stats["avg_wait_hours"] < 3.6


def test_resolve_high_alert_saves_correction_and_queues_notify(
    client: TestClient, add_decision: Callable[..., int], session_factory: SessionFactory
) -> None:
    did = add_decision(ces=3.2, uncertain=True)
    sign_in(client, "lead", "UL1")
    resp = client.post(
        f"{BASE}/decisions/{did}/resolve", json={"action": "high_alert"}, headers=CSRF
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["notify_queued"] is True
    assert body["correction"]["new_score"] == 5.0  # the default alert threshold
    assert body["correction"]["origin"] == "web"
    with session_scope(session_factory) as session:
        job = session.scalars(select(Job)).one()
        assert (job.kind, job.ticket_id) == (JobKind.NOTIFY, "1001")
        assert job.payload == {"decision_id": did, "requested_by": "UL1"}
    assert client.get(f"{BASE}/uncertain").json()["items"] == []
    # Resolving twice is refused.
    again = client.post(f"{BASE}/decisions/{did}/resolve", json={"action": "normal"}, headers=CSRF)
    assert again.status_code == 409


def test_resolve_normal_and_score(client: TestClient, add_decision: Callable[..., int]) -> None:
    high = add_decision("A", ces=6.0, uncertain=True)
    low = add_decision("B", ces=2.0, uncertain=True)
    manual = add_decision("C", ces=2.0, uncertain=True)
    sign_in(client, "lead")
    normal = client.post(
        f"{BASE}/decisions/{high}/resolve", json={"action": "normal"}, headers=CSRF
    )
    assert normal.json()["correction"]["new_score"] == 4.0
    assert normal.json()["notify_queued"] is False
    kept = client.post(f"{BASE}/decisions/{low}/resolve", json={"action": "normal"}, headers=CSRF)
    assert kept.json()["correction"]["new_score"] == 2.0
    scored = client.post(
        f"{BASE}/decisions/{manual}/resolve", json={"action": "score", "score": 6.1}, headers=CSRF
    )
    assert scored.json()["correction"]["new_score"] == 6.1
    bad = client.post(f"{BASE}/decisions/{manual}/resolve", json={"action": "score"}, headers=CSRF)
    assert bad.status_code == 422


def test_resolve_refuses_decisions_outside_the_queue(
    client: TestClient, add_decision: Callable[..., int]
) -> None:
    did = add_decision(uncertain=False)
    sign_in(client, "lead")
    resp = client.post(f"{BASE}/decisions/{did}/resolve", json={"action": "normal"}, headers=CSRF)
    assert resp.status_code == 409


def test_rescore_enqueues_a_score_job(
    client: TestClient, add_decision: Callable[..., int], session_factory: SessionFactory
) -> None:
    add_decision()
    sign_in(client, "lead")
    resp = client.post(f"{BASE}/tickets/1001/rescore", headers=CSRF)
    assert resp.status_code == 202
    assert resp.json()["queued"] is True
    with session_scope(session_factory) as session:
        job = session.scalars(select(Job)).one()
        assert (job.kind, job.ticket_id, job.event_id) == (
            JobKind.SCORE,
            "1001",
            resp.json()["event_id"],
        )
        assert job.event_id.startswith("rescore-")
        audit = session.scalars(
            select(AuditLog).where(AuditLog.action == "decisions.rescore")
        ).one()
        assert (audit.target, audit.after["event_id"]) == ("1001", resp.json()["event_id"])
    assert client.post(f"{BASE}/tickets/nope/rescore", headers=CSRF).status_code == 404


def test_rescore_is_rate_limited_per_user(
    client: TestClient, add_decision: Callable[..., int], monkeypatch: pytest.MonkeyPatch
) -> None:
    add_decision()
    monkeypatch.setattr(corrections._rescore_limiter, "limit", 2)
    sign_in(client, "lead")
    for _ in range(2):
        assert client.post(f"{BASE}/tickets/1001/rescore", headers=CSRF).status_code == 202
    resp = client.post(f"{BASE}/tickets/1001/rescore", headers=CSRF)
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


def test_list_filters_and_paging(client: TestClient, add_decision: Callable[..., int]) -> None:
    a = add_decision("A", ces=3.0, category="billing")
    b = add_decision("B", ces=5.0, category="hardware")
    sign_in(client, "lead", "UL")
    client.post(f"{BASE}/decisions/{a}", json={"score": 5}, headers=CSRF)
    client.post(f"{BASE}/decisions/{b}", json={"score": 2}, headers=CSRF)
    client.post(f"{BASE}/decisions/{b}", json={"confirm": True}, headers=CSRF)

    everything = client.get(BASE).json()
    assert len(everything["items"]) == 3
    assert everything["items"][0]["decision_id"] == b  # newest first
    assert [
        c["ticket_id"] for c in client.get(BASE, params={"ticket_id": "A"}).json()["items"]
    ] == ["A"]
    assert client.get(BASE, params={"origin": "slack"}).json()["items"] == []
    assert len(client.get(BASE, params={"corrected_by": "Developer (UL)"}).json()["items"]) == 3
    # The bare Slack id finds the labelled rows too, but not a mere prefix of it.
    assert len(client.get(BASE, params={"corrected_by": "UL"}).json()["items"]) == 3
    assert client.get(BASE, params={"corrected_by": "U"}).json()["items"] == []
    first = client.get(BASE, params={"limit": 2}).json()
    rest = client.get(BASE, params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert len(first["items"]) == 2 and len(rest["items"]) == 1 and rest["next_cursor"] is None
    assert client.get(BASE, params={"cursor": "garbage"}).status_code == 400

    summary = client.get(f"{BASE}/summary").json()
    assert (summary["total"], summary["raised"], summary["lowered"], summary["confirmed"]) == (
        3,
        1,
        1,
        1,
    )
    assert {c["key"]: c["count"] for c in summary["by_category"]} == {"hardware": 2, "billing": 1}
    assert summary["by_user"] == [{"key": "Developer (UL)", "count": 3}]


def test_audit_log_filters(client: TestClient, session_factory: SessionFactory) -> None:
    with session_scope(session_factory) as session:
        session.add(AuditLog(actor="UA", action="settings", target="settings", after={"x": 1}))
        session.add(AuditLog(actor="UB", action="users.role", target="U9"))
    sign_in(client, "admin", "UADM")
    items = client.get(f"{BASE}/audit").json()["items"]
    # The dev sign-in itself is not audited when the role already matches; the
    # role change to admin is.
    assert {i["action"] for i in items} >= {"settings", "users.role"}
    only = client.get(f"{BASE}/audit", params={"action": "settings"}).json()["items"]
    assert [i["actor"] for i in only] == ["UA"]
    assert [
        i["action"] for i in client.get(f"{BASE}/audit", params={"actor": "UB"}).json()["items"]
    ] == ["users.role"]
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert client.get(f"{BASE}/audit", params={"from": future}).json()["items"] == []


def test_audit_date_range_includes_both_ends(
    client: TestClient, session_factory: SessionFactory
) -> None:
    at = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    with session_scope(session_factory) as session:
        session.add(AuditLog(actor="UA", action="settings", target="settings", created_at=at))
    sign_in(client, "admin", "UADM")
    params = {"action": "settings", "from": at.isoformat(), "to": at.isoformat()}
    assert [i["actor"] for i in client.get(f"{BASE}/audit", params=params).json()["items"]] == [
        "UA"
    ]
