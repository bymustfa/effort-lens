# Changelog

## 0.2.0 - 2026-11-29

Web UI. The Docker image now builds and serves it (see docs/web-ui.md).

- Pages: overview, decisions (list, detail, CSV export), uncertain queue, corrections, labeling, eval, settings, jobs, notifications, integrations, playground and users. English and Turkish.
- Sign in with Slack (OpenID Connect) and a loopback-only dev login. Roles viewer, lead, admin and developer, enforced by the API.
- Settings (mode, weights, escalation) are stored in the database and override `config.yaml`. Changes have a simulator over past decisions, a confirmation step for live mode, an audited history and undo.
- Labeling with keyboard shortcuts and agreement; eval runs with cost estimate and run comparison.
- Jobs (retry, cancel), notifications log, integration checks and a rate-limited playground that scores a pasted conversation and saves nothing.
- Ticket history is masked; unmasked history is admin-only and audited.
- Slack alerts link to the decision in the UI (`ui.base_url`).
- CLI: `effortlens openapi`, `effortlens users grant`, `effortlens eval import`.
- Migration `rev_0002`: users, settings, audit log, gold labels and eval runs; job kinds (score, eval, notify) and a cancelled status.

## 0.1.0 - 2026-11-29

First public release.

- Customer effort score (1-7) from structural signals plus model labels, computed by a fixed formula.
- Webhook API with signature verification and idempotent queueing.
- Postgres job queue and worker with retries; `dry-run`, `shadow` and `live` modes.
- Zendesk source (verified against mocked HTTP only, not a live account) and a file source for demos.
- Slack alerts with correction buttons; corrections are stored and written back to the source.
- Labelers: Anthropic (default), OpenAI, Ollama, an offline fake, and an experimental Laya adapter.
- Backtest harness with a synthetic, scenario-labelled dataset.
