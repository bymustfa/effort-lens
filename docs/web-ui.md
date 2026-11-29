# Web UI

The web UI shows what EffortLens decided and lets people act on it: review
uncertain tickets, correct scores, label tickets, run evaluations and change
the scoring rules. It is a single-page app (React, built with Vite) served by
the same process as the API, under `/api/v1`. English and Turkish are
available.

## Pages and roles

Every user has one role. Each role can do everything the roles before it can:
`viewer`, `lead`, `admin`, `developer`. The API enforces roles; the UI only
hides what you cannot use. New users start as `viewer`.

| Page | Minimum role | What it does |
| --- | --- | --- |
| Overview | viewer | Score distribution, volumes and escalations. |
| Decisions | viewer | List and detail of every decision, filters, CSV export, masked ticket history. |
| Eval | viewer | Evaluation runs, targets and run comparison. |
| Notifications | viewer | Alerts that were sent, with channel and message reference. |
| Uncertain | lead | Queue of tickets the model was unsure about; confirm or correct. |
| Corrections | lead | Confirmations and corrections, summary and audit trail; rescore a ticket. |
| Labeling | lead | Label tickets one by one to build the gold set; shows agreement. |
| Playground | lead | Score a pasted conversation. Nothing is saved or sent. |
| Settings | admin | Mode, weights and escalation rules, simulator, history and undo. Leads can use the simulator through the API. |
| Jobs | admin | Queue state; retry or cancel jobs. |
| Integrations | admin | Health of the ticket source, notifier and model; test calls. |
| Users | admin | Change roles. |

Admins can start eval runs (with a cost estimate first) and read unmasked
ticket history. The `developer` role has the same pages as `admin`. The only
difference is that an admin cannot grant `developer` or change a developer's
role.

Signing out ends every session of that user, on all devices. The Slack
correction buttons use the same roles: the person who clicks must have at
least `lead`.

Slack alerts include a link to the decision in the UI, built from
`ui.base_url`.

## Run it locally

```bash
docker compose up -d postgres
uv sync
cp .env.example .env
uv run effortlens migrate
uv run effortlens demo
```

Build the UI once and let the API serve it:

```bash
cd web && npm ci && npm run gen:api && npm run build && cd ..
EFFORTLENS_DEV_LOGIN=1 uv run effortlens serve
```

Open <http://localhost:8000>. `EFFORTLENS_DEV_LOGIN=1` adds a sign-in without
Slack. `serve` refuses to start with it on a host that is not loopback, so use
it for local work only. The dev login user starts as `viewer`; give it a role
with `uv run effortlens users grant UDEV admin`.

For UI development, run the API and the Vite dev server side by side:

```bash
EFFORTLENS_DEV_LOGIN=1 uv run effortlens serve      # API on :8000
cd web && npm ci && npm run gen:api && npm run dev  # UI on :5173
```

Vite proxies `/api` to `http://127.0.0.1:8000` (set `EFFORTLENS_API` to change
it), so the browser sees one origin and the session cookie works.
`npm run gen:api` writes `web/openapi.json` and `web/src/api/schema.d.ts`
from the API. Neither file is committed; run it again after the API changes.
Other scripts: `npm run typecheck`, `npm run lint`, `npm test`.

## Docker

The image builds the UI and the API together:

```bash
docker build -t effortlens:dev .
docker run --rm -p 8000:8000 \
  -e DATABASE_URL=postgresql+psycopg://effortlens:effortlens@host.docker.internal:54329/effortlens \
  -e SESSION_SECRET=... -e SLACK_CLIENT_ID=... -e SLACK_CLIENT_SECRET=... \
  -e SLACK_TEAM_ID=... effortlens:dev
```

The build has three stages: the Python environment (which also prints the
OpenAPI schema), a Node stage that generates the API types from that schema
and runs `npm run build`, and the final image with the result in
`/app/web/dist`. Set `EFFORTLENS_WEB_DIST` to serve the UI from another
directory. Do not set `EFFORTLENS_DEV_LOGIN` in a container: it listens on
`0.0.0.0`, so `serve` refuses it.

Run `effortlens migrate` against the database before the first start and
after each upgrade.

## Sign in with Slack

Users sign in with Slack OpenID Connect. Only members of one workspace can
sign in.

1. In your Slack app (the one from [slack.md](slack.md), or a new one), open
   **OAuth & Permissions** and add the user scopes `openid` and `profile`.
   The UI requests exactly `openid profile`.
2. Add the redirect URL `<ui.base_url>/api/v1/auth/slack/callback`, for
   example `https://effortlens.example.com/api/v1/auth/slack/callback`.
3. Set `ui.base_url` in `config.yaml` to the public address of the UI, with
   no trailing slash (default `http://localhost:8000`). It must match the
   redirect URL.
4. Set these environment variables:

| Variable | Value |
| --- | --- |
| `SLACK_CLIENT_ID` | Client ID from **Basic Information**. |
| `SLACK_CLIENT_SECRET` | Client secret from the same page. |
| `SLACK_TEAM_ID` | Workspace id (`T...`). Members of other workspaces are refused. |
| `SESSION_SECRET` | Long random string that signs the session cookie. Rotating it signs everyone out. |

Keep these in the environment or in `.env`, never in `config.yaml`.

### First admin

Nobody has a role above `viewer` at first. Sign in once, find your Slack
member id (profile menu, **Copy member ID**), then grant yourself a role from
the command line:

```bash
uv run effortlens users grant U012ABCDEF developer
```

The command also creates the user if they have not signed in yet. After that,
admins can change roles on the Users page. Nobody can change their own role,
grant a role above their own, or change someone ranked above them. Role
changes are written to the audit log.

## Settings in the database

The Settings page edits `mode`, `weights` and `escalation`. Saved values are
stored in the database and override `config.yaml` while the app runs. Other
settings (`llm`, `source`, `notifier`, `ui`, `mask_pii`) are shown read-only
and still come from the YAML file.

- Every change is saved with the version you edited; if someone else saved in
  the meantime, you get a conflict and nothing is overwritten.
- Before saving, the simulator replays recent decisions (up to 90 days) with
  the new values and shows which scores and escalations would change.
- Switching to `live` mode asks you to type `live`.
- Each change is in the history (audit log) and can be undone.

## Data access and cost

- Ticket history is masked like the rest of EffortLens. Unmasked history is
  admin-only and every request is audited.
- The playground makes one model call per run, so it costs money. It is rate
  limited to 5 runs per minute per user, and the counter lives in the process
  memory: each server process counts on its own and a restart resets it.
- Eval runs show a cost estimate before they start.
