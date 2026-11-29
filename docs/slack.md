# Slack setup

EffortLens posts an alert for each high-effort ticket and lets a support lead
react from the message:

- **Score looks right** records that the lead agrees with the score.
- **Correct score** (a 1–7 menu) stores the new score and writes it back to
  the ticket source (for Zendesk: the score field, tags and an internal note).

Every click is stored in the `corrections` table, agreement included. That
table is the evaluation and training set, so a "looks right" is as useful as
a correction. The message is then updated with a line such as
`Corrected 5.8 → 3 by @ana` or `Confirmed 5.8 by @ana`. If saving fails, only
the person who clicked sees an error message, and nothing is changed.

To sign in to the web UI with Slack, see [web-ui.md](web-ui.md).

## 1. Create the app from a manifest

Go to <https://api.slack.com/apps>, choose **Create New App → From an app
manifest**, pick your workspace and paste:

```yaml
display_information:
  name: EffortLens
  description: Flags support tickets that cost the customer a lot of effort.
features:
  bot_user:
    display_name: EffortLens
    always_online: true
oauth_config:
  scopes:
    bot:
      - chat:write
settings:
  interactivity:
    is_enabled: true
    # Only used in HTTP mode (production). Socket Mode ignores it.
    request_url: https://effortlens.example.com/slack/events
  org_deploy_enabled: false
  socket_mode_enabled: true
  token_rotation_enabled: false
```

`chat:write` is the only scope needed. EffortLens does not use
`chat:write.public`, so the bot only posts in channels it has been invited
to. That keeps alerts out of channels nobody chose for them.

Then **Install to Workspace**.

## 2. Set three environment variables

| Variable | Where to find it | Used for |
| --- | --- | --- |
| `SLACK_BOT_TOKEN` | OAuth & Permissions → Bot User OAuth Token (`xoxb-…`) | Posting and updating messages |
| `SLACK_SIGNING_SECRET` | Basic Information → App Credentials → Signing Secret | Verifying requests in HTTP mode |
| `SLACK_APP_TOKEN` | Basic Information → App-Level Tokens → Generate, scope `connections:write` (`xapp-…`) | Socket Mode |

Put them in `.env` or your secret store. Never commit them. Then set
`notifier.type: slack` in `config.yaml`.

## 3. Invite the bot to every alert channel

Alerts go to the channels in `escalation.routes`, `escalation.default_channel`
and `escalation.always_notify`. In each one, run:

```
/invite @EffortLens
```

If the bot is missing from a channel, the alert fails with a message that
names the channel (`not_in_channel` or `channel_not_found`). Slack outages
and rate limits are retried automatically; configuration errors are not.

## 4. Local development: Socket Mode

With Socket Mode the app opens an outgoing WebSocket to Slack, so you need no
public URL and no signing secret. Set `SLACK_BOT_TOKEN` and `SLACK_APP_TOKEN`
and start the Slack listener next to the worker:

```bash
uv run effortlens slack
```

Button clicks arrive over the socket.

Only people with the `lead` role (or higher) in EffortLens can use the
buttons. Grant it with `effortlens users grant <slack member id> lead`. Anyone
else gets a private message and nothing is saved.

## 5. Production: HTTP mode

1. In the app settings, turn **Socket Mode** off.
2. Under **Interactivity & Shortcuts**, set the Request URL to
   `https://<your-host>/slack/events`.
3. Set `SLACK_BOT_TOKEN` and `SLACK_SIGNING_SECRET` on the API server.
   `effortlens serve` mounts `/slack/events` when both are set.

The API checks every request's Slack signature before it does anything.
A request without a valid signature gets a 401. If Slack is not configured
for HTTP mode, `POST /slack/events` returns 503 with a short explanation.

## For developers

- Alert layout: `effortlens.adapters.notifiers.blocks.build_alert_blocks`.
  The actions block has `block_id` `effortlens:<decision_id>`. The button
  (`action_id` `effortlens_confirm`) has the decision id as its value. Each
  menu option (`action_id` `effortlens_correct`) has the value
  `<decision_id>:<score>`. The handlers need no other state.
- Handlers: `effortlens.adapters.notifiers.slack_app.build_bolt_app`.
  `run_socket_mode(app, app_token)` serves Socket Mode. For HTTP, wrap the
  same app in `slack_bolt.adapter.fastapi.SlackRequestHandler` and pass it to
  `create_app(slack_handler=...)`.
- Storage: `effortlens.adapters.notifiers.corrections.apply_correction` and
  `confirm_score`. Both take a session and do not commit.
- Without Slack, `ConsoleNotifier` prints alerts to stdout.
