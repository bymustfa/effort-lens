"""OllamaLLM against a respx-mocked /api/chat."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
import respx

from effortlens.adapters.llm.base import LLMRequestRejected
from effortlens.adapters.llm.ollama import OllamaLLM
from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import Category, TicketHistory

MakeHistory = Callable[..., TicketHistory]
BASE_URL = "http://ollama.test:11434"
CHAT_URL = f"{BASE_URL}/api/chat"
MODEL = "llama-test"


def _chat(content: str, **extra: Any) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": MODEL,
            "message": {"role": "assistant", "content": content},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 900,
            "eval_count": 60,
            **extra,
        },
    )


@pytest.fixture
def mock() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


def _llm() -> OllamaLLM:
    return OllamaLLM(base_url=BASE_URL + "/", model=MODEL)


def test_happy_path(
    mock: respx.MockRouter, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    route = mock.post(CHAT_URL).mock(return_value=_chat(json.dumps(valid_labels)))
    result = _llm().label(make_history())

    assert result.labels.category is Category.HARDWARE
    assert result.model == MODEL
    assert (result.input_tokens, result.output_tokens) == (900, 60)
    assert result.cost_usd == 0.0
    assert result.latency_ms >= 0

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == MODEL
    assert body["stream"] is False
    assert body["options"]["temperature"] == 0
    assert body["format"]["type"] == "object"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_invalid_then_valid_retries_exactly_once(
    mock: respx.MockRouter, make_history: MakeHistory, valid_labels: dict[str, Any]
) -> None:
    route = mock.post(CHAT_URL).mock(
        side_effect=[_chat("sorry, here you go"), _chat(json.dumps(valid_labels))]
    )
    result = _llm().label(make_history())
    assert route.call_count == 2
    retry = json.loads(route.calls[1].request.content)
    assert "rejected" in retry["messages"][1]["content"]
    assert result.input_tokens == 1_800


def test_invalid_twice_raises(mock: respx.MockRouter, make_history: MakeHistory) -> None:
    route = mock.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(200, json={"unexpected": True}),
            _chat('{"category": "har', done_reason="length"),
        ]
    )
    with pytest.raises(LLMInvalidOutput):
        _llm().label(make_history())
    assert route.call_count == 2


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("refused"),
        httpx.Response(429),
        httpx.Response(500),
        httpx.Response(503),
    ],
)
def test_transport_failures_are_unavailable(
    mock: respx.MockRouter, make_history: MakeHistory, failure: Any
) -> None:
    route = mock.post(CHAT_URL).mock(side_effect=[failure])
    with pytest.raises(LLMUnavailable):
        _llm().label(make_history())
    assert route.call_count == 1


def test_unknown_model_is_rejected(mock: respx.MockRouter, make_history: MakeHistory) -> None:
    mock.post(CHAT_URL).mock(
        return_value=httpx.Response(404, json={"error": "model 'llama-test' not found"})
    )
    with pytest.raises(LLMRequestRejected, match="404"):
        _llm().label(make_history())
