"""Post alerts to Slack with chat.postMessage."""

from __future__ import annotations

import http.client
import re
from collections.abc import Iterable
from typing import Any

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from effortlens.adapters.notifiers.blocks import alert_text, build_alert_blocks
from effortlens.core.errors import ConfigurationError, NotifierUnavailable
from effortlens.core.models import Alert

_RETRYABLE = {
    "ratelimited",
    "rate_limited",
    "service_unavailable",
    "fatal_error",
    "internal_error",
    "request_timeout",
}
_CHANNEL_ID = re.compile(r"^[CG][A-Z0-9]{8,}$")
_CHANNEL_ERRORS = {"channel_not_found", "not_in_channel", "is_archived"}
_AUTH_ERRORS = {
    "invalid_auth",
    "not_authed",
    "account_inactive",
    "token_revoked",
    "token_expired",
    "not_allowed_token_type",
}


def _config_error(code: str, channel: str) -> ConfigurationError:
    if code in _CHANNEL_ERRORS:
        return ConfigurationError(
            f"Slack cannot post to {channel!r} ({code}). Check that the channel exists, is not "
            "archived, and that the bot is a member: run `/invite @EffortLens` in the channel, "
            "or fix the channel name in the escalation routes."
        )
    if code in _AUTH_ERRORS:
        return ConfigurationError(
            f"Slack rejected the bot token ({code}). Set SLACK_BOT_TOKEN to the app's current "
            "Bot User OAuth Token (xoxb-...) and reinstall the app if it was revoked."
        )
    if code == "missing_scope":
        return ConfigurationError(
            "The Slack app lacks the chat:write scope. Add it under OAuth & Permissions and "
            "reinstall the app to the workspace."
        )
    return ConfigurationError(f"Slack rejected the alert for {channel!r}: {code}")


class SlackNotifier:
    def __init__(
        self,
        bot_token: str,
        *,
        client: WebClient | None = None,
        base_url: str | None = None,
    ) -> None:
        self._client = client or WebClient(token=bot_token)
        # Public web UI address; alerts link to the decision's page when set.
        self._base_url = base_url

    def notify(self, alert: Alert) -> str | None:
        """Post the alert and return "<channel_id>:<ts>"."""
        try:
            response = self._client.chat_postMessage(
                channel=alert.channel,
                text=alert_text(alert),
                blocks=build_alert_blocks(alert, self._base_url),
                unfurl_links=False,
                unfurl_media=False,
            )
        except SlackApiError as e:
            status = getattr(e.response, "status_code", 200)
            code = str(e.response.get("error", "")) if e.response is not None else ""
            if code in _RETRYABLE or status == 429 or status >= 500:
                raise NotifierUnavailable(f"Slack unavailable: {code or status}") from e
            raise _config_error(code or f"HTTP {status}", alert.channel) from e
        except (OSError, http.client.HTTPException) as e:
            # URLError, timeouts and connection resets are all OSError subclasses.
            raise NotifierUnavailable(f"Cannot reach Slack: {type(e).__name__}") from e
        return f"{response['channel']}:{response['ts']}"

    def check(self, channels: Iterable[str] = ()) -> dict[str, Any]:
        """Probe the bot token and its access to `channels`.

        Never raises. Returns {"ok", "error", "bot", "channels"}; errors are
        Slack error codes, never the token.
        """
        out: dict[str, Any] = {"ok": False, "error": None, "bot": None, "channels": []}
        try:
            auth = self._client.auth_test()
            out["bot"] = {
                "team": auth.get("team"),
                "user": auth.get("user"),
                "bot_id": auth.get("bot_id"),
            }
        except SlackApiError as e:
            out["error"] = _error_code(e)
            return out
        except (OSError, http.client.HTTPException) as e:
            out["error"] = f"unreachable ({type(e).__name__})"
            return out

        wanted = list(dict.fromkeys(channels))
        members: dict[str, bool] | None = None
        list_error: str | None = None
        if any(not _CHANNEL_ID.match(c) for c in wanted):
            try:
                members = self._member_channels()
            except SlackApiError as e:
                list_error = _error_code(e)
            except (OSError, http.client.HTTPException) as e:
                list_error = f"unreachable ({type(e).__name__})"
        for channel in wanted:
            out["channels"].append(self._check_channel(channel, members, list_error))
        out["ok"] = all(c["ok"] for c in out["channels"])
        if not out["ok"]:
            out["error"] = "Some channels are not reachable"
        return out

    def _member_channels(self) -> dict[str, bool]:
        """Channel name -> whether the bot is a member, for all non-archived channels."""
        found: dict[str, bool] = {}
        cursor: str | None = None
        for _ in range(50):
            page = self._client.conversations_list(
                types="public_channel,private_channel",
                exclude_archived=True,
                limit=200,
                cursor=cursor,
            )
            for c in page.get("channels") or []:
                found[str(c.get("name"))] = bool(c.get("is_member"))
            cursor = (page.get("response_metadata") or {}).get("next_cursor") or None
            if not cursor:
                break
        return found

    def _check_channel(
        self, channel: str, members: dict[str, bool] | None, list_error: str | None
    ) -> dict[str, Any]:
        row: dict[str, Any] = {"channel": channel, "ok": False, "error": None}
        if _CHANNEL_ID.match(channel):
            try:
                info = self._client.conversations_info(channel=channel)
            except SlackApiError as e:
                row["error"] = _error_code(e)
            except (OSError, http.client.HTTPException) as e:
                row["error"] = f"unreachable ({type(e).__name__})"
            else:
                row["ok"] = bool((info.get("channel") or {}).get("is_member"))
                row["error"] = None if row["ok"] else "not_in_channel"
            return row
        if members is None:
            row["error"] = list_error or "unknown"
            return row
        name = channel.lstrip("#")
        if name not in members:
            row["error"] = "channel_not_found"
        elif not members[name]:
            row["error"] = "not_in_channel"
        else:
            row["ok"] = True
        return row


def _error_code(e: SlackApiError) -> str:
    return str(e.response.get("error", "")) if e.response is not None else "unknown"
