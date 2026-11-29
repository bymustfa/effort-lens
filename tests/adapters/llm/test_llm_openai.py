"""OpenAILLM against a mocked Chat Completions API (httpx2.MockTransport)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2
import openai
import pytest

from effortlens.adapters.llm import openai as openai_adapter
from effortlens.adapters.llm.base import LLMRequestRejected, Price
from effortlens.adapters.llm.openai import OpenAILLM
from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import Category, TicketHistory

MakeHistory = Callable[..., TicketHistory]
Recorder = Any  # conftest.Recorder; conftest modules are not importable
MODEL = "test-gpt"


def _completion(
    content: str | None,
    *,
    finish_reason: str = "stop",
    refusal: str | None = None,
    cached: int = 0,
) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "created": 0,
            "model": MODEL,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {"role": "assistant", "content": content, "refusal": refusal},
                }
            ],
            "usage": {
                "prompt_tokens": 1_000,
                "completion_tokens": 50,
                "total_tokens": 1_050,
                "prompt_tokens_details": {"cached_tokens": cached},
            },
        },
    )


def _error(status: int) -> httpx2.Response:
    return httpx2.Response(status, json={"error": {"message": "test error", "type": "x"}})


def _llm(recorder: Recorder) -> OpenAILLM:
    client = openai.OpenAI(api_key="test-key", http_client=recorder.http_client())
    return OpenAILLM(api_key=None, model=MODEL, client=client)


def test_happy_path(
    recorder: Recorder, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    recorder.queue = [_completion(json.dumps(valid_labels))]
    result = _llm(recorder).label(make_history())

    assert result.labels.category is Category.HARDWARE
    assert result.model == MODEL
    assert (result.input_tokens, result.output_tokens) == (1_000, 50)
    assert result.cost_usd is None  # no bundled OpenAI prices
    assert result.latency_ms >= 0

    (body,) = recorder.bodies
    assert recorder.requests[0].url.path == "/v1/chat/completions"
    assert body["model"] == MODEL
    assert body["temperature"] == 0
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True


def test_cost_with_a_price(
    recorder: Recorder,
    make_history: MakeHistory,
    valid_labels: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    price = Price(input=1.0, output=4.0, cache_read=0.5)
    monkeypatch.setitem(openai_adapter.PRICES, MODEL, price)
    recorder.queue = [_completion(json.dumps(valid_labels), cached=400)]
    result = _llm(recorder).label(make_history())
    # 600 x $1 + 400 x $0.5 + 50 x $4 per million tokens.
    assert result.cost_usd == pytest.approx(1_000 / 1_000_000)


def test_invalid_then_valid_retries_exactly_once(
    recorder: Recorder, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    recorder.queue = [
        _completion(json.dumps({**valid_labels, "confidence": 3})),
        _completion(json.dumps(valid_labels)),
    ]
    result = _llm(recorder).label(make_history())
    assert len(recorder.requests) == 2
    assert "rejected: confidence" in recorder.bodies[1]["messages"][1]["content"]
    assert result.input_tokens == 2_000


def test_refusal_and_truncation_count_as_invalid(
    recorder: Recorder, make_history: MakeHistory
) -> None:
    recorder.queue = [
        _completion(None, refusal="I can't help with that."),
        _completion('{"category": "bil', finish_reason="length"),
    ]
    with pytest.raises(LLMInvalidOutput, match="cut off"):
        _llm(recorder).label(make_history())
    assert "declined" in recorder.bodies[1]["messages"][1]["content"]


def test_invalid_twice_raises(recorder: Recorder, make_history: MakeHistory) -> None:
    recorder.queue = [_completion("nope"), _completion("[]")]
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
        _error(503),
    ],
)
def test_transport_failures_are_unavailable(
    recorder: Recorder, make_history: MakeHistory, failure: Any
) -> None:
    recorder.queue = [failure]
    with pytest.raises(LLMUnavailable):
        _llm(recorder).label(make_history())
    assert len(recorder.requests) == 1


@pytest.mark.parametrize("status", [400, 401, 404])
def test_client_errors_are_rejected(
    recorder: Recorder, make_history: MakeHistory, status: int
) -> None:
    recorder.queue = [_error(status)]
    with pytest.raises(LLMRequestRejected):
        _llm(recorder).label(make_history())
