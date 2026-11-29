# Evaluation report: v0.1.0

Measured on 2026-11-29 with `effortlens backtest` on the synthetic Northwind
POS dataset (303 tickets, 60 gold "high"). The labels come from the scenario
templates in `scripts/generate_demo.py`, not from human review, so read these
numbers as a regression baseline, not as production accuracy.

Reproduce:

```bash
uv run effortlens backtest --llm anthropic --model claude-sonnet-5-5 --runs 3 --workers 6 \
  --out reports/sonnet-5-5.md --json reports/sonnet-5-5.json
```

## Summary

| Metric | Target | Claude Sonnet 5.5 (prompt v1) | Fake LLM (keyword baseline) |
|---|---:|---:|---:|
| Recall (high) | >= 85% | **75.0%** (fail) | 46.7% |
| Precision (high) | >= 70% | 100.0% | 100.0% |
| Category accuracy | >= 90% | **82.8%** (fail) | 54.5% |
| Spearman (CES vs gold) | >= 0.60 | 0.83 | 0.79 |
| Consistency (mean CES range, 3 runs) | <= 0.50 | 0.01 | 0.00 |
| Uncertainty rate | <= 15% | 5.0% | 30.7% |
| Cost | | $1.87 for 909 calls ($0.002 per ticket) | $0 |
| Mean latency | | 1.6 s per call | ~0 |

Two of six targets fail. Precision is perfect at the default threshold of 5,
so every alert was a real high-effort ticket, but one in four high-effort
tickets was missed. Lowering the threshold to 4.5 raises no recall (75.0%)
and adds 7 false alerts; at 4 recall reaches 78.3% with 13 false alerts.

## Where the misses come from

All 15 missed highs are hard cases. On the 230 regular tickets recall and
precision are both 100%.

| Scenario | Gold high | Recall | Why |
|---|---:|---:|---|
| `short_repeat_contact` | 7 | 0% | The customer writes one neutral line, but it is the third ticket on the same problem. The repeat-topic signal compares subjects by word overlap, and paraphrased subjects ("Payout missing" vs "Payout not received") fall below the 50% Jaccard cut-off, so the structural signal never fires and the model sees nothing alarming. |
| `sarcasm_high` | 3 | 0% | The model reads the sarcasm as frustration but rates the business impact low (a late payout is not a stopped store), landing at 3.75–4.25. |
| `tr_polite_blocked` | 3 | 0% | A polite Turkish customer with a dead card reader who can still take cash: the model calls it "degraded", not "blocked". |
| `polite_blocked` | 6 | 67% | Same pattern in English. |

Category accuracy loses most to `onboarding` and `software` tickets
predicted as `other` or `software`, which says more about overlapping
category definitions in prompt v1 than about the model.

The full report, with the confusion matrix, per-language and per-scenario
slices and the 20 worst errors, is produced by the command above. Run it
yourself rather than trusting a copy here: it costs about two dollars.

## What to try next

- Repeat detection: count any earlier ticket from the same requester in the
  window, or compare subjects with embeddings instead of word overlap. This
  has to be validated on real tickets; tuning it on this dataset would only
  fit the generator.
- Prompt v2: tell the model that "can only take cash" with a dead card reader
  is blocking for a POS merchant, and tighten the onboarding/software split.

## Model comparison: Sonnet 5.5, Haiku 5.5, Laya

Same 303 tickets, prompt v1 for Claude, `laya-q1` questions for Laya.
Claude models ran 3 times per ticket; Laya ran once on CPU (Apple Silicon,
cold engine, no `fit`), so its consistency is not measured.

| Metric | Target | Sonnet 5.5 | Haiku 5.5 | Laya 0.5.7 |
|---|---:|---:|---:|---:|
| Recall (high effort) | >= 85% | 75.0% | 76.7% | 81.7% * |
| Precision (high effort) | >= 70% | 100.0% | 88.5% | 72.1% * |
| Category accuracy | >= 90% | 82.8% | 82.5% | 42.6% |
| Spearman (CES vs gold) | >= 0.60 | 0.83 | 0.87 | 0.64 |
| Consistency (mean CES range) | <= 0.50 | 0.01 | 0.04 | n/a |
| Uncertainty rate | <= 15% | 5.0% | 6.3% | **98.7%** |
| Cost per ticket | | $0.0021 | $0.00013 | $0 |
| Mean latency | | 1.6 s | 1.6 s | 8.0 s |

\* Recall and precision count `CES >= 5` and ignore the uncertain flag. In
the pipeline an uncertain ticket never alerts on its own, and Laya marked
299 of 303 tickets uncertain, so in practice the cold Laya engine raises
almost no alerts. Its recall is not comparable to Claude's.

- **Haiku 5.5** matches Sonnet on category accuracy and ranking at about a
  sixteenth of the cost. It catches one more high-effort ticket, but raises
  six false alerts where Sonnet raised none. For a pilot that pays for every
  model call, Haiku is a reasonable default; Sonnet is the safer choice when
  a wrong alert costs more than a missed one.
- **Laya** never predicted `hardware` (66 tickets, mostly labelled `other` or
  `software`), and its business-impact probabilities stay near uniform, which
  is why almost every answer routes to `review`. It is not usable without a
  `fit` on reviewed tickets; see [laya.md](laya.md).

Reproduce:

```bash
uv run effortlens backtest --llm anthropic --model claude-haiku-5-5 --runs 3
.venv-laya/bin/effortlens backtest --llm laya --runs 1 --workers 1
```
