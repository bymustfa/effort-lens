"""Fakes for the Slack tests: no test here touches the network."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.web import SlackResponse

from effortlens.core.models import (
    Alert,
    BusinessImpact,
    Category,
    LLMLabels,
    ScoreResult,
    Signals,
)


class FakeWebClient(WebClient):
    """Records every API call and answers from a table instead of the network.

    `errors` maps an API method to an exception, or to a Slack error code
    (optionally with an HTTP status) that is raised as SlackApiError.
    """

    def __init__(self, errors: dict[str, Any] | None = None) -> None:
        super().__init__(token="xoxb-test-token")
        self.errors = errors or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._changed = threading.Condition()

    def api_call(  # type: ignore[override]
        self,
        api_method: str,
        *,
        http_verb: str = "POST",
        files: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, Any] | None = None,
        auth: dict[str, Any] | None = None,
    ) -> SlackResponse:
        payload = {**(params or {}), **(data or {}), **(json or {})}
        with self._changed:
            self.calls.append((api_method, payload))
            self._changed.notify_all()
        error = self.errors.get(api_method)
        if isinstance(error, BaseException):
            raise error
        if error is not None:
            code, status = error if isinstance(error, tuple) else (error, 200)
            raise SlackApiError(code, self._response({"ok": False, "error": code}, status))
        return self._response(self._answer(api_method, payload), 200)

    def _answer(self, api_method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if api_method == "auth.test":
            return {"ok": True, "user_id": "UBOT", "bot_id": "BBOT", "team_id": "T1"}
        if api_method == "chat.postMessage":
            return {"ok": True, "channel": "C123", "ts": "1700000000.000100"}
        return {"ok": True, **payload}

    def _response(self, data: dict[str, Any], status: int) -> SlackResponse:
        return SlackResponse(
            client=self,
            http_verb="POST",
            api_url="https://slack.test/api",
            req_args={},
            data=data,
            headers={},
            status_code=status,
        )

    def calls_to(self, api_method: str) -> list[dict[str, Any]]:
        return [payload for method, payload in self.calls if method == api_method]

    def wait_for(self, api_method: str, timeout: float = 5.0) -> list[dict[str, Any]]:
        """Bolt runs listeners on a thread after ack; wait until a call shows up."""
        deadline = time.monotonic() + timeout
        with self._changed:
            while not self.calls_to(api_method):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._changed.wait(remaining)
        return self.calls_to(api_method)


class FakeSource:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.corrections: list[dict[str, Any]] = []

    def write_correction(
        self, ticket_id: str, *, old_score: float, new_score: float, corrected_by: str
    ) -> None:
        if self.error is not None:
            raise self.error
        self.corrections.append(
            {
                "ticket_id": ticket_id,
                "old_score": old_score,
                "new_score": new_score,
                "corrected_by": corrected_by,
            }
        )


@pytest.fixture
def fake_client() -> FakeWebClient:
    return FakeWebClient()


@pytest.fixture
def fake_source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def make_alert() -> Callable[..., Alert]:
    def _make(
        *,
        decision_id: int = 42,
        subject: str = "Card reader keeps disconnecting",
        ticket_url: str | None = "https://acme.zendesk.com/agent/tickets/1001",
        reason: str = "threshold",
        ces: float = 5.8,
        llm_reason: str = "Customer wrote four times and is blocked from taking payments.",
        breakdown: dict[str, float] | None = None,
        uncertain: bool = False,
    ) -> Alert:
        result = ScoreResult(
            ticket_id="1001",
            ces=ces,
            breakdown=breakdown
            if breakdown is not None
            else {
                "base": 1.0,
                "customer_messages": 1.5,
                "transfers": 0.0,
                "reopen": 1.0,
                "impact": 2.0,
                "frustration": 0.5,
            },
            signals=Signals(customer_message_count=4, reopened=True, max_wait_hours=30),
            labels=LLMLabels(
                category=Category.HARDWARE,
                business_impact=BusinessImpact.BLOCKED,
                frustration=1,
                customer_repeating_info=False,
                confidence=0.82,
                reason=llm_reason,
            ),
            uncertain=uncertain,
            model="fake",
            prompt_version="v1",
        )
        return Alert(
            decision_id=decision_id,
            channel="#support-hardware",
            subject=subject,
            ticket_url=ticket_url,
            result=result,
            reason=reason,
        )

    return _make
