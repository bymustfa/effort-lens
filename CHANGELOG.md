# Changelog

## 0.1.0 - 2026-11-29

First public release.

- Customer effort score (1-7) from structural signals plus model labels, computed by a fixed formula.
- Webhook API with signature verification and idempotent queueing.
- Postgres job queue and worker with retries; `dry-run`, `shadow` and `live` modes.
- Zendesk source (verified against mocked HTTP only, not a live account) and a file source for demos.
- Slack alerts with correction buttons; corrections are stored and written back to the source.
- Labelers: Anthropic (default), OpenAI, Ollama, an offline fake, and an experimental Laya adapter.
- Backtest harness with a synthetic, scenario-labelled dataset.
