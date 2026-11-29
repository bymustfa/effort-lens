# Contributing

Thanks for looking. Bug reports, adapters for other help desks, and eval data are all welcome.

## Setup

```bash
docker compose up -d postgres
uv sync
uv run pytest -q
```

Tests marked `db` need the Postgres from `docker-compose.yml` (host port 54329). Without it they are skipped.

## Before you open a pull request

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q
```

## Ground rules

- The score is a formula. Models only produce labels (`LLMLabels`); they never produce the score or decide to escalate. Changes that blur this will not be merged.
- New integrations go behind the ports in `src/effortlens/core/ports.py` (`TicketSource`, `Notifier`, `LLMClient`). The core must not import an adapter.
- The webhook API never calls a model. It verifies, enqueues and returns.
- Never log ticket text. Log ids, scores and reasons.
- A change to the prompt is a new file (`prompts/v2.md`), not an edit, and comes with a backtest comparison.
- No real customer data in the repository. Demo and eval data are synthetic.
