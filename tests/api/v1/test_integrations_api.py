"""GET /integrations/status and POST /integrations/{name}/test."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from effortlens.api import auth
from effortlens.api.v1 import integrations
from effortlens.config import Secrets
from effortlens.db.models import Decision, DecisionStatus, Job, JobKind, JobStatus
from effortlens.db.session import SessionFactory, session_scope

CSRF = {auth.CSRF_HEADER: "1"}


class FakeSource:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.calls = 0

    def check(self) -> dict[str, Any]:
        self.calls += 1
        return self.result


class FakeNotifier:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.channels: list[str] = []

    def check(self, channels: list[str]) -> dict[str, Any]:
        self.channels = list(channels)
        return self.result


@pytest.fixture
def make_client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> Callable[..., TestClient]:
    def build(source: Any = None, **secrets: Any) -> TestClient:
        app = make_app(
            secrets=make_secrets(effortlens_dev_login=True, **secrets),
            session_factory=session_factory,
        )
        app.state.source = source
        return TestClient(app)

    return build


def _sign_in(client: TestClient, role: str = "admin") -> None:
    assert (
        client.post("/api/v1/auth/dev-login", json={"role": role}, headers=CSRF).status_code == 200
    )


def test_needs_admin(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    assert client.get("/api/v1/integrations/status").status_code == 401
    _sign_in(client, "lead")
    assert client.get("/api/v1/integrations/status").status_code == 403
    assert client.post("/api/v1/integrations/slack/test", headers=CSRF).status_code == 403


def test_status_reports_secrets_as_booleans_only(make_client: Callable[..., TestClient]) -> None:
    client = make_client(slack_bot_token="xoxb-very-secret", anthropic_api_key="sk-very-secret")
    _sign_in(client)
    resp = client.get("/api/v1/integrations/status")
    assert resp.status_code == 200
    assert "very-secret" not in resp.text
    body = resp.json()
    assert body["secrets"]["slack_bot_token"] is True
    assert body["secrets"]["anthropic_api_key"] is True
    assert body["secrets"]["openai_api_key"] is False
    assert all(isinstance(v, bool) for v in body["secrets"].values())
    assert body["slack"]["configured"] is True
    assert body["database_ok"] is True


def test_status_last_webhook_worker_and_llm(
    make_client: Callable[..., TestClient], session_factory: SessionFactory
) -> None:
    now = datetime.now(UTC)
    with session_scope(session_factory) as s:
        s.add(
            Job(
                kind=JobKind.SCORE,
                ticket_id="1",
                event_id="a",
                status=JobStatus.DONE,
                created_at=now - timedelta(hours=2),
            )
        )
        s.add(
            Job(
                kind=JobKind.SCORE,
                ticket_id="2",
                event_id="b",
                status=JobStatus.PENDING,
                created_at=now - timedelta(minutes=5),
            )
        )
        # Not a webhook: must not count towards "last webhook".
        s.add(Job(kind=JobKind.EVAL, event_id="c", status=JobStatus.PENDING, created_at=now))
        for i, (status, latency, cost) in enumerate(
            [
                (DecisionStatus.SCORED, 1000, 0.01),
                (DecisionStatus.SCORED, 3000, 0.03),
                (DecisionStatus.UNSCORED, None, None),
            ]
        ):
            s.add(
                Decision(
                    ticket_id=str(i),
                    mode="live",
                    status=status,
                    ces=4.0,
                    model="m1",
                    latency_ms=latency,
                    cost_usd=cost,
                    created_at=now - timedelta(hours=1),
                )
            )
        # Outside the 24h window.
        s.add(
            Decision(
                ticket_id="9",
                mode="live",
                status=DecisionStatus.UNSCORED,
                model="m1",
                created_at=now - timedelta(days=3),
            )
        )
    client = make_client()
    _sign_in(client)
    body = client.get("/api/v1/integrations/status").json()

    last = datetime.fromisoformat(body["zendesk"]["last_webhook_at"])
    assert abs(last - (now - timedelta(minutes=5))) < timedelta(seconds=2)
    assert body["worker"]["pending"] == 2
    llm = body["llm"]
    assert (llm["calls"], llm["errors"]) == (3, 1)
    assert llm["error_rate"] == pytest.approx(1 / 3)
    assert llm["avg_latency_ms"] == pytest.approx(2000)
    assert llm["avg_cost_usd"] == pytest.approx(0.02)
    assert llm["models"][0]["model"] == "m1"
    assert llm["last_success_at"] is not None


def test_status_empty_database(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    _sign_in(client)
    body = client.get("/api/v1/integrations/status").json()
    assert body["zendesk"]["last_webhook_at"] is None
    assert body["llm"]["calls"] == 0
    assert body["llm"]["error_rate"] is None
    assert body["slack"]["configured"] is False


def test_zendesk_check_passes_the_adapter_result_through(
    make_client: Callable[..., TestClient],
) -> None:
    source = FakeSource({"ok": True, "error": None, "user": "bot", "fields": {"CES": True}})
    client = make_client(source)
    _sign_in(client)
    body = client.post("/api/v1/integrations/zendesk/test", headers=CSRF).json()
    assert body["ok"] is True and body["configured"] is True
    assert body["details"] == {"user": "bot", "fields": {"CES": True}}
    assert source.calls == 1

    source.result = {"ok": False, "error": "Ticket field(s) not found: CES"}
    body = client.post("/api/v1/integrations/zendesk/test", headers=CSRF).json()
    assert (body["ok"], body["error"]) == (False, "Ticket field(s) not found: CES")


def test_zendesk_check_without_zendesk_source(make_client: Callable[..., TestClient]) -> None:
    client = make_client(None)
    _sign_in(client)
    body = client.post("/api/v1/integrations/zendesk/test", headers=CSRF).json()
    assert (body["ok"], body["configured"]) == (False, False)
    assert "not Zendesk" in body["error"]


def test_slack_check(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    notifier = FakeNotifier({"ok": True, "error": None, "bot": {"team": "T"}, "channels": []})
    monkeypatch.setattr(integrations, "_slack_notifier", lambda secrets: notifier)
    client = make_client(slack_bot_token="xoxb-x")
    _sign_in(client)
    body = client.post("/api/v1/integrations/slack/test", headers=CSRF).json()
    assert body["ok"] is True
    assert body["details"]["bot"] == {"team": "T"}
    assert "#support-leads" in notifier.channels
    assert len(notifier.channels) == len(set(notifier.channels))


def test_slack_check_without_token(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    _sign_in(client)
    body = client.post("/api/v1/integrations/slack/test", headers=CSRF).json()
    assert (body["ok"], body["configured"]) == (False, False)
    assert "SLACK_BOT_TOKEN" in body["error"]


def test_unknown_integration(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    _sign_in(client)
    assert client.post("/api/v1/integrations/jira/test", headers=CSRF).status_code == 422
