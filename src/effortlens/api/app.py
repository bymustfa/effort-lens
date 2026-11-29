"""The HTTP application. It only receives events; it never calls a model."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from effortlens.api import health, slack, zendesk
from effortlens.config import AppConfig, Secrets
from effortlens.core.ports import TicketSource
from effortlens.db.session import SessionFactory


def create_app(
    *,
    config: AppConfig,
    secrets: Secrets,
    session_factory: SessionFactory,
    source: TicketSource | None = None,
    slack_handler: Any | None = None,
) -> FastAPI:
    """Build the app.

    `slack_handler` is a `slack_bolt.adapter.fastapi.SlackRequestHandler`,
    or None when Slack runs in Socket Mode or is not configured.
    """
    app = FastAPI(title="EffortLens", version="0.1.0")
    app.state.config = config
    app.state.secrets = secrets
    app.state.session_factory = session_factory
    app.state.source = source
    app.state.slack_handler = slack_handler

    app.include_router(health.router)
    app.include_router(zendesk.router)
    app.include_router(slack.router)
    return app
