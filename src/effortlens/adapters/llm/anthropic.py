"""Claude via the official Anthropic SDK.

Request shape (Messages API):
- the rubric is the system prompt, marked with `cache_control` so repeated
  calls read it from the prompt cache;
- the ticket is the only user turn;
- `output_config.format` forces a JSON object matching the LLMLabels schema
  (structured outputs; forced `tool_choice` is rejected by current models);
- `output_config.effort = "low"`: classification does not need deep thinking.

No `temperature` is sent: current Claude models (Sonnet 5.5 included) reject
non-default sampling parameters with a 400. Consistency comes from the pinned
model id, the fixed prompt version and structured output. See docs/prompts.md.
"""

from __future__ import annotations

from typing import Any

import anthropic

from effortlens.adapters.llm.base import (
    BaseLLM,
    LLMRequestRejected,
    Price,
    ProviderReply,
    cost_usd,
    labels_json_schema,
)
from effortlens.core.errors import LLMUnavailable

MAX_TOKENS = 2048

# USD per million tokens, Anthropic first-party API, 5-minute cache writes at
# 1.25x input. Source: claude-api skill model table, cached 2026-11-03.
PRICES: dict[str, Price] = {
    "claude-opus-5-5": Price(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20),
    "claude-sonnet-5-5": Price(input=2.00, output=10.00, cache_write=2.50, cache_read=0.10),
    "claude-sonnet-5": Price(input=2.00, output=10.00, cache_write=2.50, cache_read=0.20),
    # Haiku 5.5 prices hold for prompts up to 100K tokens; tickets stay far below.
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_write=0.125, cache_read=0.01),
}


class AnthropicLLM(BaseLLM):
    def __init__(
        self,
        api_key: str | None,
        model: str,
        prompt_version: str = "v1",
        timeout: float = 30.0,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        super().__init__(model, prompt_version)
        base = client if client is not None else anthropic.Anthropic(api_key=api_key)
        # Retries belong to the job queue, not to the SDK.
        self._client = base.with_options(timeout=timeout, max_retries=0)
        self._schema = labels_json_schema()

    def _complete(self, system: str, user: str) -> ProviderReply:
        try:
            message = self._client.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_config={
                    "effort": "low",
                    "format": {"type": "json_schema", "schema": self._schema},
                },
            )
        except (anthropic.APIConnectionError, anthropic.RateLimitError) as e:
            # APIConnectionError covers APITimeoutError.
            raise LLMUnavailable(f"anthropic: {type(e).__name__}") from e
        except anthropic.APIStatusError as e:
            if e.status_code >= 500 or e.status_code in (408, 409, 429):
                raise LLMUnavailable(f"anthropic: HTTP {e.status_code}") from e
            raise LLMRequestRejected(f"anthropic: HTTP {e.status_code}: {e.message}") from e

        usage = message.usage
        cache_write = usage.cache_creation_input_tokens or 0
        cache_read = usage.cache_read_input_tokens or 0
        text = "".join(block.text for block in message.content if block.type == "text")
        problem: str | None = None
        if message.stop_reason == "refusal":
            problem = "the model declined to answer"
        elif message.stop_reason == "max_tokens":
            problem = "the answer was cut off at max_tokens"
        content: str | dict[str, Any] = text
        return ProviderReply(
            content=content,
            input_tokens=usage.input_tokens + cache_write + cache_read,
            output_tokens=usage.output_tokens,
            cost_usd=cost_usd(
                PRICES.get(self.model),
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_write_tokens=cache_write,
                cache_read_tokens=cache_read,
            ),
            problem=problem,
        )
