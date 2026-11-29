from __future__ import annotations

import io
import urllib.error

import pytest

from effortlens.adapters.notifiers.console import ConsoleNotifier
from effortlens.adapters.notifiers.slack import SlackNotifier
from effortlens.core.errors import EffortLensError, NotifierUnavailable, RetryableError


def test_notify_posts_blocks_and_returns_ref(make_alert, fake_client) -> None:  # type: ignore[no-untyped-def]
    ref = SlackNotifier("xoxb-unused", client=fake_client).notify(make_alert())
    assert ref == "C123:1700000000.000100"
    (payload,) = fake_client.calls_to("chat.postMessage")
    assert payload["channel"] == "#support-hardware"
    assert payload["text"].startswith("Effort 5.8 / 7")
    assert payload["blocks"][-1]["block_id"] == "effortlens:42"


@pytest.mark.parametrize(
    "error",
    [
        "ratelimited",
        ("ratelimited", 429),
        ("internal_error", 500),
        ("", 503),
        TimeoutError("timed out"),
        TimeoutError("timed out"),
        urllib.error.URLError("connection refused"),
        ConnectionResetError("reset"),
    ],
)
def test_transient_errors_are_retryable(make_alert, fake_client, error) -> None:  # type: ignore[no-untyped-def]
    fake_client.errors["chat.postMessage"] = error
    with pytest.raises(NotifierUnavailable):
        SlackNotifier("x", client=fake_client).notify(make_alert())


@pytest.mark.parametrize(
    ("code", "hint"),
    [
        ("channel_not_found", "/invite"),
        ("not_in_channel", "/invite"),
        ("invalid_auth", "SLACK_BOT_TOKEN"),
        ("missing_scope", "chat:write"),
        ("msg_too_long", "msg_too_long"),
    ],
)
def test_config_errors_are_not_retryable(make_alert, fake_client, code, hint) -> None:  # type: ignore[no-untyped-def]
    fake_client.errors["chat.postMessage"] = code
    with pytest.raises(EffortLensError) as info:
        SlackNotifier("x", client=fake_client).notify(make_alert())
    assert not isinstance(info.value, RetryableError)
    assert hint in str(info.value)
    assert "xoxb-test-token" not in str(info.value)


def test_console_notifier_prints_and_keeps_alerts(make_alert) -> None:  # type: ignore[no-untyped-def]
    out = io.StringIO()
    notifier = ConsoleNotifier(stream=out)
    alert = make_alert()
    assert notifier.notify(alert) is None
    assert notifier.sent == [alert]
    text = out.getvalue()
    assert "[#support-hardware] Effort 5.8 / 7  Card reader keeps disconnecting" in text
    assert "4 customer messages +1.5" in text
    assert "alert threshold" in text


def test_console_notifier_defaults_to_stdout(make_alert, capsys) -> None:  # type: ignore[no-untyped-def]
    ConsoleNotifier().notify(make_alert())
    assert "Effort 5.8 / 7" in capsys.readouterr().out
