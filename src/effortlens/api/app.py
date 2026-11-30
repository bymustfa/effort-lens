"""The HTTP application: webhooks, the web UI's API and the built web UI.

It receives events and serves the UI; it never scores a ticket itself. The
one place it calls a model is the playground (`api/v1/playground.py`),
which saves nothing.
"""

from __future__ import annotations

import secrets as pysecrets
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from starlette.middleware.sessions import SessionMiddleware

from effortlens.api import auth, health, slack, v1, zendesk
from effortlens.config import AppConfig, Secrets
from effortlens.core.ports import TicketSource
from effortlens.db.session import SessionFactory
from effortlens.net import is_local_url

# web/dist next to src/ in a checkout. The Docker image sets the path itself.
DEFAULT_WEB_DIST = Path(__file__).resolve().parents[3] / "web" / "dist"


def create_app(
    *,
    config: AppConfig,
    secrets: Secrets,
    session_factory: SessionFactory,
    source: TicketSource | None = None,
    slack_handler: Any | None = None,
    web_dist: Path | None = None,
) -> FastAPI:
    """Build the app.

    `slack_handler` is a `slack_bolt.adapter.fastapi.SlackRequestHandler`,
    or None when Slack runs in Socket Mode or is not configured.
    `web_dist` is the built web UI; when it has no index.html, only the API
    is served.
    """
    app = FastAPI(title="EffortLens", version="0.2.0")
    app.state.config = config
    app.state.secrets = secrets
    app.state.session_factory = session_factory
    app.state.source = source
    app.state.slack_handler = slack_handler

    app.add_middleware(
        SessionMiddleware,
        # Without a secret, sessions last until the process restarts.
        secret_key=secrets.session_secret or pysecrets.token_urlsafe(32),
        session_cookie="effortlens_session",
        max_age=auth.SESSION_MAX_AGE,
        same_site="lax",
        # Secure everywhere but this machine, whatever ui.base_url's scheme says:
        # a base_url mistyped as http:// must not send the cookie in clear text.
        https_only=not is_local_url(config.ui.base_url),
    )

    app.include_router(health.router)
    app.include_router(zendesk.router)
    app.include_router(slack.router)
    app.include_router(v1.router)
    _mount_web(app, web_dist)
    return app


def _mount_web(app: FastAPI, web_dist: Path | None) -> None:
    """Serve the single-page app: real files as is, every other path as index.html."""
    root = web_dist.resolve() if web_dist is not None else None
    if root is None or not (root / "index.html").is_file():
        return
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
