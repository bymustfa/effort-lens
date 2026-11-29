# Zendesk

EffortLens reads ticket history from Zendesk and writes the score back as
custom fields, tags and an internal note. The core never talks to Zendesk
directly; `effortlens.adapters.sources.zendesk.ZendeskSource` implements the
`TicketSource` protocol.

> **Status: verified against mocked HTTP responses only.** The adapter and
> `scripts/setup_zendesk.py` were written from the public Zendesk Support API
> v2 documentation and tested with respx mocks. They have **not** been run
> against a live Zendesk account. Before relying on them, run the setup script
> with `--dry-run`, try EffortLens in `dry-run` or `shadow` mode on a sandbox
> or trial account, and check the endpoints and fields listed
> [below](#endpoints-and-fields-relied-on) against the current Zendesk docs.
> Corrections are welcome.

## 1. Create an API token

1. Admin Center > Apps and integrations > APIs > Zendesk API.
2. Enable token access and add an API token. Copy it once; Zendesk will not
   show it again.
3. Use a dedicated agent account for EffortLens (the *integration user*). Its
   email is the one you put in `ZENDESK_EMAIL`. The trigger ignores updates
   made by this user, so do not use a person's everyday account.

Put the credentials in the environment (or a local, gitignored `.env`), never
in a committed file:

```sh
export ZENDESK_SUBDOMAIN=acme            # for acme.zendesk.com
export ZENDESK_EMAIL=effortlens-bot@acme.example
export ZENDESK_API_TOKEN=...             # from step 2
export ZENDESK_WEBHOOK_SECRET=...        # see step 2 below, after the webhook exists
```

Authentication is HTTP basic auth with `{email}/token` as the user name and
the API token as the password.

## 2. Run the setup script

```sh
python scripts/setup_zendesk.py --public-url https://effortlens.example.com --dry-run
python scripts/setup_zendesk.py --public-url https://effortlens.example.com
```

`--public-url` is the base URL where Zendesk can reach the EffortLens API (for
local testing, an ngrok or Cloudflare Tunnel URL). The script is idempotent:
objects that already exist (matched by title or name) are left alone. With
`--dry-run` it only reads (or, without credentials, reads nothing) and prints
the plan.

It creates:

| Object | Details |
| --- | --- |
| Ticket field `Effort Score` | type `decimal` |
| Ticket field `Effort Category` | type `text` |
| Ticket field `Effort Confidence` | type `decimal` |
| Webhook `EffortLens` | `POST {public-url}/webhooks/zendesk`, `request_format: json`, subscription `conditional_ticket_events` (that is, triggered by a trigger) |
| Trigger `EffortLens: score ticket on public comment` | see below |

Trigger conditions (all must hold):

- `comment_is_public` is `true` — a public comment was added (on create or on update; there is deliberately no "Ticket is Created/Updated" condition, so both fire);
- `current_user` is not the integration user (its id is read from `GET /users/me.json`).

Trigger action: notify the webhook with this JSON body:

```json
{"ticket_id": "{{ticket.id}}", "event_id": "{{ticket.id}}-{{ticket.updated_at_with_timestamp}}", "updater_email": "{{current_user.email}}"}
```

**Webhook signing secret.** Zendesk generates the signing secret itself; as far
as we know it cannot be chosen when the webhook is created. After the webhook
exists, copy it from Admin Center > Apps and integrations > Webhooks >
EffortLens > Signing secret > Reveal, and set `ZENDESK_WEBHOOK_SECRET` to it.
If the variable is already set when the script runs, the script compares it
with the secret from `GET /webhooks/{id}/signing_secret` and tells you whether
they match. It never prints the secret.

### Manual alternative (Admin Center)

1. **Fields:** Objects and rules > Tickets > Fields > Add field. Create
   `Effort Score` (Decimal), `Effort Category` (Text) and `Effort Confidence`
   (Decimal). The titles must match exactly: EffortLens finds the fields by
   title. They do not need to be visible to end users. Do not add them to
   required fields.
2. **Webhook:** Apps and integrations > Webhooks > Create webhook > "Trigger
   or automation". Endpoint `{public-url}/webhooks/zendesk`, method POST,
   format JSON, no authentication (requests are verified by signature).
3. **Trigger:** Objects and rules > Business rules > Triggers > Add trigger.
   Conditions, *Meet ALL*: "Comment" *is* "Public"; "Current user" *is not*
   the integration user. Action: "Notify by > Active webhook" > EffortLens,
   with the JSON body above.

## What EffortLens writes

On each scored ticket (`write_score`), one `PUT /tickets/{id}.json`:

- custom fields: `Effort Score` = the CES rounded to 2 decimals,
  `Effort Category` = the category (`billing`, `hardware`, `onboarding`,
  `software`, `other`), `Effort Confidence` = label confidence (2 decimals);
- tags, via `additional_tags` / `remove_tags` (other tags are never touched):
  - `effortlens_scored` is always added;
  - `effort_high` is added when CES ≥ the high threshold (default 5.0), and removed otherwise;
  - `effort_uncertain` is added when the labels were below the confidence floor, and removed otherwise;
- an internal note (`comment.public = false`) with the score, category,
  business impact, confidence, the model's reason, the non-zero breakdown
  lines and the model / prompt version.

Idempotency: before writing, the ticket is read. If `Effort Score` already
holds this score, no note is added; if fields and tags are also already
correct, nothing is written at all.

On a human correction (`write_correction`): `Effort Score` is set to the new
value, `effort_high` is added or removed to match it, and an internal note
"EffortLens: effort score corrected from X to Y by Z." is added.

## Loop prevention

Writing to a ticket is itself a ticket update and could fire the trigger
again. Three things stop the loop:

1. The trigger requires a **public** comment. EffortLens only adds internal
   notes.
2. The trigger excludes updates by the **integration user** (`current_user is not ...`).
3. The webhook body carries `updater_email`; the EffortLens API ignores
   payloads whose `updater_email` is its own `ZENDESK_EMAIL`.

## Rate limits

Zendesk limits API requests per minute per account, depending on the plan, and
also limits updates to a single ticket in a short window. Check the current
numbers in the Zendesk "Rate limits" documentation. Scoring one ticket costs
roughly: 1 ticket read + comment pages + audit pages + 1 search, plus 1 ticket
read and 1 update to write the score (and one `ticket_fields` listing per
process, cached).

On HTTP 429 the adapter waits for `Retry-After` seconds and retries once, if
that is no more than `max_retry_wait` (default 5 s). Otherwise it raises
`SourceUnavailable` and the worker retries the job later with backoff. 5xx
responses, timeouts and connection errors also raise `SourceUnavailable`. 404
raises `TicketNotFound`. Any other 4xx raises `EffortLensError` naming the
status and endpoint (never the credentials) and is not retried.

## Endpoints and fields relied on

Base URL `https://{subdomain}.zendesk.com/api/v2`. Please check these against
the current docs; this list is the complete surface area.

**Adapter (`ZendeskSource`)**

| Call | Used for | Fields read or sent |
| --- | --- | --- |
| `GET /tickets/{id}.json` | ticket header; also re-read before writing | `ticket.subject`, `status`, `created_at`, `requester_id`, `via.channel`, `tags`, `custom_fields[].id/value` |
| `GET /tickets/{id}/comments.json?page[size]=100` | comments | `comments[].id`, `author_id`, `body` (fallback `plain_body`), `public`, `created_at`, `via.channel` |
| `GET /tickets/{id}/audits.json?page[size]=100` | transfers and reopens | `audits[].created_at`, `audits[].events[]` with `type == "Change"`, `field_name` (`group_id`, `status`), `previous_value`, `value` |
| `GET /search.json?query=...` | previous tickets | query `type:ticket requester:{requester_id} created>{date} created<{date}`; `results[].id`, `subject`, `created_at`, `result_type` |
| `GET /ticket_fields.json` | resolve custom field ids by title | `ticket_fields[].id`, `title` |
| `PUT /tickets/{id}.json` | write score / correction | `ticket.custom_fields[{id, value}]`, `ticket.additional_tags`, `ticket.remove_tags`, `ticket.comment{body, public: false}` |

Pagination: both cursor pagination (`meta.has_more` + `links.next`) and offset
pagination (`next_page`) are followed.

Mapping rules:

- `author_role` is `customer` when the comment's `author_id` equals the
  ticket's `requester_id`, otherwise `agent`.
- A transfer is an audit `Change` event on `group_id` from one non-null group
  to a different non-null group (assigning the first group, or clearing it,
  is not a transfer). One timestamp (the audit's `created_at`) per event.
- A reopen is an audit `Change` event on `status` from `solved`/`closed` to
  `open`/`pending`/`new`.
- Previous tickets: search results created in the 30 days before this
  ticket's `created_at`, excluding this ticket. Search dates are
  day-granular, so the query is one day wider and the window is applied
  exactly afterwards. Search results are indexed with a delay, so a ticket
  created a moment ago may be missing.
- All timestamps are converted to timezone-aware UTC; comments are sorted
  oldest first.

**Setup script (`scripts/setup_zendesk.py`)**

| Call | Used for |
| --- | --- |
| `GET /users/me.json` | integration user id for the trigger condition |
| `GET /ticket_fields.json`, `POST /ticket_fields.json` | `{"ticket_field": {"type", "title", "description"}}` |
| `GET /webhooks`, `POST /webhooks` | `{"webhook": {"name", "status", "endpoint", "http_method", "request_format", "subscriptions"}}` |
| `GET /webhooks/{id}/signing_secret` | `signing_secret.secret`, compared with `ZENDESK_WEBHOOK_SECRET` |
| `GET /triggers.json`, `POST /triggers.json` | `{"trigger": {"title", "active", "conditions": {"all", "any"}, "actions": [{"field": "notification_webhook", "value": [webhook_id, json_body]}]}}` |

Assumptions most worth checking on a live account: that a `current_user`
trigger condition accepts a user id as its value; that `comment_is_public` with
value `"true"` matches "Comment is Public"; that decimal custom field values are
accepted as JSON numbers (they are compared tolerantly as strings or numbers
when read back); and that `additional_tags` / `remove_tags` work in the same
`PUT` as `custom_fields` and `comment`.
