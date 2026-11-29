"""The interactive side of the Slack alert: "Score looks right" and "Correct score".

The same bolt App serves both transports: Socket Mode for local development
(no signing secret, no public URL) and HTTP mode behind `POST /slack/events`,
where bolt verifies the request signature itself.
"""

from __future__ import annotations

import logging
import secrets
from typing import Any

from slack_bolt import Ack, App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk import WebClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.adapters.notifiers.blocks import (
    CONFIRM_ACTION_ID,
    CORRECT_ACTION_ID,
    format_score,
)
from effortlens.adapters.notifiers.corrections import (
    apply_correction,
    confirm_score,
    corrected_by_label,
)
from effortlens.core.errors import EffortLensError
from effortlens.core.ports import TicketSource
from effortlens.db.models import Role, User
from effortlens.db.session import SessionFactory, session_scope

log = logging.getLogger(__name__)


def _user(body: dict[str, Any]) -> tuple[str, str]:
    """(user id, value for corrected_by)."""
    user = body.get("user") or {}
    user_id = str(user.get("id", "unknown"))
    name = user.get("username") or user.get("name")
    return user_id, corrected_by_label(name, user_id)


def _may_correct(session: Session, slack_user_id: str) -> bool:
    """Only people with the lead role in EffortLens may confirm or correct a score."""
    user = session.scalars(select(User).where(User.slack_user_id == slack_user_id)).first()
    return user is not None and Role.rank(user.role) >= Role.rank(Role.LEAD)


def _action(body: dict[str, Any]) -> dict[str, Any]:
    actions = body.get("actions") or [{}]
    return dict(actions[0])


class _NotLead(Exception):
    """The clicking Slack user lacks the lead role in EffortLens."""


def _parse_decision_id(raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        raise EffortLensError(
            f"This message carries an invalid decision id: {raw[:32]!r}"
        ) from None


def _append_context(client: WebClient, body: dict[str, Any], line: str) -> None:
    """Add one context line to the original message, keeping everything else."""
    message = body.get("message")
    container = body.get("container") or {}
    channel = container.get("channel_id") or (body.get("channel") or {}).get("id")
    ts = container.get("message_ts") or (message or {}).get("ts")
    if not message or not channel or not ts:
        log.warning("Slack action without an updatable message; skipping chat.update")
        return
    blocks = [*message.get("blocks", []), _context(line)]
    client.chat_update(channel=channel, ts=ts, blocks=blocks, text=message.get("text", line))


def _context(line: str) -> dict[str, Any]:
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": line}]}


def _tell_user(client: WebClient, body: dict[str, Any], text: str) -> None:
    channel = (body.get("channel") or {}).get("id") or (body.get("container") or {}).get(
        "channel_id"
    )
    user_id, _ = _user(body)
    if not channel:
        log.warning("Cannot tell the Slack user about a failure: %s", text)
        return
    try:
        client.chat_postEphemeral(channel=channel, user=user_id, text=text)
    except Exception:
        log.exception("Could not send an ephemeral message to %s", user_id)


def build_bolt_app(
    *,
    bot_token: str,
    signing_secret: str | None,
    session_factory: SessionFactory,
    source: TicketSource | None,
    client: WebClient | None = None,
) -> App:
    """Build the bolt App with both action handlers registered.

    Pass signing_secret=None for Socket Mode. Bolt skips signature checks for
    Socket Mode requests; HTTP requests then fail verification against a
    random secret, which is the safe default.
    """
    app = App(
        client=client or WebClient(token=bot_token),
        # A secret is always set so bolt never falls back to SLACK_SIGNING_SECRET.
        signing_secret=signing_secret or secrets.token_hex(32),
    )
    # Bolt builds a fresh WebClient per request; use the app's own client so
    # an injected one (tests, proxies) is what actually talks to Slack.
    slack = app.client

    def handle(body: dict[str, Any], *, confirm: bool) -> None:
        user_id, corrected_by = _user(body)
        action = _action(body)
        try:
            if confirm:
                decision_id = _parse_decision_id(str(action.get("value", "")))
                with session_scope(session_factory) as session:
                    if not _may_correct(session, user_id):
                        raise _NotLead
                    row = confirm_score(session, decision_id=decision_id, corrected_by=corrected_by)
                    line = f"Confirmed {format_score(row.new_score)} by <@{user_id}>"
            else:
                raw = str((action.get("selected_option") or {}).get("value", ""))
                decision_raw, _, score_raw = raw.rpartition(":")
                decision_id = _parse_decision_id(decision_raw)
                try:
                    new_score = float(score_raw)
                except ValueError:
                    raise EffortLensError(f"Invalid score {score_raw[:32]!r}") from None
                with session_scope(session_factory) as session:
                    if not _may_correct(session, user_id):
                        raise _NotLead
                    row = apply_correction(
                        session,
                        source,
                        decision_id=decision_id,
                        new_score=new_score,
                        corrected_by=corrected_by,
                    )
                    line = (
                        f"Corrected {format_score(row.old_score)} → "
                        f"{format_score(row.new_score)} by <@{user_id}>"
                    )
        except _NotLead:
            log.warning("Slack correction refused: %s has no lead role", user_id)
            _tell_user(
                slack,
                body,
                "You need the lead role in EffortLens to do that. An admin can grant it with "
                f"`effortlens users grant {user_id} lead`.",
            )
            return
        except EffortLensError as e:
            log.warning("Slack correction failed: %s", e)
            _tell_user(slack, body, f"EffortLens could not save that: {e}")
            return
        except Exception:
            log.exception("Slack correction failed")
            _tell_user(
                slack,
                body,
                "EffortLens could not save that because of an internal error. "
                "Nothing was changed; please try again.",
            )
            return

        try:
            _append_context(slack, body, line)
        except Exception:
            log.exception("Could not update the Slack message")
            _tell_user(slack, body, f"Saved ({line}), but the message could not be updated.")

    @app.action(CONFIRM_ACTION_ID)
    def on_confirm(ack: Ack, body: dict[str, Any]) -> None:
        ack()
        handle(body, confirm=True)

    @app.action(CORRECT_ACTION_ID)
    def on_correct(ack: Ack, body: dict[str, Any]) -> None:
        ack()
        handle(body, confirm=False)

    return app


def run_socket_mode(app: App, app_token: str) -> None:
    """Connect over Socket Mode and serve actions until interrupted. Blocks."""
    SocketModeHandler(app, app_token).start()  # type: ignore[no-untyped-call]
