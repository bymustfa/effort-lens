"""Post alerts to Slack with chat.postMessage."""

from __future__ import annotations

import http.client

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
    def __init__(self, bot_token: str, *, client: WebClient | None = None) -> None:
        self._client = client or WebClient(token=bot_token)

    def notify(self, alert: Alert) -> str | None:
        """Post the alert and return "<channel_id>:<ts>"."""
        try:
            response = self._client.chat_postMessage(
                channel=alert.channel,
                text=alert_text(alert),
                blocks=build_alert_blocks(alert),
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
