"""`check()` on the Zendesk source and the Slack notifier: structured, no secrets."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import httpx
import pytest
import respx
from slack_sdk.errors import SlackApiError

from effortlens.adapters.notifiers.slack import SlackNotifier
from effortlens.adapters.sources.zendesk import ZendeskSource

BASE = "https://acme.zendesk.com/api/v2"
FIELDS = [
    {"id": 11, "title": "Effort Score"},
    {"id": 12, "title": "Effort Category"},
    {"id": 13, "title": "Effort Confidence"},
]


@pytest.fixture
def mock() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


@pytest.fixture
def source() -> Iterator[ZendeskSource]:
    with httpx.Client() as client:
        yield ZendeskSource(
            subdomain="acme", email="bot@example.com", api_token="s3cret-token", client=client
        )


def test_zendesk_check_ok(mock: respx.MockRouter, source: ZendeskSource) -> None:
    mock.get(f"{BASE}/users/me.json").respond(json={"user": {"name": "Bot"}})
    mock.get(f"{BASE}/ticket_fields.json").respond(json={"ticket_fields": FIELDS})
    result = source.check()
    assert result["ok"] is True
    assert result["error"] is None
    assert result["user"] == "Bot"
    assert all(result["fields"].values())


def test_zendesk_check_reports_missing_fields(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    mock.get(f"{BASE}/users/me.json").respond(json={"user": {"name": "Bot"}})
    mock.get(f"{BASE}/ticket_fields.json").respond(json={"ticket_fields": FIELDS[:1]})
    result = source.check()
    assert result["ok"] is False
    assert result["fields"] == {
        "Effort Score": True,
        "Effort Category": False,
        "Effort Confidence": False,
    }
    assert "Effort Category" in result["error"]


def test_zendesk_check_bad_credentials_do_not_leak_token(
    mock: respx.MockRouter, source: ZendeskSource
) -> None:
    mock.get(f"{BASE}/users/me.json").respond(401)
    result = source.check()
    assert result["ok"] is False
    assert "401" in result["error"]
    assert "s3cret-token" not in str(result)


def test_zendesk_check_unreachable(mock: respx.MockRouter, source: ZendeskSource) -> None:
    mock.get(f"{BASE}/users/me.json").mock(side_effect=httpx.ConnectError("boom"))
    result = source.check()
    assert result["ok"] is False
    assert "Could not reach Zendesk" in result["error"]


def _slack(**methods: object) -> tuple[SlackNotifier, MagicMock]:
    client = MagicMock()
    client.auth_test.return_value = {"team": "Acme", "user": "effortlens", "bot_id": "B1"}
    for name, value in methods.items():
        target = getattr(client, name)
        if isinstance(value, Exception):
            target.side_effect = value
        else:
            target.return_value = value
    return SlackNotifier("xoxb-secret", client=client), client


def test_slack_check_ok_by_name_and_id() -> None:
    notifier, _ = _slack(
        conversations_list={
            "channels": [{"name": "support-leads", "is_member": True}],
            "response_metadata": {"next_cursor": ""},
        },
        conversations_info={"channel": {"is_member": True}},
    )
    result = notifier.check(["#support-leads", "C0123456789"])
    assert result["ok"] is True
    assert result["bot"] == {"team": "Acme", "user": "effortlens", "bot_id": "B1"}
    assert [c["ok"] for c in result["channels"]] == [True, True]


def test_slack_check_channel_problems() -> None:
    notifier, _ = _slack(
        conversations_list={
            "channels": [{"name": "billing", "is_member": False}],
            "response_metadata": {},
        }
    )
    result = notifier.check(["#billing", "#nope"])
    assert result["ok"] is False
    assert {c["channel"]: c["error"] for c in result["channels"]} == {
        "#billing": "not_in_channel",
        "#nope": "channel_not_found",
    }


def test_slack_check_bad_token() -> None:
    client = MagicMock()
    client.auth_test.side_effect = SlackApiError("x", {"error": "invalid_auth"})
    result = SlackNotifier("xoxb-secret", client=client).check(["#a"])
    assert result == {"ok": False, "error": "invalid_auth", "bot": None, "channels": []}


def test_slack_check_missing_scope_for_listing() -> None:
    notifier, _ = _slack(conversations_list=SlackApiError("x", {"error": "missing_scope"}))
    result = notifier.check(["#a"])
    assert result["channels"][0]["error"] == "missing_scope"
    assert "xoxb-secret" not in str(result)
