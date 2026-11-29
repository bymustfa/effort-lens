# Laya labeler (experimental)

`effortlens.adapters.llm.laya.LayaLLM` is an alternative to the Claude
labeler, built on [Laya](https://github.com/NandhaKishorM/laya): a local,
non-autoregressive decision engine. It answers typed questions (choice,
score, yes/no) in one forward pass, with calibrated probabilities, a
conformal prediction set, an abstain flag and a route (`auto` / `review`).
Nothing leaves the machine and every call costs `$0`.

It is **experimental**. It implements the same `LLMClient` protocol, so the
scoring formula, the confidence floor and escalation work unchanged. On the
303-ticket demo set, without `fit`, it got 42.6% category accuracy and marked
98.7% of tickets uncertain; see the
[model comparison](eval-report.md#model-comparison-sonnet-55-haiku-55-laya).

## What it is not

- **No free-text reason.** Laya cannot write text. `reason` is a templated
  sentence that starts with `[templated]`, e.g.
  `[templated] Laya: hardware, blocked (p=0.81/0.74); frustration 2/3; repeating info p=0.62.`
  Do not show it to support leads as if a model had explained the ticket.
- **No measured Turkish quality.** Laya claims 100+ languages. The smoke run
  below labels two Turkish tickets; that is five tickets, not an evaluation.
- **No rubric, no few-shot examples.** The questions carry a one-line
  definition per option (below). Everything the Claude rubric says beyond
  that is lost.
- **Heavy.** `effortlens[laya]` pulls in torch, transformers and vegaml;
  the default agent downloads a frozen 0.8B reader (Qwen3.5-0.8B, about
  1.7 GB) plus the decision engine from the Hugging Face Hub on first use.

## The questions (`prompt_version: laya-q1`)

| Label | Laya type | Options |
| --- | --- | --- |
| `category` | choice | billing, hardware, onboarding, software, other, one line of criteria each |
| `business_impact` | choice | none / degraded / blocked, phrased as what the customer cannot do, not tone |
| `frustration` | score | 4 anchors: calm, mildly annoyed, frustrated, very frustrated |
| `customer_repeating_info` | noul (yes/no) | true when P(yes) >= 0.5 |

The exact wording is `QUESTIONS` in `src/effortlens/adapters/llm/laya.py`.
Changing it changes the answers: bump `PROMPT_VERSION` when you do.

**confidence** = the smaller of the top probabilities of `category` and
`business_impact`. If either of those answers abstains, is `unbound`, or
routes to `review`, confidence is capped at 0.59 so the ticket falls below
the default `escalation.min_confidence` (0.6) and is marked uncertain; it is
still scored and stored, but never escalates on its own. Laya's own README
notes that `unbound` fires often on normal text; the smoke run below shows
how often it did here.

`LabelResult`: `model = "laya-<installed version>"`, `prompt_version =
"laya-q1"`, measured `latency_ms`, `cost_usd = 0.0`, no token counts.

Errors: a missing `laya` package raises `LayaNotInstalled` (not retryable,
message says `pip install 'effortlens[laya]'`). A failed model download,
timeout or out-of-memory raises `LLMUnavailable` (retryable). Any other
engine error or an answer that does not fit the label schema raises
`LLMInvalidOutput`.

## Enabling it

```bash
pip install 'effortlens[laya]'
```

```yaml
llm:
  provider: laya
```

`model` and `timeout_seconds` are ignored by this provider. The agent is
built on the first `label()` call, so the first ticket pays the model load.

## Calibrating

```python
from effortlens.adapters.llm.laya import LayaLLM

llm = LayaLLM()
llm.fit(rows)  # list[tuple[TicketHistory, LLMLabels]], e.g. human-reviewed tickets
print(llm.last_fit_report)  # Laya's report: which heads were served, the review band
llm.save_calibration("calib/laya-q1/")

llm = LayaLLM(calibration_dir="calib/laya-q1/")  # later, in the worker
```

`fit` refuses fewer rows than `laya.VegaAgent.min_rows(QUESTIONS)` (5 per
option of the widest question plus a calibration hold-out). Be careful with
small sets: in Laya's own example, fitting on 40 rows made **every** held-out
answer route to `review`, because no review band could be proven on 10
calibration rows. Here that means every ticket becomes uncertain. Check
`last_fit_report["calibration"]` and the route counts on a held-out set
before deploying a calibration. Calibration is tied to the exact questions:
refit after changing `QUESTIONS`.

## Smoke run

`scripts/laya_smoke.py` labels five hand-written tickets (two Turkish) and
prints every answer. It needs a separate virtualenv, because the main one
does not carry laya:

```bash
uv venv .venv-laya --python .venv/bin/python
uv pip install --python .venv-laya/bin/python -e ".[laya]"
.venv-laya/bin/python scripts/laya_smoke.py
```

Inside a macOS sandbox that blocks the system keychain, two downloads fail
with `OSStatus -26276`; set `SSL_CERT_FILE` to certifi's bundle and
`HF_HUB_DISABLE_XET=1` there. A normal shell does not need either.

### Measured (2026-11-29, laya 0.5.7, vegaml 0.20.2, torch 2.15, Apple Silicon CPU, 8 threads)

- Install: torch, transformers and vegaml from PyPI; model download about
  1.75 GB (vega-U engine plus the Qwen3.5-0.8B reader).
- `laya.Agent()` took 87 s on the first run, download included.
- **6.6 to 8.3 s per ticket** for all four questions in one `predict` call
  (adapter `latency_ms` 6.2 to 10.4 s). transformers warned that it fell
  back to slow reference kernels (`causal_conv1d`, `flash-linear-attention`
  not installed), and vegaml notes that one thread was 4.9x faster than four
  on these readers. Thread count was not tuned.
- Cold engine, no `fit`, five hand-written tickets (expected labels are
  mine):

| # | Ticket | Expected | Laya category / impact | Frustration | Repeating (P yes) | Confidence |
| - | --- | --- | --- | --- | --- | --- |
| 1 | Charged twice (EN) | billing / none | billing (1.00) / **blocked** (0.50) | 2 | false (0.03) | 0.50 |
| 2 | Card reader dead, losing sales (EN) | hardware / blocked | **other** (0.43) / **degraded** (0.44) | 2 | true (0.85) | 0.43 |
| 3 | How to invite a colleague (EN) | onboarding / none | onboarding (0.63) / **blocked** (0.47) | 1 | false (0.02) | 0.47 |
| 4 | App freezes on reports, third message (TR) | software / degraded | software (0.56) / degraded (0.49) | 2 | true (0.80) | 0.49 |
| 5 | Change invoice address (TR) | billing / none | **other** (0.49) / **degraded** (0.46) | 2 | false (0.03) | 0.46 |

What that shows, on five tickets only:

- Category was right 3 of 5 (one of two Turkish). Business impact was right
  1 of 5: the probabilities stay near uniform (0.44 to 0.50 on top) and
  `none` never won, even for a plain question. Frustration came out 1 or 2
  on every ticket, calm ones included. Repeating information was right 5 of 5.
- **Every business-impact and frustration answer abstained and routed to
  `review`**, and so did category on three tickets. `unbound` fired twice.
  So every ticket got confidence below 0.6 and would be marked uncertain:
  the cold engine never escalates anything on its own.
- At about 7 s per ticket on CPU it is slower than a hosted Claude call, not
  faster, on this hardware.

Conclusion: usable as an offline experiment, not as a drop-in replacement.
It needs a `fit` on a few hundred reviewed tickets, and a held-out
comparison with the Claude labeler, before anyone relies on it.
