"""Health of the source, notifier and model."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_config, get_secrets, get_session, get_source
from effortlens.config import AppConfig, Secrets
from effortlens.core.ports import TicketSource
from effortlens.db.models import Decision, DecisionStatus, Job, JobKind, JobStatus, Role, User
from effortlens.settings_store import effective_config

router = APIRouter(prefix="/integrations", tags=["integrations"])

# How far back the model's error rate and latency look.
LLM_WINDOW = timedelta(hours=24)

# Secrets whose presence the page shows. Booleans only, never the values.
SECRET_NAMES = (
    "anthropic_api_key",
    "openai_api_key",
    "zendesk_subdomain",
    "zendesk_email",
    "zendesk_api_token",
    "zendesk_webhook_secret",
    "slack_bot_token",
    "slack_signing_secret",
    "slack_app_token",
    "slack_client_id",
    "slack_client_secret",
    "session_secret",
)


class ZendeskStatus(BaseModel):
    configured: bool
    source_type: str
    # created_at of the newest score job, i.e. the last webhook that was accepted.
    last_webhook_at: datetime | None


class SlackStatus(BaseModel):
    configured: bool
    notifier_type: str
    channels: list[str]


class ModelStats(BaseModel):
    model: str
    calls: int
    errors: int
    error_rate: float
    avg_latency_ms: float | None
    avg_cost_usd: float | None
    last_success_at: datetime | None


class LlmStatus(BaseModel):
    provider: str
    model: str
    window_hours: int
    last_success_at: datetime | None
    calls: int
    errors: int
    error_rate: float | None
    avg_latency_ms: float | None
    avg_cost_usd: float | None
    models: list[ModelStats]


class WorkerStatus(BaseModel):
    last_processed_at: datetime | None
    pending: int
    oldest_pending_at: datetime | None


class IntegrationStatus(BaseModel):
    zendesk: ZendeskStatus
    slack: SlackStatus
    llm: LlmStatus
    worker: WorkerStatus
    # The queries above reached the database, so this is true whenever the page loads.
    database_ok: bool
    # Which secrets are set. Booleans only, never the values.
    secrets: dict[str, bool]


class IntegrationCheck(BaseModel):
    name: str
    configured: bool
    ok: bool
    error: str | None = None
    # Adapter-specific facts: the Zendesk user and fields, the Slack bot and channels.
    details: dict[str, Any] = {}


def _slack_notifier(secrets: Secrets) -> Any:
    from effortlens.adapters.notifiers.slack import SlackNotifier

    return SlackNotifier(secrets.slack_bot_token or "")


def _channels(config: AppConfig) -> list[str]:
    esc = config.escalation
    names = [esc.default_channel, *esc.routes.values(), *(r.channel for r in esc.always_notify)]
    return list(dict.fromkeys(names))


def _weighted(values: list[tuple[float | None, int]]) -> float | None:
    known = [(v, n) for v, n in values if v is not None]
    weight = sum(n for _, n in known)
    return sum(v * n for v, n in known) / weight if weight else None


def _llm_status(session: Session, config: AppConfig, now: datetime) -> LlmStatus:
    errored = Decision.status == DecisionStatus.UNSCORED
    model = func.coalesce(Decision.model, "unknown")
    rows = session.execute(
        select(
            model,
            func.count(),
            func.count(case((errored, 1))),
            func.avg(case((~errored, Decision.latency_ms))),
            func.avg(case((~errored, Decision.cost_usd))),
            func.max(case((~errored, Decision.created_at))),
        )
        .where(Decision.created_at >= now - LLM_WINDOW)
        .group_by(model)
        .order_by(model)
    ).all()
    models = [
        ModelStats(
            model=name,
            calls=calls,
            errors=errors,
            error_rate=errors / calls,
            avg_latency_ms=latency,
            avg_cost_usd=cost,
            last_success_at=last,
        )
        for name, calls, errors, latency, cost, last in rows
    ]
    calls = sum(m.calls for m in models)
    errors = sum(m.errors for m in models)
    last_success = session.scalar(
        select(func.max(Decision.created_at)).where(Decision.status == DecisionStatus.SCORED)
    )
    return LlmStatus(
        provider=config.llm.provider,
        model=config.llm.model,
        window_hours=int(LLM_WINDOW.total_seconds() // 3600),
        last_success_at=last_success,
        calls=calls,
        errors=errors,
        error_rate=errors / calls if calls else None,
        avg_latency_ms=_weighted([(m.avg_latency_ms, m.calls - m.errors) for m in models]),
        avg_cost_usd=_weighted([(m.avg_cost_usd, m.calls - m.errors) for m in models]),
        models=models,
    )


@router.get("/status")
def integration_status(
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
    session: Annotated[Session, Depends(get_session)],
    base: Annotated[AppConfig, Depends(get_config)],
    secrets: Annotated[Secrets, Depends(get_secrets)],
) -> IntegrationStatus:
    config = effective_config(session, base)
    now = datetime.now(UTC)
    last_webhook = session.scalar(select(func.max(Job.created_at)).where(Job.kind == JobKind.SCORE))
    last_processed = session.scalar(
        select(func.max(Job.updated_at)).where(Job.status == JobStatus.DONE)
    )
    pending, oldest_pending = session.execute(
        select(func.count(), func.min(Job.created_at)).where(Job.status == JobStatus.PENDING)
    ).one()
    zendesk_set = all(
        getattr(secrets, name)
        for name in ("zendesk_subdomain", "zendesk_email", "zendesk_api_token")
    )
    return IntegrationStatus(
        zendesk=ZendeskStatus(
            configured=config.source.type == "zendesk" and zendesk_set,
            source_type=config.source.type,
            last_webhook_at=last_webhook,
        ),
        slack=SlackStatus(
            configured=bool(secrets.slack_bot_token),
            notifier_type=config.notifier.type,
            channels=_channels(config),
        ),
        llm=_llm_status(session, config, now),
        worker=WorkerStatus(
            last_processed_at=last_processed, pending=pending, oldest_pending_at=oldest_pending
        ),
        database_ok=True,
        secrets={name: bool(getattr(secrets, name)) for name in SECRET_NAMES},
    )


@router.post("/{name}/test")
def test_integration(
    name: Literal["zendesk", "slack"],
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
    session: Annotated[Session, Depends(get_session)],
    base: Annotated[AppConfig, Depends(get_config)],
    secrets: Annotated[Secrets, Depends(get_secrets)],
    source: Annotated[TicketSource | None, Depends(get_source)],
) -> IntegrationCheck:
    """Call the real service once and report. Writes nothing."""
    config = effective_config(session, base)
    if name == "zendesk":
        check = getattr(source, "check", None)
        if check is None:
            return IntegrationCheck(
                name=name,
                configured=False,
                ok=False,
                error=f"The ticket source is not Zendesk (source.type is {config.source.type})",
            )
        result: dict[str, Any] = check()
    else:
        if not secrets.slack_bot_token:
            return IntegrationCheck(
                name=name, configured=False, ok=False, error="SLACK_BOT_TOKEN is not set"
            )
        result = _slack_notifier(secrets).check(_channels(config))
    return IntegrationCheck(
        name=name,
        configured=True,
        ok=bool(result.get("ok")),
        error=result.get("error"),
        details={k: v for k, v in result.items() if k not in ("ok", "error")},
    )
