"""A local model through Ollama's `/api/chat`.

Request shape: `{"model", "messages": [system, user], "stream": false,
"format": <LLMLabels JSON schema>, "options": {"temperature": 0, "seed": 0}}`.
A local model has no per-token bill, so cost_usd is 0.0.
"""

from __future__ import annotations

from typing import Any

import httpx

from effortlens.adapters.llm.base import (
    BaseLLM,
    LLMRequestRejected,
    ProviderReply,
    labels_json_schema,
)
from effortlens.core.errors import LLMUnavailable


class OllamaLLM(BaseLLM):
    def __init__(
        self,
        base_url: str,
        model: str,
        prompt_version: str = "v1",
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(model, prompt_version)
        self._url = base_url.rstrip("/") + "/api/chat"
        self._timeout = timeout
        self._client = client if client is not None else httpx.Client()
        self._schema = labels_json_schema()

    def _complete(self, system: str, user: str) -> ProviderReply:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": self._schema,
            "options": {"temperature": 0, "seed": 0},
        }
        try:
            response = self._client.post(self._url, json=body, timeout=self._timeout)
        except httpx.TransportError as e:
            # Timeouts, refused connections, broken reads.
            raise LLMUnavailable(f"ollama: {type(e).__name__}") from e
        status = response.status_code
        if status >= 500 or status in (408, 409, 429):
            raise LLMUnavailable(f"ollama: HTTP {status}")
        if status >= 400:
            raise LLMRequestRejected(f"ollama: HTTP {status}: {response.text[:200]}")

        try:
            data = response.json()
            content = data["message"]["content"]
        except (ValueError, KeyError, TypeError):
            return ProviderReply(content="", problem="the response was not an Ollama chat reply")
        problem = "the answer was cut off" if data.get("done_reason") == "length" else None
        return ProviderReply(
            content=content if isinstance(content, str) else "",
            input_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
            cost_usd=0.0,
            problem=problem,
        )
