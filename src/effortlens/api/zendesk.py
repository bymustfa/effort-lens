"""Zendesk webhook: verify, enqueue, return. Scoring happens in the worker."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from effortlens.api.deps import get_secrets, get_session
from effortlens.config import Secrets
from effortlens.worker.queue import enqueue

logger = logging.getLogger(__name__)

router = APIRouter()

SIGNATURE_HEADER = "X-Zendesk-Webhook-Signature"
TIMESTAMP_HEADER = "X-Zendesk-Webhook-Signature-Timestamp"
INVOCATION_ID_HEADER = "X-Zendesk-Webhook-Invocation-Id"

# Signed requests older (or further in the future) than this are rejected.
MAX_TIMESTAMP_SKEW = timedelta(minutes=5)

# Match the column sizes in db.models.Job.
MAX_TICKET_ID_LENGTH = 64
MAX_EVENT_ID_LENGTH = 128


class PayloadError(ValueError):
    """The webhook body is not what a Zendesk trigger should send."""


@dataclass(frozen=True)
class WebhookPayload:
    ticket_id: str
    event_id: str | None
    updater_email: str | None


def compute_signature(secret: str, timestamp: str, body: bytes) -> str:
    """base64(HMAC-SHA256(secret, timestamp + body)), as Zendesk signs it."""
    mac = hmac.new(secret.encode(), timestamp.encode() + body, hashlib.sha256)
    return base64.b64encode(mac.digest()).decode()


def parse_timestamp(value: str) -> datetime | None:
    """Parse an ISO-8601 timestamp (Zendesk's format) or Unix seconds. None if invalid."""
    value = value.strip()
    if not value:
        return None
    try:
        if value.isdigit():
            return datetime.fromtimestamp(int(value), tz=UTC)
        parsed = datetime.fromisoformat(value)
    except (ValueError, OverflowError, OSError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def verify_signature(
    *,
    secret: str,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    now: datetime | None = None,
) -> bool:
    """True only for a correctly signed, fresh request."""
    if not timestamp or not signature:
        return False
    sent_at = parse_timestamp(timestamp)
    if sent_at is None:
        return False
    current = now or datetime.now(UTC)
    if abs(current - sent_at) > MAX_TIMESTAMP_SKEW:
        return False
    expected = compute_signature(secret, timestamp, body)
    return hmac.compare_digest(expected.encode(), signature.strip().encode())


def _optional_str(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise PayloadError(f"{key} must be a string")
    return value.strip() or None


def parse_payload(body: bytes) -> WebhookPayload:
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise PayloadError("body is not valid JSON") from exc
    if not isinstance(data, dict):
        raise PayloadError("body must be a JSON object")

    raw_ticket_id = data.get("ticket_id")
    # bool is an int subclass; a ticket id is never true/false.
    if isinstance(raw_ticket_id, bool) or not isinstance(raw_ticket_id, str | int):
        raise PayloadError("ticket_id must be a string or an integer")
    ticket_id = str(raw_ticket_id).strip()
    if not ticket_id:
        raise PayloadError("ticket_id must not be empty")
    if len(ticket_id) > MAX_TICKET_ID_LENGTH:
        raise PayloadError("ticket_id is too long")

    event_id = _optional_str(data, "event_id")
    if event_id is not None and len(event_id) > MAX_EVENT_ID_LENGTH:
        raise PayloadError("event_id is too long")

    return WebhookPayload(
        ticket_id=ticket_id,
        event_id=event_id,
        updater_email=_optional_str(data, "updater_email"),
    )


def resolve_event_id(payload_event_id: str | None, invocation_id: str | None, body: bytes) -> str:
    """Body event_id, else the Zendesk invocation id, else a hash of the body."""
    if payload_event_id:
        return payload_event_id
    if invocation_id and invocation_id.strip():
        invocation_id = invocation_id.strip()
        if len(invocation_id) <= MAX_EVENT_ID_LENGTH:
            return invocation_id
    return hashlib.sha256(body).hexdigest()


def is_self_update(updater_email: str | None, own_email: str | None) -> bool:
    """True when the ticket was last updated by EffortLens's own Zendesk user."""
    if not updater_email or not own_email:
        return False
    return updater_email.strip().casefold() == own_email.strip().casefold()


async def _raw_body(request: Request) -> bytes:
    # The signature covers the exact bytes, so read them before any parsing.
    return await request.body()


@router.post("/webhooks/zendesk")
def zendesk_webhook(
    request: Request,
    body: Annotated[bytes, Depends(_raw_body)],
    secrets: Annotated[Secrets, Depends(get_secrets)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    secret = secrets.zendesk_webhook_secret
    if not secret:
        logger.error("zendesk webhook rejected", extra={"status": "not_configured"})
        raise HTTPException(
            status_code=503,
            detail="Zendesk webhook secret is not configured (ZENDESK_WEBHOOK_SECRET)",
        )

    if not verify_signature(
        secret=secret,
        timestamp=request.headers.get(TIMESTAMP_HEADER),
        signature=request.headers.get(SIGNATURE_HEADER),
        body=body,
    ):
        logger.warning("zendesk webhook rejected", extra={"status": "unauthorized"})
        raise HTTPException(status_code=401, detail="invalid or missing webhook signature")

    try:
        payload = parse_payload(body)
    except PayloadError as exc:
        logger.warning("zendesk webhook rejected", extra={"status": "invalid_payload"})
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    event_id = resolve_event_id(payload.event_id, request.headers.get(INVOCATION_ID_HEADER), body)

    if is_self_update(payload.updater_email, secrets.zendesk_email):
        status = "ignored"
    elif enqueue(session, payload.ticket_id, event_id):
        status = "queued"
    else:
        status = "duplicate"

    # Commit before answering: dependency teardown runs after the response is
    # sent, and a failed commit there would report "queued" for a lost job.
    session.commit()
    logger.info(
        "zendesk webhook",
        extra={"ticket_id": payload.ticket_id, "event_id": event_id, "status": status},
    )
    return {"status": status}
