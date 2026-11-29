# EffortLens

EffortLens estimates how much effort a support ticket is costing the
customer and alerts a lead before the customer has to complain.

It reads the ticket history (messages, transfers, reopens, earlier tickets
from the same requester), asks a language model a few narrow questions
(category, business impact, frustration, whether the customer had to repeat
themselves), and combines both into a Customer Effort Score from 1 to 7 with
a fixed, documented formula. Every score is written back to the ticket;
high ones are also tagged and posted to Slack, where a lead can confirm or
correct them with one click.
Every confirmation and correction is stored, so the alerts can be measured.

> **Status: v0.2.0, early.** Slack is tested against a real workspace.
> Zendesk is verified against mocked HTTP only, not a live account. All
> measured numbers below come from a synthetic dataset.

## Quick start (about 5 minutes, no API key)

Requires Docker and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/<you>/effortlens && cd effortlens
docker compose up -d postgres
uv sync
cp .env.example .env
uv run effortlens demo
```

`demo` creates the tables, queues two demo tickets, runs the worker and
prints the result. With the defaults it uses the offline fake labeler and
prints alerts to the console, so nothing leaves your machine:

```
demo-first-contact: CES 1.5  other/none  escalation=uncertain
demo-escalation: CES 6.0  hardware/none  escalation=threshold
```

The fake labeler only matches keywords, so it is unsure about the first
ticket (low confidence, never alerts). Run the demo again within 12 hours
and the second ticket shows `escalation=cooldown`: it was already alerted.

To use Claude, put `ANTHROPIC_API_KEY` in `.env` and run
`uv run effortlens demo --llm anthropic`. Claude labels the first ticket
`software/none` (CES 1.5, below threshold) and the second
`hardware/degraded` (CES 7.0). To post to Slack, follow
[docs/slack.md](docs/slack.md) and add `--notifier slack`.

## How it works

```
Zendesk webhook ──► API (HMAC check) ──► Postgres queue ──► worker
                                                              │
     fetch history ◄──────────────────────────────────────────┘
          │
     mask PII ─► structural signals ─► LLM labels ─► CES formula
                                                         │
                         write score to ticket ◄─────────┤
                         Slack alert (threshold) ◄───────┘
                                  │
                   lead confirms / corrects ─► corrections table + ticket
```

- **Webhook API** (`effortlens serve`): `POST /webhooks/zendesk` verifies the
  signature, queues the ticket idempotently and answers at once.
  `/health` and `/health/ready` for probes.
- **Queue and worker** (`effortlens worker`): Postgres `SKIP LOCKED`, retries
  with backoff for outages (LLM, Zendesk, Slack), stale-job recovery. A job is
  never lost when the model is down; it waits and runs again.
- **Score**: `CES = min(7, 1 + structural + impact + frustration + repeating)`.
  Weights, threshold (5.0), cooldown (12 h), routing per category and the
  confidence floor (0.6) live in `config.yaml`. See
  [docs/scoring.md](docs/scoring.md).
- **Modes**: `dry-run` stores scores only, `shadow` also writes them to the
  ticket, `live` also notifies. Start in `dry-run`.
- **Labelers**: Anthropic Claude (default), OpenAI, Ollama, an offline fake,
  and an experimental local [Laya](docs/laya.md) adapter. Temperature 0,
  structured output, one retry on invalid output; cost and latency are stored
  with every decision. Prompts are versioned in `prompts/`.
- **Privacy**: e-mail addresses, phone numbers, card numbers and IBANs are
  masked before the model sees the text. Logs carry ids and error class names,
  never ticket content.

## Web UI

A web UI shows decisions, the uncertain queue, corrections, labeling, eval
runs and settings, and lets admins change scoring rules with a simulator and
undo. Users sign in with Slack. See [docs/web-ui.md](docs/web-ui.md).

## Commands

| Command | What it does |
|---|---|
| `effortlens migrate` | Create or upgrade the tables |
| `effortlens serve` | Webhook API (and `/slack/events` when Slack HTTP mode is configured) |
| `effortlens worker` | Process the queue until stopped |
| `effortlens slack` | Listen for Slack button clicks over Socket Mode |
| `effortlens demo` | Score the demo tickets end to end |
| `effortlens backtest` | Score a labelled dataset and report precision, recall and more |

All take `--config path/to/config.yaml`; copy `config.example.yaml` to start.
Secrets come from the environment or `.env`, never from the config file.

## Measured results

Claude Sonnet 5.5, prompt v1, 303 synthetic tickets, 3 runs each
([full report](docs/eval-report.md)):

| Metric | Target | Measured |
|---|---:|---:|
| Recall (high effort) | >= 85% | **75.0%** |
| Precision (high effort) | >= 70% | 100.0% |
| Category accuracy | >= 90% | **82.8%** |
| Spearman (CES vs gold) | >= 0.60 | 0.83 |
| Consistency (mean CES range) | <= 0.50 | 0.01 |
| Uncertainty rate | <= 15% | 5.0% |
| Cost per ticket | | $0.002 |

Two targets are missed. Every alert was correct, but a quarter of the
high-effort tickets were missed: short repeat contacts with paraphrased
subjects, sarcasm, and polite customers who are blocked but can still take
cash. The report explains each.

The dataset is generated by `scripts/generate_demo.py` and labelled from its
scenario templates, not by people. It is a regression check, not a promise
about your tickets. Run `effortlens backtest` on your own labelled data
before you trust the alerts; [docs/evaluation.md](docs/evaluation.md) says
how.

## Known limits

- **Zendesk is mock-tested only.** Five API assumptions are listed in
  [docs/zendesk.md](docs/zendesk.md) and still need a live account.
- **Repeat detection is word overlap.** Paraphrased subjects ("Payout missing"
  vs "Payout not received") are not recognised as the same topic.
- **At-least-once processing.** A worker that dies after scoring but before
  settling the job can produce a second decision for the same event, and if
  the Slack post succeeds but a later step fails, the retry can post a second
  alert.
- **PII masking is regex based.** Card numbers are matched by shape without a
  Luhn check (some false positives), lowercase IBANs and names are not
  masked.
- **Accent folding** makes "odeme" match "ödeme" in subject comparison, and
  can also merge words that differ only by accent.
- **OpenAI cost** is not computed (`cost_usd` is empty); Anthropic cost is.
- **The web UI is new.** Sign-in works through Slack only (plus a dev login for local use), and there is no password login.

## Documentation

- [Scoring formula and signals](docs/scoring.md)
- [Web UI](docs/web-ui.md) · [Slack setup](docs/slack.md) · [Zendesk setup](docs/zendesk.md)
- [Evaluation](docs/evaluation.md) · [v0.1.0 results](docs/eval-report.md)
- [Prompts](docs/prompts.md) · [Laya adapter](docs/laya.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## License

MIT
