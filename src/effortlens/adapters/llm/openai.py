"""OpenAI chat completions with JSON-schema structured output.

Request shape: system = rubric, user = ticket, `response_format` of type
`json_schema` with `strict: true`, `temperature: 0`. OpenAI caches long
prompt prefixes automatically, so the static rubric goes first.
"""

from __future__ import annotations

import openai

from effortlens.adapters.llm.base import (
    BaseLLM,
    LLMRequestRejected,
    Price,
    ProviderReply,
    cost_usd,
    labels_json_schema,
)
from effortlens.core.errors import LLMUnavailable

MAX_TOKENS = 1024

# No verified OpenAI price list is bundled; cost_usd stays None for every
# model until one is added here (USD per million tokens). See docs/prompts.md.
PRICES: dict[str, Price] = {}


class OpenAILLM(BaseLLM):
    def __init__(
        self,
        api_key: str | None,
        model: str,
        prompt_version: str = "v1",
        timeout: float = 30.0,
        client: openai.OpenAI | None = None,
    ) -> None:
        super().__init__(model, prompt_version)
        base = client if client is not None else openai.OpenAI(api_key=api_key)
        # Retries belong to the job queue, not to the SDK.
        self._client = base.with_options(timeout=timeout, max_retries=0)
        self._schema = labels_json_schema()

    def _complete(self, system: str, user: str) -> ProviderReply:
        try:
            completion = self._client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "llm_labels", "strict": True, "schema": self._schema},
                },
                temperature=0,
                max_completion_tokens=MAX_TOKENS,
            )
        except (openai.APIConnectionError, openai.RateLimitError) as e:
            # APIConnectionError covers APITimeoutError.
            raise LLMUnavailable(f"openai: {type(e).__name__}") from e
        except openai.APIStatusError as e:
            if e.status_code >= 500 or e.status_code in (408, 409, 429):
                raise LLMUnavailable(f"openai: HTTP {e.status_code}") from e
            raise LLMRequestRejected(f"openai: HTTP {e.status_code}: {e.message}") from e

        input_tokens: int | None = None
        output_tokens: int | None = None
        cost: float | None = None
        usage = completion.usage
        if usage is not None:
            input_tokens, output_tokens = usage.prompt_tokens, usage.completion_tokens
            cached = 0
            if usage.prompt_tokens_details and usage.prompt_tokens_details.cached_tokens:
                cached = usage.prompt_tokens_details.cached_tokens
            cost = cost_usd(
                PRICES.get(self.model),
                input_tokens=input_tokens - cached,
                output_tokens=output_tokens,
                cache_read_tokens=cached,
            )

        problem: str | None = None
        content = ""
        if not completion.choices:
            problem = "the response had no choices"
        else:
            choice = completion.choices[0]
            content = choice.message.content or ""
            if choice.message.refusal:
                problem = "the model declined to answer"
            elif choice.finish_reason == "length":
                problem = "the answer was cut off at max_tokens"
        return ProviderReply(
            content=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            problem=problem,
        )
