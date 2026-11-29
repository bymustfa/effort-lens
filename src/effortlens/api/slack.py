"""Slack interactivity over HTTP. Bolt verifies the request signature."""

from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

router = APIRouter()


@router.post("/slack/events")
async def slack_events(request: Request) -> Response:
    handler = getattr(request.app.state, "slack_handler", None)
    if handler is None:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Slack HTTP mode is not configured. Set SLACK_BOT_TOKEN and "
                "SLACK_SIGNING_SECRET, or run Slack in Socket Mode with SLACK_APP_TOKEN."
            },
        )
    # The bolt FastAPI adapter is async; dispatching to the sync App is quick.
    return cast(Response, await handler.handle(request))
