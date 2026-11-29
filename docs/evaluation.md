# Evaluation

EffortLens ships a labelled demo dataset and a backtest. Together they show
how a model and prompt score against tickets whose answer is known. The
backtest runs the same pipeline as the worker: PII masking, signals, model
labels, then the CES formula from [scoring.md](scoring.md).

## The demo dataset

`data/demo/` holds about 300 tickets from **Northwind POS**, a made-up
point-of-sale company. The tickets cover card readers, terminals, receipt
printers, payouts, invoices, onboarding and app bugs, in English and Turkish.

| File | Content |
|---|---|
| `tickets.jsonl` | one `TicketHistory` per line: multi-turn comments over email, chat, phone and web, transfers, reopens, earlier tickets from the same requester |
| `labels.jsonl` | one gold label per line, joined by `ticket_id` |

`scripts/generate_demo.py` builds both files. It is deterministic: a fixed
seed and fixed dates in November 2026 give the same bytes on every run.
It uses no network and no model. A test checks that the committed files match
the generator, so regenerate them after you change it:

```sh
.venv/bin/python scripts/generate_demo.py            # writes data/demo/
.venv/bin/python scripts/generate_demo.py --out /tmp/demo --seed 7
```

### What it is

- **Synthetic and scenario-labelled.** Every ticket comes from a hand-written
  scenario template, such as "terminal down, two transfers, customer repeats
  the serial number". The template's author chose its band, gold CES,
  category and business impact. The generator only fills in names, amounts,
  wording and timing. It never imports the scoring code, so the labels do
  not echo the formula.
- **Fictional.** Merchants, people and serial numbers are invented. Emails use
  `example.com`. US phones are in the 555-01xx range set aside for fiction.
  Turkish phones are `+90 500 000 ...`. The fake PII is there on purpose, so
  you can see the masking work.
- **Mixed on purpose.** About 55% low, 25% medium and 20% high, about 15%
  Turkish, and more than 40 hard cases. The text varies enough that keyword
  matching fails. The keyword-based `FakeLLM` misses about half the highs on
  this data.

### What it is not

- **Not production data and not human-labelled.** No reviewer read these
  tickets and rated the effort. A high score here shows that the model agrees
  with the template authors on clear-cut scenarios. It does not show how the
  model will do on your customers.
- **Not a benchmark between vendors.** The dataset is small and
  narrow: one product domain, two languages, and scenarios written by the same
  people who wrote the prompt.

Use it as a regression check when you change the prompt, the model or the
weights. To judge real-world accuracy, label a sample of your own tickets (see
[Your own data](#your-own-data)).

### How labels were assigned

| Band | Gold CES | Typical scenario |
|---|---|---|
| low | 1-2 | one question, one answer; how-to, invoice copy, setup questions |
| medium | 3-4 | degraded service, a few back-and-forths, maybe one transfer or a reopen |
| high | 5-7 | customer blocked or repeating themselves, transfers, reopens, repeat contacts |

The gold CES is the effort the template's author believed the customer went
through. Some templates allow a small range, for example 5 or 6, and the
generator picks one per ticket. `category` is the team that should own the
ticket. `business_impact` is what the customer could no longer do.

Hard cases (`hard_case: true`) are built to trip up shortcuts:

| Scenario | What makes it hard | Gold |
|---|---|---|
| `polite_blocked`, `tr_polite_blocked` | apologetic, friendly tone, but no card payments at all | high |
| `furious_cosmetic` | capital letters and anger about a receipt font | low |
| `long_friendly_thread` | five customer messages in a cheerful setup chat | low |
| `short_repeat_contact` | one short neutral line; two earlier tickets on the same topic | high |
| `repeat_after_transfer` | serial number given three times across two transfers | high |
| `sarcasm_low`, `sarcasm_medium`, `sarcasm_high` | "really loving the consistency" | varies |
| `mixed_language_low`, `mixed_language_high` | Turkish and English in one message | varies |
| `ambiguous_double_charge`, `ambiguous_tax_display` | could be billing or software; the gold names the owner | medium |
| `vague_one_liner`, `tr_vague_one_liner` | "help pls". The right outcome is a low score **and** low confidence | low |

The two fixed tickets used in demos are `demo-first-contact` (a simple
question, low) and `demo-escalation`. The escalation ticket is the third
customer message after two transfers, with the terminal down during dinner
service: hardware, blocked, high.

## Running a backtest

From the command line:

```bash
uv run effortlens backtest --llm fake --limit 30          # offline, free
uv run effortlens backtest --runs 3 --out report.md --json report.json
```

`--llm` and `--model` override the config; `--tickets` and `--labels` point
at your own files. Results for v0.1.0 are in [eval-report.md](eval-report.md).

From Python:

```python
from effortlens.config import Secrets, load_config
from effortlens.eval.backtest import run_backtest
from effortlens.eval.dataset import load_dataset
from effortlens.eval.report import render_markdown, to_json
from effortlens.wiring import build_llm

config = load_config("config.yaml")  # or AppConfig() for the defaults
llm = build_llm(config, Secrets())  # API keys come from the environment
tickets, labels = load_dataset()  # data/demo/ by default

report = run_backtest(tickets, labels, llm, config, runs=3, workers=4, limit=None)
print(render_markdown(report))
open("backtest.json", "w").write(to_json(report))
```

Notes:

- Set `llm.provider: fake` in the config, or pass `FakeLLM()` from
  `effortlens.adapters.llm.fake`, to try the pipeline with no API key and
  no cost.
- `runs` labels every ticket that many times. The first scored run is the one
  measured. The extra runs only feed the consistency metric, which is n/a
  when `runs=1`.
- `limit` takes the first N tickets, which is useful for a quick, cheap check.
- `retries` and `retry_pause` (keyword-only, defaults 2 and 1 second) control
  how often an `LLMUnavailable` is retried before the ticket counts as an
  error.
- With `mask_pii: true` (the default) the model sees the masked history, just
  as it does in production.

## Reading the report

The Markdown report opens with a reminder that the demo dataset is synthetic.

**Targets.** Each metric is shown with its measured value, its target, and
pass or fail:

| Metric | Target | Meaning |
|---|---|---|
| Recall (high) | >= 85% | share of gold-high tickets with CES >= threshold |
| Precision (high) | >= 70% | share of predicted highs that are gold high |
| Category accuracy | >= 90% | predicted category equals gold, over tickets that have both |
| Spearman | >= 0.6 | rank correlation of CES and gold CES, over scored tickets |
| Consistency | <= 0.5 | mean of max - min CES per ticket across runs |
| Uncertainty rate | <= 15% | share of scored tickets with confidence below `min_confidence` |

How tickets are counted:

- A ticket is predicted high when its CES alone is at or above
  `escalation.threshold`. An uncertain ticket still counts as high if its CES
  is high. Uncertainty is reported on its own line.
- Unscored tickets (invalid model output) and errors (provider unavailable
  after retries) count as **not high**. They lower recall, because the
  alerting would not have fired for them either. Their number is in the header.
- "n/a" means a metric is undefined. For example, precision is n/a when
  nothing was predicted high.

**Thresholds.** Precision, recall and F1 at 4.0, 4.5, 5.0 and 5.5. Use this
table to choose `escalation.threshold`: a lower threshold catches more highs
and also sends more alerts.

**Category confusion.** Rows are gold categories and columns are predicted
ones. Off-diagonal cells show which teams get each other's tickets.

**Breakdowns.** The same metrics per language, for hard cases against regular
tickets, and per hard-case scenario. For the vague one-liners, a high
uncertainty rate is the desired result.

**Cost and latency.** Number of model calls, total and mean cost (where the
provider reports it), mean latency, and token counts.

**Worst errors.** Up to 20 tickets. Missed highs come first, then the largest
|CES - gold|. Each row shows the model's own reason, which is often the
fastest way to see what the prompt gets wrong.

`to_json(report)` returns everything, including one `outcomes` entry per
ticket, so you can compare two runs or plot the results.

## Your own data

Write two JSONL files in the same format and load them with
`load_dataset(tickets_path, labels_path)`. The loader checks that ids are
unique and that every ticket has exactly one label.

`tickets.jsonl` holds one `TicketHistory` per line (see
`effortlens/core/models.py`). All datetimes need a timezone:

```json
{"ticket_id": "48213", "subject": "Reader not charging", "status": "open",
 "created_at": "2026-11-03T09:12:00Z", "comments": [
   {"id": "1", "author_role": "customer", "body": "...", "created_at": "2026-11-03T09:12:00Z",
    "public": true, "channel": "email"}],
 "transfers": [], "reopens": [], "previous_tickets": []}
```

`labels.jsonl` holds one label per line:

```json
{"ticket_id": "48213", "effort": "high", "gold_ces": 6, "category": "hardware",
 "business_impact": "blocked", "scenario": "custom", "language": "en", "hard_case": false}
```

| Field | Required | Values |
|---|---|---|
| `ticket_id` | yes | matches a ticket |
| `effort` | yes | `low`, `medium`, `high`; recall and precision are measured on `high` |
| `gold_ces` | yes | integer 1-7 |
| `category` | no | `billing`, `hardware`, `onboarding`, `software`, `other`; tickets without it are left out of category accuracy |
| `business_impact` | no | `none`, `degraded`, `blocked` |
| `scenario` | no | free text, default `custom`; hard-case breakdowns group by it |
| `language` | no | any code, default `en`; used for the per-language breakdown |
| `hard_case` | no | default `false` |

Tips for labelling your own sample:

- Have two people label the same 50 tickets and compare their answers before
  you trust the rest.
- Label from the ticket as the customer experienced it, not from the CES
  formula, so that you measure the model rather than the formula.
- Mask or remove real PII before the files leave your systems. The backtest
  masks before the model call, but the files themselves are not masked.
