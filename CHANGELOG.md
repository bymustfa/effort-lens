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
- Migration `rev_0003`: `users.session_epoch`.
- Security: logout now revokes all of the user's sessions (it bumps `session_epoch`, so a copied cookie stops working and the user is signed out on every device).
- Security: ticket history only answers for tickets that have a decision, and is limited to 60 requests per minute per user.
- File source: new `source.out_path` setting. Score and correction write-backs are appended there as JSON lines; before this they were kept in memory only and lost on restart.
- Web corrections store `corrected_by` as `name (Uxxx)`, the same as the Slack buttons.
- Security: the session cookie is `Secure` unless `ui.base_url` points at this machine.
- Security: rescore is limited to 20 per minute and CSV export to 5 per minute per user; both are audited. CSV export stops at 50,000 rows.
- Security: stored error text (decisions, eval runs, jobs) is shown to admins only, since it can quote internal exceptions.
- Security: refused requests for unmasked ticket history are audited.
- Labeling `exclude` ids are at most 64 characters; Zendesk ticket ids must be ASCII digits.
- Worker: due times, backoff and stale-job recovery use the database clock, the one that stamps jobs on enqueue. A worker host whose clock ran slightly behind the database could leave fresh jobs waiting a poll; in tests this showed up as intermittent acceptance failures. Job retry in the UI uses the database clock too.
- Upgrade note: on a host other than this machine the UI must be served over HTTPS, or the browser drops the session cookie and sign-in fails.
- Upgrade note: the Slack "Score looks right" and "Correct score" buttons now require the clicking user to have the `lead` role in EffortLens. Grant it with `effortlens users grant <slack id> lead`; other users get a private message explaining this and nothing is saved.

## 0.1.0 - 2026-11-29

First public release.

- Customer effort score (1-7) from structural signals plus model labels, computed by a fixed formula.
- Webhook API with signature verification and idempotent queueing.
- Postgres job queue and worker with retries; `dry-run`, `shadow` and `live` modes.
- Zendesk source (verified against mocked HTTP only, not a live account) and a file source for demos.
- Slack alerts with correction buttons; corrections are stored and written back to the source.
- Labelers: Anthropic (default), OpenAI, Ollama, an offline fake, and an experimental Laya adapter.
- Backtest harness with a synthetic, scenario-labelled dataset.
