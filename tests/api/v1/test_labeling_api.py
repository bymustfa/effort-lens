"""Gold labeling over HTTP: next ticket, saving labels, progress and agreement."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api import auth
from effortlens.config import Secrets
from effortlens.core.errors import SourceUnavailable, TicketNotFound
from effortlens.core.models import AuthorRole, Comment, TicketHistory
from effortlens.db.models import Correction, Decision, GoldLabel
from effortlens.db.session import SessionFactory, session_scope

pytestmark = pytest.mark.db

CSRF = {auth.CSRF_HEADER: "1"}
BASE = "/api/v1/labeling"
EMAIL = "jane.doe@example.com"
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


class FakeSource:
    def __init__(self) -> None:
        self.tickets: dict[str, TicketHistory] = {}
        self.error: Exception | None = None

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        if self.error is not None:
            raise self.error
        try:
            return self.tickets[ticket_id]
        except KeyError:
            raise TicketNotFound(ticket_id) from None


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def app(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
    source: FakeSource,
) -> FastAPI:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    app.state.source = source
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


def sign_in(client: TestClient, role: str = "lead", uid: str = "ULEAD") -> None:
    resp = client.post(
        "/api/v1/auth/dev-login", json={"role": role, "slack_user_id": uid}, headers=CSRF
    )
    assert resp.status_code == 200


@pytest.fixture
def add_ticket(source: FakeSource, session_factory: SessionFactory) -> Callable[..., int]:
    """A ticket in the source plus one scored decision for it; returns the decision id."""

    def _add(
        ticket_id: str,
        *,
        ces: float | None = 4.0,
        uncertain: bool = False,
        status: str = "scored",
        body: str = f"Please call me, my email is {EMAIL}",
        in_source: bool = True,
    ) -> int:
        if in_source:
            source.tickets[ticket_id] = TicketHistory(
                ticket_id=ticket_id,
                subject=f"Subject {ticket_id}",
                created_at=T0,
                comments=[
                    Comment(
                        id=f"{ticket_id}-c1",
                        author_role=AuthorRole.CUSTOMER,
                        body=body,
                        created_at=T0,
                        channel="email",
                    )
                ],
            )
        with session_scope(session_factory) as session:
            decision = Decision(
                ticket_id=ticket_id,
                mode="live",
                status=status,
                ces=ces,
                uncertain=uncertain,
                created_at=datetime.now(UTC) - timedelta(hours=1),
            )
            session.add(decision)
            session.flush()
            return decision.id

    return _add


def label(client: TestClient, ticket_id: str, effort: str, **extra: Any) -> Any:
    return client.post(
        f"{BASE}/labels", json={"ticket_id": ticket_id, "effort": effort, **extra}, headers=CSRF
    )


def test_roles_are_enforced(client: TestClient) -> None:
    assert client.get(f"{BASE}/next").status_code == 401
    sign_in(client, "viewer", "UV")
    assert client.get(f"{BASE}/next").status_code == 403
    assert client.get(f"{BASE}/progress").status_code == 403
    assert label(client, "1", "low").status_code == 403


def test_next_masks_the_text_and_hides_the_score(
    client: TestClient, add_ticket: Callable[..., int]
) -> None:
    did = add_ticket("1001", ces=5.5)
    sign_in(client)
    body = client.get(f"{BASE}/next").json()
    assert body["decision_id"] == did
    assert body["remaining"] == 1
    ticket = body["ticket"]
    assert ticket["ticket_id"] == "1001"
    assert EMAIL not in str(body)
    assert "5.5" not in str(body)
    assert "ces" not in body and "ces" not in ticket


def test_next_prefers_uncertain_then_skips_own_labels(
    client: TestClient, add_ticket: Callable[..., int]
) -> None:
    add_ticket("1")
    add_ticket("2", uncertain=True)
    add_ticket("3")
    sign_in(client)
    assert client.get(f"{BASE}/next").json()["ticket"]["ticket_id"] == "2"
    assert label(client, "2", "low").status_code == 200
    nxt = client.get(f"{BASE}/next").json()
    assert nxt["ticket"]["ticket_id"] != "2"
    assert nxt["remaining"] == 2


def test_labels_of_others_do_not_hide_a_ticket(
    client: TestClient, add_ticket: Callable[..., int]
) -> None:
    add_ticket("1")
    sign_in(client, "lead", "UA")
    assert label(client, "1", "high").status_code == 200
    assert client.get(f"{BASE}/next").json()["ticket"] is None
    client.post("/api/v1/auth/logout", headers=CSRF)
    sign_in(client, "lead", "UB")
    assert client.get(f"{BASE}/next").json()["ticket"]["ticket_id"] == "1"


def test_exclude_skips_tickets(client: TestClient, add_ticket: Callable[..., int]) -> None:
    add_ticket("1", uncertain=True)
    add_ticket("2")
    sign_in(client)
    resp = client.get(f"{BASE}/next", params={"exclude": ["1"]}).json()
    assert resp["ticket"]["ticket_id"] == "2"
    done = client.get(f"{BASE}/next", params={"exclude": ["1", "2"]}).json()
    assert done == {"ticket": None, "decision_id": None, "remaining": 0}
    resp = client.get(f"{BASE}/next", params={"exclude": ["1", "x" * 65]})
    assert resp.status_code == 422


def test_next_samples(
    client: TestClient, add_ticket: Callable[..., int], session_factory: SessionFactory
) -> None:
    first_id = add_ticket("1", ces=2.0)
    add_ticket("2", ces=5.1)
    add_ticket("3", ces=6.5, uncertain=True)
    with session_scope(session_factory) as session:
        session.add(
            Correction(
                decision_id=first_id,
                ticket_id="1",
                old_score=2.0,
                new_score=4.0,
                corrected_by="UX",
                origin="web",
            )
        )
    sign_in(client)

    def first(sample: str) -> str | None:
        ticket = client.get(f"{BASE}/next", params={"sample": sample}).json()["ticket"]
        return ticket["ticket_id"] if ticket else None

    assert first("uncertain") == "3"
    assert first("corrected") == "1"
    # The default escalation threshold is nearest to 5.1 here.
    assert first("borderline") == "2"
    assert first("random") in {"1", "2", "3"}


def test_next_without_a_source(app: FastAPI, client: TestClient) -> None:
    app.state.source = None
    sign_in(client)
    assert client.get(f"{BASE}/next").status_code == 503


def test_next_skips_a_ticket_gone_from_the_source(
    client: TestClient, add_ticket: Callable[..., int]
) -> None:
    add_ticket("1", uncertain=True, in_source=False)
    add_ticket("2")
    sign_in(client)
    assert client.get(f"{BASE}/next").json()["ticket"]["ticket_id"] == "2"


def test_next_source_down(
    client: TestClient, add_ticket: Callable[..., int], source: FakeSource
) -> None:
    add_ticket("1")
    source.error = SourceUnavailable("down")
    sign_in(client)
    assert client.get(f"{BASE}/next").status_code == 502


def test_save_label_upserts_per_labeler(
    client: TestClient, add_ticket: Callable[..., int], session_factory: SessionFactory
) -> None:
    did = add_ticket("1")
    sign_in(client, "lead", "UA")
    first = label(
        client,
        "1",
        "medium",
        score=3.5,
        category="billing",
        business_impact="degraded",
        decision_id=did,
    )
    assert first.status_code == 200
    assert first.json()["labeler"] == "UA"
    second = label(client, "1", "high")
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["effort"] == "high"
    assert second.json()["score"] is None
    assert second.json()["category"] is None
    sign_in(client, "lead", "UB")
    assert label(client, "1", "low").status_code == 200
    with session_scope(session_factory) as session:
        rows = session.scalars(select(GoldLabel)).all()
        assert sorted((r.labeler, r.effort) for r in rows) == [("UA", "high"), ("UB", "low")]


def test_save_label_validation(client: TestClient, add_ticket: Callable[..., int]) -> None:
    add_ticket("1")
    add_ticket("2")
    sign_in(client)
    assert label(client, "1", "huge").status_code == 422
    assert label(client, "1", "low", score=9).status_code == 422
    assert label(client, "1", "low", category="nope").status_code == 422
    other = add_ticket("3")
    assert label(client, "1", "low", decision_id=other).status_code == 422
    assert label(client, "1", "low", decision_id=999).status_code == 422


def test_progress_and_agreement(client: TestClient, add_ticket: Callable[..., int]) -> None:
    # Default threshold: ces >= it is high, below 3 is low.
    add_ticket("1", ces=6.9)
    add_ticket("2", ces=1.5)
    add_ticket("3", ces=4.0)
    sign_in(client, "lead", "UA")
    empty = client.get(f"{BASE}/progress").json()
    assert empty["labeled_by_me"] == 0
    assert empty["agreement"]["labeler_agreement"] is None
    assert empty["agreement"]["model_agreement"] is None

    label(client, "1", "high")
    label(client, "2", "high")
    label(client, "3", "medium")
    sign_in(client, "lead", "UB")
    label(client, "1", "high")
    label(client, "2", "low")

    body = client.get(f"{BASE}/progress").json()
    assert body["labeled_by_me"] == 2
    assert body["labeled_tickets"] == 3
    assert body["target"] > 0
    agreement = body["agreement"]
    assert agreement["shared_tickets"] == 2
    assert agreement["labeler_agreement"] == pytest.approx(0.5)
    # Five labels: UA high/high/medium vs model high/low/medium, UB high/low vs high/low.
    assert agreement["compared_with_model"] == 5
    assert agreement["model_agreement"] == pytest.approx(4 / 5)
