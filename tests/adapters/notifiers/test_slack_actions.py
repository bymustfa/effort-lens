"""The two Slack action handlers, driven through bolt with a fake WebClient."""

from __future__ import annotations

import json
import time
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from slack_bolt import BoltRequest
from slack_bolt.adapter.fastapi import SlackRequestHandler
from slack_sdk.signature import SignatureVerifier
from sqlalchemy import select

from effortlens.adapters.notifiers.blocks import build_alert_blocks
from effortlens.adapters.notifiers.slack_app import build_bolt_app
from effortlens.api.slack import router
from effortlens.core.errors import SourceUnavailable
from effortlens.db.models import Correction, Decision, Role, User

SECRET = "test-signing-secret"


def _payload(alert, action: dict[str, Any]) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    return {
        "type": "block_actions",
        "team": {"id": "T1", "domain": "acme"},
        "user": {"id": "U1", "username": "ana", "name": "ana", "team_id": "T1"},
        "api_app_id": "A1",
        "token": "legacy-verification-token",
        "trigger_id": "1.2.3",
        "container": {
            "type": "message",
            "message_ts": "1700000000.000100",
            "channel_id": "C123",
            "is_ephemeral": False,
        },
        "channel": {"id": "C123", "name": "support-hardware"},
        "message": {
            "type": "message",
            "ts": "1700000000.000100",
            "text": "Effort 5.8 / 7: Card reader keeps disconnecting",
            "blocks": build_alert_blocks(alert),
        },
        "actions": [action],
    }


def _confirm(decision_id: int) -> dict[str, Any]:
    return {
        "type": "button",
        "action_id": "effortlens_confirm",
        "block_id": f"effortlens:{decision_id}",
        "value": str(decision_id),
        "action_ts": "1700000001.0",
    }


def _correct(decision_id: int, score: int) -> dict[str, Any]:
    return {
        "type": "static_select",
        "action_id": "effortlens_correct",
        "block_id": f"effortlens:{decision_id}",
        "selected_option": {
            "text": {"type": "plain_text", "text": str(score)},
            "value": f"{decision_id}:{score}",
        },
        "action_ts": "1700000001.0",
    }


def _dispatch(app, body: dict[str, Any]) -> int:  # type: ignore[no-untyped-def]
    response = app.dispatch(BoltRequest(body=body, mode="socket_mode"))
    return int(response.status)


def _mock_factory(decision: Decision | None, role: str | None = Role.LEAD) -> MagicMock:
    """A session factory for tests without Postgres. The clicking user has `role`."""
    session = MagicMock()
    user = User(slack_user_id="U1", name="ana", role=role) if role else None
    session.scalars.return_value.first.return_value = user
    session.get.return_value = decision
    session.scalar.return_value = None
    return MagicMock(return_value=session)


def _settle() -> None:
    # Give bolt's listener thread time to make calls we expect it not to make.
    time.sleep(0.2)


# --- without a database -----------------------------------------------------


def test_correct_without_db(make_alert, fake_client, fake_source) -> None:  # type: ignore[no-untyped-def]
    factory = _mock_factory(Decision(id=42, ticket_id="1001", ces=5.8))
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=factory,
        source=fake_source,
        client=fake_client,
    )
    assert _dispatch(app, _payload(make_alert(), _correct(42, 3))) == 200

    (update,) = fake_client.wait_for("chat.update")
    assert (update["channel"], update["ts"]) == ("C123", "1700000000.000100")
    assert update["blocks"][-1]["elements"][0]["text"] == "Corrected 5.8 → 3 by <@U1>"
    assert update["blocks"][:-1] == build_alert_blocks(make_alert())
    assert fake_source.corrections[0]["new_score"] == 3.0
    factory.return_value.commit.assert_called_once()


def test_unknown_decision_tells_user(make_alert, fake_client, fake_source) -> None:  # type: ignore[no-untyped-def]
    factory = _mock_factory(None)
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=factory,
        source=fake_source,
        client=fake_client,
    )
    assert _dispatch(app, _payload(make_alert(), _correct(999, 3))) == 200

    (ephemeral,) = fake_client.wait_for("chat.postEphemeral")
    assert (ephemeral["channel"], ephemeral["user"]) == ("C123", "U1")
    assert "Unknown decision 999" in ephemeral["text"]
    _settle()
    assert fake_client.calls_to("chat.update") == []
    assert fake_source.corrections == []
    factory.return_value.rollback.assert_called_once()


def test_update_failure_tells_user(make_alert, fake_client) -> None:  # type: ignore[no-untyped-def]
    fake_client.errors["chat.update"] = "message_not_found"
    factory = _mock_factory(Decision(id=42, ticket_id="1001", ces=5.8))
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=factory,
        source=None,
        client=fake_client,
    )
    _dispatch(app, _payload(make_alert(), _confirm(42)))
    (ephemeral,) = fake_client.wait_for("chat.postEphemeral")
    assert "Saved (Confirmed 5.8 by <@U1>)" in ephemeral["text"]


# --- HTTP route ---------------------------------------------------------------


def _api(handler: Any) -> TestClient:
    api = FastAPI()
    api.include_router(router)
    api.state.slack_handler = handler
    return TestClient(api)


def test_route_without_handler_is_503() -> None:
    response = _api(None).post("/slack/events", content=b"payload=%7B%7D")
    assert response.status_code == 503
    assert "Socket Mode" in response.json()["detail"]


def test_route_verifies_signature_and_dispatches(make_alert, fake_client) -> None:  # type: ignore[no-untyped-def]
    factory = _mock_factory(Decision(id=42, ticket_id="1001", ces=5.8))
    app = build_bolt_app(
        bot_token="x",
        signing_secret=SECRET,
        session_factory=factory,
        source=None,
        client=fake_client,
    )
    http = _api(SlackRequestHandler(app))
    body = urlencode({"payload": json.dumps(_payload(make_alert(), _confirm(42)))})
    timestamp = str(int(time.time()))
    headers = {
        "content-type": "application/x-www-form-urlencoded",
        "x-slack-request-timestamp": timestamp,
        "x-slack-signature": SignatureVerifier(SECRET).generate_signature(
            timestamp=timestamp, body=body
        ),
    }

    assert http.post("/slack/events", content=body, headers=headers).status_code == 200
    (update,) = fake_client.wait_for("chat.update")
    assert update["blocks"][-1]["elements"][0]["text"] == "Confirmed 5.8 by <@U1>"

    bad = {**headers, "x-slack-signature": "v0=forged"}
    assert http.post("/slack/events", content=body, headers=bad).status_code == 401


def test_socket_mode_app_rejects_http_requests(make_alert, fake_client) -> None:  # type: ignore[no-untyped-def]
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=_mock_factory(None),
        source=None,
        client=fake_client,
    )
    body = urlencode({"payload": json.dumps(_payload(make_alert(), _confirm(42)))})
    response = _api(SlackRequestHandler(app)).post(
        "/slack/events",
        content=body,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 401


# --- with Postgres -------------------------------------------------------------


@pytest.fixture
def decision_id(session_factory) -> int:  # type: ignore[no-untyped-def]
    with session_factory() as s:
        s.add(User(slack_user_id="U1", name="ana", role=Role.LEAD))
        decision = Decision(ticket_id="1001", mode="live", ces=5.8)
        s.add(decision)
        s.commit()
        return decision.id


@pytest.mark.db
def test_correct_stores_and_writes_back(  # type: ignore[no-untyped-def]
    make_alert, fake_client, fake_source, session_factory, decision_id
) -> None:
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=session_factory,
        source=fake_source,
        client=fake_client,
    )
    alert = make_alert(decision_id=decision_id)
    _dispatch(app, _payload(alert, _correct(decision_id, 3)))

    (update,) = fake_client.wait_for("chat.update")
    assert update["blocks"][-1]["elements"][0]["text"] == "Corrected 5.8 → 3 by <@U1>"
    with session_factory() as s:
        row = s.scalars(select(Correction)).one()
    assert (row.decision_id, row.old_score, row.new_score) == (decision_id, 5.8, 3.0)
    assert (row.corrected_by, row.origin) == ("ana (U1)", "slack")
    assert fake_source.corrections == [
        {"ticket_id": "1001", "old_score": 5.8, "new_score": 3.0, "corrected_by": "ana (U1)"}
    ]


@pytest.mark.db
def test_confirm_stores_same_score(  # type: ignore[no-untyped-def]
    make_alert, fake_client, fake_source, session_factory, decision_id
) -> None:
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=session_factory,
        source=fake_source,
        client=fake_client,
    )
    _dispatch(app, _payload(make_alert(decision_id=decision_id), _confirm(decision_id)))

    (update,) = fake_client.wait_for("chat.update")
    assert update["blocks"][-1]["elements"][0]["text"] == "Confirmed 5.8 by <@U1>"
    with session_factory() as s:
        row = s.scalars(select(Correction)).one()
    assert (row.old_score, row.new_score) == (5.8, 5.8)
    assert fake_source.corrections == []


@pytest.mark.db
def test_source_failure_rolls_back_and_tells_user(  # type: ignore[no-untyped-def]
    make_alert, fake_client, fake_source, session_factory, decision_id
) -> None:
    fake_source.error = SourceUnavailable("Zendesk is down")
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=session_factory,
        source=fake_source,
        client=fake_client,
    )
    _dispatch(app, _payload(make_alert(decision_id=decision_id), _correct(decision_id, 2)))

    (ephemeral,) = fake_client.wait_for("chat.postEphemeral")
    assert "Zendesk is down" in ephemeral["text"]
    _settle()
    assert fake_client.calls_to("chat.update") == []
    with session_factory() as s:
        assert s.scalars(select(Correction)).all() == []


@pytest.mark.db
@pytest.mark.parametrize("role", [None, Role.VIEWER])
@pytest.mark.parametrize("confirm", [True, False])
def test_user_below_lead_is_refused_and_nothing_is_written(  # type: ignore[no-untyped-def]
    make_alert, fake_client, fake_source, session_factory, decision_id, role, confirm
) -> None:
    with session_factory() as s:
        user = s.scalars(select(User)).one()
        if role is None:
            s.delete(user)
        else:
            user.role = role
        s.commit()
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=session_factory,
        source=fake_source,
        client=fake_client,
    )
    action = _confirm(decision_id) if confirm else _correct(decision_id, 2)
    _dispatch(app, _payload(make_alert(decision_id=decision_id), action))

    (ephemeral,) = fake_client.wait_for("chat.postEphemeral")
    assert (ephemeral["channel"], ephemeral["user"]) == ("C123", "U1")
    assert "lead role" in ephemeral["text"]
    assert "effortlens users grant U1 lead" in ephemeral["text"]
    _settle()
    assert fake_client.calls_to("chat.update") == []
    assert fake_source.corrections == []
    with session_factory() as s:
        assert s.scalars(select(Correction)).all() == []


def test_user_below_lead_is_refused_without_db(make_alert, fake_client, fake_source) -> None:  # type: ignore[no-untyped-def]
    factory = _mock_factory(Decision(id=42, ticket_id="1001", ces=5.8), role=Role.VIEWER)
    app = build_bolt_app(
        bot_token="x",
        signing_secret=None,
        session_factory=factory,
        source=fake_source,
        client=fake_client,
    )
    _dispatch(app, _payload(make_alert(), _correct(42, 3)))
    (ephemeral,) = fake_client.wait_for("chat.postEphemeral")
    assert "lead role" in ephemeral["text"]
    _settle()
    assert fake_source.corrections == []
    factory.return_value.add.assert_not_called()
