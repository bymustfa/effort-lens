"""scripts/setup_zendesk.py against mocked HTTP only."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import httpx
import pytest
import respx

BASE = "https://acme.zendesk.com/api/v2"
SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "setup_zendesk.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("setup_zendesk", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "ZENDESK_SUBDOMAIN",
        "ZENDESK_EMAIL",
        "ZENDESK_API_TOKEN",
        "ZENDESK_WEBHOOK_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)


def test_dry_run_without_credentials_prints_plan(
    script: ModuleType, no_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    with respx.mock(assert_all_mocked=True):  # any HTTP call would fail the test
        assert script.main(["--public-url", "https://el.example.com", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would create ticket field 'Effort Score'" in out
    assert "https://el.example.com/webhooks/zendesk" in out
    assert "nothing was changed" in out


def test_missing_credentials_without_dry_run_fails(script: ModuleType, no_env: None) -> None:
    assert script.main(["--public-url", "https://el.example.com"]) == 2


def test_creates_missing_objects(script: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    with respx.mock(assert_all_mocked=True) as mock:
        mock.get(f"{BASE}/users/me.json").respond(
            json={"user": {"id": 77, "email": "bot@example.com"}}
        )
        mock.get(f"{BASE}/ticket_fields.json").respond(
            json={"ticket_fields": [{"id": 11, "title": "Effort Score"}], "next_page": None}
        )
        fields = mock.post(f"{BASE}/ticket_fields.json").respond(201, json={"ticket_field": {}})
        mock.get(f"{BASE}/webhooks").respond(
            json={"webhooks": [], "meta": {"has_more": False}, "links": {}}
        )
        hook = mock.post(f"{BASE}/webhooks").respond(201, json={"webhook": {"id": "01HW"}})
        mock.get(f"{BASE}/webhooks/01HW/signing_secret").respond(
            json={"signing_secret": {"algorithm": "SHA256", "secret": "s3cret"}}
        )
        mock.get(f"{BASE}/triggers.json").respond(json={"triggers": [], "next_page": None})
        trigger = mock.post(f"{BASE}/triggers.json").respond(201, json={"trigger": {}})

        with httpx.Client() as client:
            zd = script.Zendesk("acme", "bot@example.com", "tok", client)
            script.run(zd, "https://el.example.com/", dry_run=False, secret="s3cret")

    created = [json.loads(c.request.content)["ticket_field"] for c in fields.calls]
    assert [(f["title"], f["type"]) for f in created] == [
        ("Effort Category", "text"),
        ("Effort Confidence", "decimal"),
    ]
    webhook = json.loads(hook.calls[0].request.content)["webhook"]
    assert webhook["endpoint"] == "https://el.example.com/webhooks/zendesk"
    assert webhook["subscriptions"] == ["conditional_ticket_events"]
    body = json.loads(trigger.calls[0].request.content)["trigger"]
    assert {"field": "current_user", "operator": "is_not", "value": "77"} in body["conditions"][
        "all"
    ]
    assert {"field": "comment_is_public", "operator": "is", "value": "true"} in body["conditions"][
        "all"
    ]
    hook_id, payload = body["actions"][0]["value"]
    assert body["actions"][0]["field"] == "notification_webhook"
    assert hook_id == "01HW"
    assert json.loads(payload) == {
        "ticket_id": "{{ticket.id}}",
        "event_id": "{{ticket.id}}-{{ticket.updated_at_with_timestamp}}",
        "updater_email": "{{current_user.email}}",
    }
    out = capsys.readouterr().out
    assert "matches the webhook signing secret" in out
    assert "s3cret" not in out
