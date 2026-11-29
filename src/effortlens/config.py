"""Configuration.

Behaviour (weights, thresholds, routes, mode) lives in a YAML file that is
safe to commit. Secrets come from environment variables only and are never
written to disk by this project.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from effortlens.core.models import BusinessImpact, Mode


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Weights(_Strict):
    """Points added to the base score of 1.0. See docs/scoring.md."""

    customer_messages_min: int = 3
    customer_messages: float = 1.5
    transfer_each: float = 0.75
    transfer_max: float = 2.0
    repeat_topic_30d: float = 1.0
    reopen: float = 1.0
    channel_switch: float = 0.5
    wait_hours_min: float = 24.0
    wait: float = 0.5
    impact: dict[BusinessImpact, float] = Field(
        default_factory=lambda: {
            BusinessImpact.NONE: 0.0,
            BusinessImpact.DEGRADED: 1.0,
            BusinessImpact.BLOCKED: 2.0,
        }
    )
    frustration_each: float = 0.5
    repeating_info: float = 0.5


class AlwaysNotify(_Strict):
    business_impact: BusinessImpact
    channel: str


class Escalation(_Strict):
    threshold: float = 5.0
    cooldown_hours: float = 12.0
    # Inside the cooldown, alert again only if the score rose by at least this.
    rescore_delta: float = 1.0
    # Labels below this confidence mark the ticket "uncertain".
    min_confidence: float = 0.6
    # category -> channel
    routes: dict[str, str] = Field(default_factory=dict)
    default_channel: str = "#support-leads"
    always_notify: list[AlwaysNotify] = Field(default_factory=list)


class LLMConfig(_Strict):
    provider: Literal["anthropic", "openai", "ollama", "laya", "fake"] = "anthropic"
    model: str = "claude-sonnet-5-5"
    prompt_version: str = "v1"
    timeout_seconds: float = 30.0


class SourceConfig(_Strict):
    type: Literal["zendesk", "file"] = "file"
    # For type "file": a JSONL file of TicketHistory objects.
    path: str = "data/demo/tickets.jsonl"
    # For type "file": where score and correction write-backs are appended as
    # JSON lines. Unset keeps them in memory only. The input file is never changed.
    out_path: str | None = None


class NotifierConfig(_Strict):
    type: Literal["slack", "console"] = "console"


class UIConfig(_Strict):
    # Public address of the web UI, used for the Slack sign-in redirect and
    # for "details" links in alerts. No trailing slash.
    base_url: str = "http://localhost:8000"


class AppConfig(_Strict):
    mode: Mode = Mode.DRY_RUN
    mask_pii: bool = True
    weights: Weights = Field(default_factory=Weights)
    escalation: Escalation = Field(default_factory=Escalation)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    source: SourceConfig = Field(default_factory=SourceConfig)
    notifier: NotifierConfig = Field(default_factory=NotifierConfig)
    ui: UIConfig = Field(default_factory=UIConfig)


class Secrets(BaseSettings):
    """Read from the environment (and from a local .env, if present)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://effortlens:effortlens@localhost:54329/effortlens"

    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    ollama_base_url: str = "http://localhost:11434"

    zendesk_subdomain: str | None = None
    zendesk_email: str | None = None
    zendesk_api_token: str | None = None
    zendesk_webhook_secret: str | None = None

    slack_bot_token: str | None = None
    slack_signing_secret: str | None = None
    slack_app_token: str | None = None

    # Web UI sign-in ("Sign in with Slack", OpenID Connect).
    slack_client_id: str | None = None
    slack_client_secret: str | None = None
    # Only members of this workspace may sign in.
    slack_team_id: str | None = None
    # Signs the session cookie. Long and random; rotating it signs everyone out.
    session_secret: str | None = None
    # Password-less web sign-in for local development and tests. Never in production.
    effortlens_dev_login: bool = False


def load_config(path: str | Path | None = None) -> AppConfig:
    """Load config from YAML. With no path, return the defaults."""
    if path is None:
        return AppConfig()
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return AppConfig.model_validate(raw)
