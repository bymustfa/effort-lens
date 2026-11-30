"""Evaluation runs over HTTP: list, detail, compare, cost estimate and start."""

from __future__ import annotations

import json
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
    AuthorRole,
    BusinessImpact,
    Category,
    Comment,
    LabelResult,
    LLMLabels,
    TicketHistory,
)
from effortlens.db.models import AuditLog, Decision, EvalRun, EvalRunStatus, Job, JobKind
from effortlens.db.session import SessionFactory, session_scope
from effortlens.eval.backtest import run_backtest
from effortlens.eval.dataset import GoldLabel
from effortlens.eval.report import to_json

pytestmark = pytest.mark.db

CSRF = {auth.CSRF_HEADER: "1"}
BASE = "/api/v1/eval"
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


class StubLLM:
    """Calls a ticket high when its subject says "down", or every ticket if `all_high`."""

    def __init__(self, model: str, *, all_high: bool = False) -> None:
        self.model = model
        self.all_high = all_high

    def label(self, history: TicketHistory) -> LabelResult:
        high = self.all_high or "down" in history.subject
        labels = LLMLabels(
            category=Category.HARDWARE if high else Category.BILLING,
            business_impact=BusinessImpact.BLOCKED if high else BusinessImpact.NONE,
            frustration=3 if high else 0,
            customer_repeating_info=high,
            confidence=0.9,
            reason="Stub.",
        )
        return LabelResult(
            labels=labels,
            model=self.model,
            prompt_version="v1",
            latency_ms=100,
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.002,
        )


def _ticket(ticket_id: str, subject: str) -> TicketHistory:
    comments = [
        Comment(
            id=f"{ticket_id}-c{i}",
            author_role=AuthorRole.CUSTOMER,
            body=subject,
            created_at=T0 + timedelta(minutes=10 * i),
            channel="email",
        )
        for i in range(3)
    ]
    return TicketHistory(ticket_id=ticket_id, subject=subject, created_at=T0, comments=comments)


def make_report(model: str, *, all_high: bool = False) -> dict[str, Any]:
    tickets = [
        _ticket("t-down", "terminal down"),
        _ticket("t-invoice", "invoice copy"),
        _ticket("t-other", "question"),
    ]
    labels = [
        GoldLabel.model_validate(
            {"ticket_id": "t-down", "effort": "high", "gold_ces": 7, "category": "hardware"}
        ),
        GoldLabel.model_validate(
            {"ticket_id": "t-invoice", "effort": "low", "gold_ces": 1, "category": "billing"}
        ),
        GoldLabel.model_validate(
            {"ticket_id": "t-other", "effort": "low", "gold_ces": 1, "category": "billing"}
        ),
    ]
    report = run_backtest(tickets, labels, StubLLM(model, all_high=all_high), AppConfig())
    return json.loads(to_json(report))


@pytest.fixture
def client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    return TestClient(app)


def sign_in(client: TestClient, role: str, uid: str = "UEVAL") -> None:
    resp = client.post(
        "/api/v1/auth/dev-login", json={"role": role, "slack_user_id": uid}, headers=CSRF
    )
    assert resp.status_code == 200


@pytest.fixture
def add_run(session_factory: SessionFactory) -> Callable[..., int]:
    def _add(
        *,
        model: str = "model-a",
        provider: str = "anthropic",
        report: dict[str, Any] | None = None,
        status: str | None = None,
        age_hours: float = 1,
    ) -> int:
        with session_scope(session_factory) as session:
            run = EvalRun(
                status=status or (EvalRunStatus.DONE if report else EvalRunStatus.PENDING),
                dataset="demo",
                provider=provider,
                model=model,
                prompt_version="v1",
                runs=1,
                tickets=report["tickets"] if report else None,
                cost_usd=report["total_cost_usd"] if report else None,
                report=report,
                created_at=datetime.now(UTC) - timedelta(hours=age_hours),
            )
            session.add(run)
            session.flush()
            return run.id

    return _add


def test_roles_are_enforced(client: TestClient) -> None:
    assert client.get(f"{BASE}/runs").status_code == 401
    sign_in(client, "viewer")
    assert client.get(f"{BASE}/runs").status_code == 200
    assert client.get(f"{BASE}/options").status_code == 403
    resp = client.post(f"{BASE}/runs", json={"dry": True}, headers=CSRF)
    assert resp.status_code == 403
    sign_in(client, "lead")
    assert client.post(f"{BASE}/runs", json={"dry": True}, headers=CSRF).status_code == 403


def test_list_runs_has_headline_numbers_and_no_report(
    client: TestClient, add_run: Callable[..., int]
) -> None:
    done = add_run(model="model-a", report=make_report("model-a"), age_hours=2)
    pending = add_run(model="model-b", age_hours=1)
    sign_in(client, "viewer")
    items = client.get(f"{BASE}/runs").json()["items"]
    assert [i["id"] for i in items] == [pending, done]
    assert items[0]["precision"] is None
    assert items[1]["precision"] == 1.0
    assert items[1]["recall"] == 1.0
    assert items[1]["f1"] == 1.0
    assert items[1]["mean_latency_ms"] == 100
    assert all("report" not in i for i in items)


def test_list_runs_paginates(client: TestClient, add_run: Callable[..., int]) -> None:
    ids = [add_run(age_hours=h) for h in (5, 4, 3)]
    sign_in(client, "viewer")
    first = client.get(f"{BASE}/runs", params={"limit": 2}).json()
    assert [i["id"] for i in first["items"]] == [ids[2], ids[1]]
    assert first["next_cursor"]
    rest = client.get(f"{BASE}/runs", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert [i["id"] for i in rest["items"]] == [ids[0]]
    assert rest["next_cursor"] is None


def test_run_detail(client: TestClient, add_run: Callable[..., int]) -> None:
    rid = add_run(report=make_report("model-a"))
    pending = add_run()
    sign_in(client, "viewer")
    body = client.get(f"{BASE}/runs/{rid}").json()
    assert body["id"] == rid
    assert body["report"]["tickets"] == 3
    assert body["report"]["high"]["f1"] == 1.0
    names = {t["name"] for t in body["targets"]}
    assert names
    assert all(t["passed"] in (True, False, None) for t in body["targets"])
    empty = client.get(f"{BASE}/runs/{pending}").json()
    assert empty["report"] is None
    assert empty["targets"] == []
    assert client.get(f"{BASE}/runs/9999").status_code == 404


def test_compare_runs(client: TestClient, add_run: Callable[..., int]) -> None:
    a = add_run(model="model-a", report=make_report("model-a"))
    b = add_run(model="model-b", report=make_report("model-b", all_high=True))
    sign_in(client, "viewer")
    body = client.get(f"{BASE}/compare", params={"ids": [a, b]}).json()
    assert [r["id"] for r in body["runs"]] == [a, b]
    assert body["runs"][0]["precision"] == 1.0
    assert body["runs"][1]["precision"] < 1.0
    assert body["runs"][0]["model"] == "model-a"
    assert body["shared_tickets"] == 3
    assert body["disagreement_count"] == 2
    ids = {d["ticket_id"] for d in body["disagreements"]}
    assert ids == {"t-invoice", "t-other"}
    verdict = body["disagreements"][0]["verdicts"]
    assert [v["run_id"] for v in verdict] == [a, b]
    assert [v["correct"] for v in verdict] == [True, False]


def test_compare_validation(client: TestClient, add_run: Callable[..., int]) -> None:
    a = add_run(report=make_report("model-a"))
    pending = add_run()
    sign_in(client, "viewer")
    assert client.get(f"{BASE}/compare", params={"ids": [a]}).status_code == 422
    assert client.get(f"{BASE}/compare", params={"ids": [a, a]}).status_code == 422
    assert client.get(f"{BASE}/compare", params={"ids": [a, 9999]}).status_code == 404
    assert client.get(f"{BASE}/compare", params={"ids": [a, pending]}).status_code == 409


def test_options(client: TestClient) -> None:
    sign_in(client, "admin")
    body = client.get(f"{BASE}/options").json()
    assert "anthropic" in body["providers"]
    assert body["default_model"]
    sizes = {d["id"]: d["tickets"] for d in body["datasets"]}
    assert sizes["demo"] > 0
    assert sizes["gold"] == 0


def add_decisions(session_factory: SessionFactory, model: str, costs: list[float]) -> None:
    with session_scope(session_factory) as session:
        for i, cost in enumerate(costs):
            session.add(Decision(ticket_id=str(i), mode="live", model=model, cost_usd=cost))


def test_dry_run_estimates_from_recent_costs(
    client: TestClient, session_factory: SessionFactory
) -> None:
    add_decisions(session_factory, "model-a", [0.01, 0.03])
    sign_in(client, "admin")
    resp = client.post(
        f"{BASE}/runs",
        json={"dry": True, "model": "model-a", "limit": 10, "runs": 2},
        headers=CSRF,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["dry"] is True
    assert body["run"] is None
    est = body["estimate"]
    assert est["tickets"] == 10
    assert est["calls"] == 20
    assert est["sample_size"] == 2
    assert est["unit_cost_usd"] == pytest.approx(0.02)
    assert est["total_usd"] == pytest.approx(0.4)
    with session_scope(session_factory) as session:
        assert session.scalars(select(EvalRun)).all() == []
        assert session.scalars(select(Job)).all() == []


def test_dry_run_unknown_cost(client: TestClient) -> None:
    sign_in(client, "admin")
    resp = client.post(
        f"{BASE}/runs", json={"dry": True, "model": "never-used", "limit": 5}, headers=CSRF
    )
    est = resp.json()["estimate"]
    assert est["unit_cost_usd"] is None
    assert est["total_usd"] is None
    assert est["tickets"] == 5


def test_dry_run_empty_gold_dataset(client: TestClient) -> None:
    sign_in(client, "admin")
    resp = client.post(f"{BASE}/runs", json={"dry": True, "dataset": "gold"}, headers=CSRF)
    assert resp.status_code == 400


def test_start_run_creates_run_job_and_audit(
    client: TestClient, session_factory: SessionFactory
) -> None:
    sign_in(client, "admin", "UADM")
    resp = client.post(
        f"{BASE}/runs",
        json={"provider": "ollama", "model": "llama", "prompt_version": "v2", "limit": 7},
        headers=CSRF,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["dry"] is False
    run = body["run"]
    assert run["status"] == "pending"
    assert run["provider"] == "ollama"
    assert run["model"] == "llama"
    assert run["prompt_version"] == "v2"
    assert run["tickets"] == 7
    with session_scope(session_factory) as session:
        stored = session.get(EvalRun, run["id"])
        assert stored is not None
        assert stored.dataset == "demo"
        jobs = session.scalars(select(Job)).all()
        assert [(j.kind, j.ticket_id, j.payload) for j in jobs] == [
            (JobKind.EVAL, None, {"eval_run_id": run["id"]})
        ]
        audit = session.scalars(select(AuditLog).where(AuditLog.action == "eval.start")).one()
        assert audit.target == f"eval_run:{run['id']}"
        assert audit.after is not None
        assert audit.after["model"] == "llama"


def test_start_run_needs_the_provider_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, session_factory: SessionFactory
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    sign_in(client, "admin")
    resp = client.post(f"{BASE}/runs", json={"provider": "anthropic"}, headers=CSRF)
    assert resp.status_code == 400
    with session_scope(session_factory) as session:
        assert session.scalars(select(EvalRun)).all() == []


def test_start_run_validation(client: TestClient) -> None:
    sign_in(client, "admin")
    for body in (
        {"provider": "nope"},
        {"runs": 0},
        {"runs": 9},
        {"limit": 0},
        {"dataset": "other"},
    ):
        assert client.post(f"{BASE}/runs", json=body, headers=CSRF).status_code == 422


def test_run_error_text_is_for_admins_only(
    client: TestClient, add_run: Callable[..., int], session_factory: SessionFactory
) -> None:
    run_id = add_run(status=EvalRunStatus.FAILED)
    with session_scope(session_factory) as session:
        session.get_one(EvalRun, run_id).error = "ConfigurationError: key sk-test missing"
    sign_in(client, "viewer")
    assert client.get(f"{BASE}/runs/{run_id}").json()["error"] is None
    assert client.get(f"{BASE}/runs").json()["items"][0]["error"] is None
    sign_in(client, "admin")
    assert client.get(f"{BASE}/runs/{run_id}").json()["error"].startswith("ConfigurationError")
