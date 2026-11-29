"""Score a pasted conversation without saving anything.

Runs the same steps as the worker (mask, signals, model labels, score,
escalation) and returns the outcome. Nothing is stored, nothing is written
to the ticket source, nothing is sent. Every call is one model call, so it
is rate limited per user.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_config, get_secrets, get_session, get_source
from effortlens.config import AppConfig, Secrets
from effortlens.core.errors import (
    LLMInvalidOutput,
    LLMUnavailable,
    SourceUnavailable,
    TicketNotFound,
)
from effortlens.core.models import LabelResult, LLMLabels, Signals, TicketHistory
from effortlens.core.pii import mask_history
from effortlens.core.ports import TicketSource
from effortlens.core.rules import decide_escalation
from effortlens.core.scoring import compute_score
from effortlens.core.signals import extract_signals
from effortlens.db.models import Role, User
from effortlens.settings_store import effective_config
from effortlens.wiring import ConfigError, build_llm

router = APIRouter(prefix="/playground", tags=["playground"])

RATE_LIMIT = 5
RATE_WINDOW_SECONDS = 60.0
# A pasted ticket goes to the model whole: cap it so one call stays cheap.
MAX_COMMENTS = 500
MAX_TEXT_CHARS = 200_000
# Added to the configured model timeout: the adapter's own timeout should fire first.
TIMEOUT_GRACE_SECONDS = 2.0

# Per process: with several API processes each one allows RATE_LIMIT.
_hits: dict[int, deque[float]] = {}
_hits_lock = threading.Lock()


class PlaygroundRequest(BaseModel):
    """Either a ticket id to fetch from the source, or a pasted ticket."""

    ticket_id: str | None = Field(default=None, min_length=1, max_length=64)
    ticket: TicketHistory | None = None

    @model_validator(mode="after")
    def exactly_one(self) -> Self:
        if (self.ticket_id is None) == (self.ticket is None):
            raise ValueError("Give either ticket_id or ticket, not both and not neither")
        if self.ticket is not None:
            if len(self.ticket.comments) > MAX_COMMENTS:
                raise ValueError(f"A pasted ticket may have at most {MAX_COMMENTS} comments")
            chars = len(self.ticket.subject) + sum(len(c.body) for c in self.ticket.comments)
            if chars > MAX_TEXT_CHARS:
                raise ValueError(f"A pasted ticket may have at most {MAX_TEXT_CHARS} characters")
        return self


class PlaygroundResult(BaseModel):
    """The outcome. Carries no ticket text."""

    ticket_id: str
    score: float
    uncertain: bool
    threshold: float
    breakdown: dict[str, float]
    signals: Signals
    labels: LLMLabels
    would_escalate: bool
    channel: str | None
    channels: list[str]
    escalation_reason: str
    model: str
    prompt_version: str
    cost_usd: float | None
    input_tokens: int | None
    output_tokens: int | None
    # Model latency as the adapter measured it, and the whole request's.
    latency_ms: int
    total_ms: int
    pii_masked: bool


def _check_rate(user_id: int) -> None:
    now = time.monotonic()
    with _hits_lock:
        hits = _hits.setdefault(user_id, deque())
        while hits and now - hits[0] >= RATE_WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= RATE_LIMIT:
            wait = max(1, int(RATE_WINDOW_SECONDS - (now - hits[0])) + 1)
            raise HTTPException(
                429,
                f"At most {RATE_LIMIT} playground runs per minute. Try again in {wait} seconds.",
                headers={"Retry-After": str(wait)},
            )
        hits.append(now)


def _label(
    llm_label: Callable[[TicketHistory], LabelResult], history: TicketHistory, timeout: float
) -> LabelResult:
    """Run the model call in a worker thread and stop waiting after `timeout`."""
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="playground")
    try:
        future = pool.submit(llm_label, history)
        try:
            result: LabelResult = future.result(timeout=timeout)
        except FutureTimeout as exc:
            raise HTTPException(504, "The model took too long to answer") from exc
        return result
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


@router.post("/score")
def score(
    body: PlaygroundRequest,
    user: Annotated[User, Depends(require_role(Role.LEAD))],
    session: Annotated[Session, Depends(get_session)],
    base: Annotated[AppConfig, Depends(get_config)],
    secrets: Annotated[Secrets, Depends(get_secrets)],
    source: Annotated[TicketSource | None, Depends(get_source)],
) -> PlaygroundResult:
    _check_rate(user.id)
    started = time.monotonic()
    config = effective_config(session, base)
    # Nothing is written here: give the connection back before the slow model call.
    session.rollback()

    if body.ticket is not None:
        history = body.ticket
    else:
        if source is None:
            raise HTTPException(503, "No ticket source is configured")
        assert body.ticket_id is not None
        try:
            history = source.fetch_history(body.ticket_id)
        except TicketNotFound as exc:
            raise HTTPException(404, "Ticket not found") from exc
        except SourceUnavailable as exc:
            raise HTTPException(502, "The ticket source is unavailable") from exc

    now = datetime.now(UTC)
    masked = mask_history(history) if config.mask_pii else history
    signals = extract_signals(masked, now)

    try:
        llm = build_llm(config, secrets)
    except ConfigError as exc:
        raise HTTPException(503, str(exc)) from exc
    try:
        label = _label(llm.label, masked, config.llm.timeout_seconds + TIMEOUT_GRACE_SECONDS)
    except LLMUnavailable as exc:
        raise HTTPException(502, "The model provider is unavailable") from exc
    except LLMInvalidOutput as exc:
        raise HTTPException(502, "The model did not return valid labels") from exc

    result = compute_score(history.ticket_id, signals, label, config)
    # No earlier alert: the playground never reads or writes notifications.
    escalation = decide_escalation(result, config.escalation, None, now)
    return PlaygroundResult(
        ticket_id=history.ticket_id,
        score=result.ces,
        uncertain=result.uncertain,
        threshold=config.escalation.threshold,
        breakdown=result.breakdown,
        signals=result.signals,
        labels=result.labels,
        would_escalate=escalation.notify,
        channel=escalation.channels[0] if escalation.channels else None,
        channels=escalation.channels,
        escalation_reason=escalation.reason,
        model=label.model,
        prompt_version=label.prompt_version,
        cost_usd=label.cost_usd,
        input_tokens=label.input_tokens,
        output_tokens=label.output_tokens,
        latency_ms=label.latency_ms,
        total_ms=int((time.monotonic() - started) * 1000),
        pii_masked=config.mask_pii,
    )
