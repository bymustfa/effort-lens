"""Fixtures for the LLM adapter tests. Nothing here touches the network.

The Anthropic and OpenAI SDKs run on httpx2, which respx does not patch, so
their tests inject an SDK client built on `httpx2.MockTransport`. Ollama uses
plain httpx and is mocked with respx.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

Handler = Callable[[httpx2.Request], httpx2.Response]

VALID_LABELS: dict[str, Any] = {
    "category": "hardware",
    "business_impact": "blocked",
    "frustration": 2,
    "customer_repeating_info": True,
    "confidence": 0.8,
    "reason": "The card reader drops its connection, so the shop cannot take card payments.",
}


class Recorder:
    """A MockTransport handler that replays queued responses and keeps requests."""

    def __init__(self) -> None:
        self.queue: list[httpx2.Response | Exception] = []
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]

    def http_client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self))


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
def valid_labels() -> dict[str, Any]:
    return dict(VALID_LABELS)
