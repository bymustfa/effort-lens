"""AnthropicLLM against a mocked Messages API (httpx2.MockTransport)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2
import pytest

from effortlens.adapters.llm.anthropic import AnthropicLLM
from effortlens.adapters.llm.base import LLMRequestRejected
from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import Category, TicketHistory

MakeHistory = Callable[..., TicketHistory]
Recorder = Any  # conftest.Recorder; conftest modules are not importable
MODEL = "claude-sonnet-5-5"


def _message(
    text: str,
    *,
    stop_reason: str = "end_turn",
    input_tokens: int = 100,
    output_tokens: int = 40,
    cache_write: int = 0,
    cache_read: int = 2_000,
) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_creation_input_tokens": cache_write,
                "cache_read_input_tokens": cache_read,
            },
        },
    )


def _error(status: int) -> httpx2.Response:
    body = {"type": "error", "error": {"type": "api_error", "message": "test error"}}
    return httpx2.Response(status, json=body)


def _llm(recorder: Recorder, model: str = MODEL) -> AnthropicLLM:
    client = anthropic.Anthropic(api_key="test-key", http_client=recorder.http_client())
    return AnthropicLLM(api_key=None, model=model, client=client)


def test_happy_path(
    recorder: Recorder, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    recorder.queue = [_message(json.dumps(valid_labels))]
    result = _llm(recorder).label(make_history())

    assert result.labels.category is Category.HARDWARE
    assert result.model == MODEL
    assert result.prompt_version == "v1"
    assert result.input_tokens == 2_100
    assert result.output_tokens == 40
    # 100 x $2 + 40 x $10 + 2000 x $0.10 per million tokens.
    assert result.cost_usd == pytest.approx(800 / 1_000_000)
    assert result.latency_ms >= 0

    (body,) = recorder.bodies
    assert recorder.requests[0].url.path == "/v1/messages"
    assert body["model"] == MODEL
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "category" in body["system"][0]["text"]
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["effort"] == "low"
    assert "temperature" not in body
    assert body["messages"][0]["role"] == "user"
    assert "<ticket>" in body["messages"][0]["content"]


def test_skips_thinking_blocks(
    recorder: Recorder, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    response = _message(json.dumps(valid_labels))
    data = json.loads(response.content)
    data["content"].insert(0, {"type": "thinking", "thinking": "hmm", "signature": "sig"})
    recorder.queue = [httpx2.Response(200, json=data)]
    assert _llm(recorder).label(make_history()).labels.frustration == 2


def test_invalid_then_valid_retries_exactly_once(
    recorder: Recorder, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    recorder.queue = [
        _message(json.dumps({**valid_labels, "category": "printer"})),
        _message(json.dumps(valid_labels)),
    ]
    result = _llm(recorder).label(make_history())
    assert len(recorder.requests) == 2
    assert "rejected: category" in recorder.bodies[1]["messages"][0]["content"]
    assert result.output_tokens == 80
    assert result.cost_usd == pytest.approx(1_600 / 1_000_000)


def test_refusal_counts_as_invalid(
    recorder: Recorder, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    recorder.queue = [
        _message("", stop_reason="refusal"),
        _message(json.dumps(valid_labels)),
    ]
    _llm(recorder).label(make_history())
    assert "declined" in recorder.bodies[1]["messages"][0]["content"]


def test_invalid_twice_raises(recorder: Recorder, make_history: MakeHistory) -> None:
    recorder.queue = [_message("no json here"), _message("", stop_reason="max_tokens")]
    with pytest.raises(LLMInvalidOutput):
        _llm(recorder).label(make_history())
    assert len(recorder.requests) == 2


@pytest.mark.parametrize(
    "failure",
    [
        httpx2.ReadTimeout("timed out"),
        httpx2.ConnectError("refused"),
        _error(429),
        _error(500),
        _error(529),
    ],
)
def test_transport_failures_are_unavailable(
    recorder: Recorder, make_history: MakeHistory, failure: Any
) -> None:
    recorder.queue = [failure]
    with pytest.raises(LLMUnavailable):
        _llm(recorder).label(make_history())
    # No SDK-internal retries.
    assert len(recorder.requests) == 1


@pytest.mark.parametrize("status", [400, 401, 404])
def test_client_errors_are_rejected(
    recorder: Recorder, make_history: MakeHistory, status: int
) -> None:
    recorder.queue = [_error(status)]
    with pytest.raises(LLMRequestRejected) as exc:
        _llm(recorder).label(make_history())
    # The provider's text can quote the prompt; the worker stores this message.
    assert "test error" not in str(exc.value)
    assert f"HTTP {status}" in str(exc.value)


def test_unknown_model_has_no_cost(
    recorder: Recorder, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    recorder.queue = [_message(json.dumps(valid_labels))]
    result = _llm(recorder, model="claude-unknown").label(make_history())
    assert result.cost_usd is None
    assert result.input_tokens == 2_100
