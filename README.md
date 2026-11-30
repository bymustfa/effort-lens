# EffortLens

**English** · [Türkçe](README.tr.md)

EffortLens finds the support tickets that are wearing your customers out and
tells a team lead before the customer has to complain.

[![A 40-second tour of the EffortLens web UI](docs/media/effortlens-tour.gif)](docs/media/effortlens-tour.mp4)

*A 40-second tour: overview, a decision and its score breakdown, the uncertain
queue, the settings simulator, labeling and notifications.
[Watch the mp4](docs/media/effortlens-tour.mp4).*

> **Status: v0.2.0, early.** Slack is tested against a real workspace.
> Zendesk is verified against mocked HTTP only, not a live account. All
> measured numbers below come from a synthetic dataset.

## What it does

Some tickets look fine on a dashboard but are painful for the customer. The
customer is passed between teams, has to explain the problem again, reopens
the ticket, or waits for hours. EffortLens spots these tickets for you:

1. **It reads the whole ticket.** That includes the messages, transfers,
   reopens and earlier tickets from the same customer.
2. **It asks a language model a few narrow questions.** What is this about?
   Is the customer's business affected? How frustrated are they? Did they
   have to repeat themselves?
3. **It gives the ticket a Customer Effort Score from 1 to 7.** The score
   comes from a fixed formula, so you can always see why a ticket got its
   number.
4. **It writes the score back to the ticket.** When the score is high, it
   also posts an alert to Slack.
5. **A lead confirms or corrects the score with one click.** Every answer is
   stored, so you can measure how good the alerts are and tune them.

When the model is unsure, EffortLens does not alert. It puts the ticket in
an *uncertain* queue for a person to decide.

## What you see

The web UI shows every decision and lets your team act on it. English and
Turkish are available.

| Page | Who can use it | What it is for |
|---|---|---|
| Overview | everyone | Scores, volumes, alerts and cost at a glance. |
| Decisions | everyone | Every scored ticket, with the score broken down step by step and the masked ticket history. |
| Notifications | everyone | The alerts that were sent. |
| Eval | everyone | How well the scoring did against labelled tickets. |
| Uncertain | leads | Tickets the model was unsure about. Mark them normal or high effort. |
| Corrections | leads | Every confirmation and correction, with an audit trail. |
| Labeling | leads | Label tickets one by one with the keyboard to build a test set. |
| Playground | leads | Paste a conversation and score it. Nothing is saved or sent. |
| Settings | admins | Change the threshold, weights and rules. Simulate the effect before you save, and undo later. |
| Jobs, Integrations, Users | admins | Queue state, connection health and user roles. |

Details are in [docs/web-ui.md](docs/web-ui.md).

## How a score is made

A ticket starts at 1 point. It gains points for **what happened** (many
customer messages, transfers, reopens, long waits, the same topic again
within 30 days, a switch of channel). It also gains points for **what the
model read** (the business is degraded or blocked, the customer is
frustrated, the customer had to repeat information). The total is capped
at 7:

```
CES = min(7, 1 + structural + impact + frustration + repeating)
```

A ticket at or above the threshold (5.0 by default) triggers an alert. The
same ticket is not alerted again within 12 hours, and a model confidence
below 0.6 sends the ticket to the uncertain queue instead. All of these
values live in `config.yaml`. The full formula is in
[docs/scoring.md](docs/scoring.md).

## Try it in 5 minutes (no API key)

You need Docker and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/bymustfa/effort-lens && cd effort-lens
docker compose up -d postgres
uv sync
cp .env.example .env
uv run effortlens demo
```

`demo` creates the tables, queues two demo tickets, runs the worker and
prints the result. With the defaults it uses an offline fake labeler and
prints alerts to the console, so nothing leaves your machine:

```
demo-first-contact: CES 1.5  other/none  escalation=uncertain
demo-escalation: CES 6.0  hardware/none  escalation=threshold
```

The fake labeler only matches keywords, so it is unsure about the first
ticket (low confidence, never alerts). Run the demo again within 12 hours
and the second ticket shows `escalation=cooldown`: it was already alerted.

**Open the web UI.** You also need Node.js. Build the UI once and start the
server with a local sign-in:

```bash
cd web && npm ci && npm run gen:api && npm run build && cd ..
uv run effortlens users grant UDEV admin
EFFORTLENS_DEV_LOGIN=1 uv run effortlens serve
```

Open <http://localhost:8000> and sign in with the dev login. The dev login
works on your own machine only. In a real setup people sign in with Slack.

**Use Claude.** Put `ANTHROPIC_API_KEY` in `.env` and run
`uv run effortlens demo --llm anthropic`. Claude labels the first ticket
`software/none` (CES 1.5, below threshold) and the second
`hardware/degraded` (CES 7.0).

**Post to Slack.** Follow [docs/slack.md](docs/slack.md) and add
`--notifier slack`.

## Setup and operation

This part is for the person who runs EffortLens.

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
  `/health` and `/health/ready` for probes. The same process serves the web
  UI.
- **Queue and worker** (`effortlens worker`): Postgres `SKIP LOCKED`, retries
  with backoff for outages (LLM, Zendesk, Slack), stale-job recovery. A job is
  never lost when the model is down; it waits and runs again.
- **Modes**: `dry-run` stores scores only, `shadow` also writes them to the
  ticket, `live` also notifies. Start in `dry-run`.
- **Labelers**: Anthropic Claude (default), OpenAI, Ollama, an offline fake,
  and an experimental local [Laya](docs/laya.md) adapter. Temperature 0,
  structured output, one retry on invalid output; cost and latency are stored
  with every decision. Prompts are versioned in `prompts/`.
- **Privacy**: e-mail addresses, phone numbers, card numbers and IBANs are
  masked before the model sees the text. Logs carry ids and error class names,
  never ticket content.

| Command | What it does |
|---|---|
| `effortlens migrate` | Create or upgrade the tables |
| `effortlens serve` | Webhook API and web UI (and `/slack/events` when Slack HTTP mode is configured) |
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
- **The web UI is new.** Sign-in works through Slack only (plus a dev login
  for local use), and there is no password login.

## Documentation

- [Scoring formula and signals](docs/scoring.md)
- [Web UI](docs/web-ui.md) · [Slack setup](docs/slack.md) · [Zendesk setup](docs/zendesk.md)
- [Evaluation](docs/evaluation.md) · [v0.1.0 results](docs/eval-report.md)
- [Prompts](docs/prompts.md) · [Laya adapter](docs/laya.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

The tour video is recorded with `web/scripts/record-tour.mjs`.

## License

[MIT](LICENSE)
