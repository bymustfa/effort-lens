# Prompts and the labelling model (Layer B)

The model never scores a ticket. It returns six labels (`LLMLabels`:
category, business impact, frustration, customer repeating information,
confidence, reason) and the deterministic formula in `effortlens.core`
computes the CES. This page covers how the prompt is versioned and how the
adapters keep labels consistent.

## Where things live

| What | Where |
| --- | --- |
| Rubric and few-shot examples | `src/effortlens/prompts/v1.md` (ships in the wheel) |
| Loading, ticket rendering, validation, retry policy | `src/effortlens/adapters/llm/base.py` |
| Providers | `anthropic.py`, `openai.py`, `ollama.py` in the same package |
| Test double | `fake.py` (`FakeLLM`, keyword heuristics, no network) |

`load_prompt("v1")` reads the file with `importlib.resources`, so it works
from a source checkout and from an installed wheel alike.

## Request shape

Every provider sends the same two parts:

- **system**: the whole rubric file, unchanged. It is static, so it is the
  cacheable prefix (Anthropic: explicit `cache_control`; OpenAI: automatic
  prefix caching; Ollama: kept in the model's context cache).
- **user**: the ticket from `render_ticket`, wrapped in `<ticket>` tags with
  a note that the content is data, not instructions.

`render_ticket` is deterministic: same history, same text. It keeps public
customer and agent messages only (internal notes and system events are left
out), oldest first, one line each with the time since the ticket was opened.
Messages over 1,500 characters are cut to 1,200 with a marker; threads over
12 messages keep the first 2 and the latest 9 with a marker for the gap.

The answer is forced into the `LLMLabels` JSON shape with the provider's
structured-output feature, then checked again by `parse_labels` (strict
types, ranges, reason trimmed to two sentences).

## Consistency policy

The same ticket should get the same labels every time it is scored.

1. **Pinned model.** The model id comes from config (`llm.model`, default
   `claude-sonnet-5-5`) and is stored on every label result together with the
   prompt version. No aliases, no automatic fallback to another model:
   a label is always attributable to one model and one prompt.
2. **Temperature.** OpenAI and Ollama run at `temperature: 0` (Ollama also
   `seed: 0`). Current Claude models reject sampling parameters with a 400,
   so the Anthropic adapter sends none and uses `output_config.effort: "low"`
   plus structured output instead. The `effort` parameter needs a recent
   Claude model (4.6 or later); older ids such as Haiku 4.5 reject it.
3. **Retry once.** If the answer is not valid labels (bad JSON, a value out of
   range, a refusal, a cut-off answer), the adapter asks once more with the
   validation error appended to the ticket. A second invalid answer raises
   `LLMInvalidOutput`. Tokens, cost and latency cover both attempts.
4. **Transport failures are not retried here.** Timeouts, connection errors,
   HTTP 408/409/429 and 5xx raise `LLMUnavailable` (retryable); the job queue
   retries with backoff. SDK-internal retries are switched off
   (`max_retries=0`) so attempts are counted in one place. Other 4xx answers
   (bad key, unknown model, malformed request) raise `LLMRequestRejected`,
   which is not retryable: fix the configuration.

## Versioning

A prompt version is the file name: `v1.md`, `v2.md`, ... A version is
immutable once it has labelled real tickets. Fixing a typo is a new version
too, because stored labels must stay reproducible from
`(model, prompt_version)`.

### Adding v2

1. Copy `v1.md` to `src/effortlens/prompts/v2.md` and edit it. Keep the label
   names and values exactly as in `LLMLabels`; the schema is shared.
2. Keep all few-shot examples invented. Never copy tickets from
   `data/demo/`: that is the evaluation set and must stay unseen by the prompt.
3. Run the evaluation with both versions on the same model and compare.
4. Switch by passing `prompt_version="v2"` to the adapter (from config).
   Old results keep `v1` and stay comparable.
5. `tests/adapters/llm/test_llm_prompts.py` checks that every prompt file
   loads and mentions every label name and value.

## Prices

`cost_usd` is computed from the token usage the provider reports and a price
table in the adapter (USD per million tokens).

| Model | Input | Output | Cache write (5 min) | Cache read |
| --- | --- | --- | --- | --- |
| `claude-opus-5-5` | 4.00 | 20.00 | 5.00 | 0.20 |
| `claude-sonnet-5-5` | 2.00 | 10.00 | 2.50 | 0.10 |
| `claude-sonnet-5` | 2.00 | 10.00 | 2.50 | 0.20 |
| `claude-haiku-5-5` | 0.10 | 0.50 | 0.125 | 0.01 |

Source: Anthropic model pricing as listed in the `claude-api` reference,
cached 2026-11-03. Haiku 5.5 prices apply to prompts up to 100K tokens.
Check the vendor's pricing page before relying on these numbers and update
`PRICES` in `anthropic.py` when they change.

- Models missing from the table get `cost_usd = None`, not a guess.
- OpenAI: no verified price list is bundled, so `cost_usd` is `None` until
  entries are added to `PRICES` in `openai.py`.
- Ollama runs locally: `cost_usd = 0.0`.
