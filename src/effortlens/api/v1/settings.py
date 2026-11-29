"""Runtime settings (mode, weights, escalation), history and simulation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_config, get_session
from effortlens.api.v1.pagination import DEFAULT_LIMIT, MAX_LIMIT, page_of, paginate
from effortlens.api.v1.schemas import Page
from effortlens.config import (
    AppConfig,
    Escalation,
    LLMConfig,
    NotifierConfig,
    SourceConfig,
    UIConfig,
    Weights,
)
from effortlens.core.models import Mode
from effortlens.core.simulate import (
    Change,
    Outcome,
    StoredDecision,
    alerts_by_channel,
    compare,
    replay,
)
from effortlens.db.models import AuditLog, Decision, Role, Setting, User
from effortlens.settings_store import (
    EDITABLE_KEYS,
    SettingsError,
    apply_overrides,
    effective_config,
    load_row,
)

router = APIRouter(prefix="/settings", tags=["settings"])

ACTION_UPDATE = "settings.update"
ACTION_MODE = "settings.mode"
ACTION_UNDO = "settings.undo"
# "settings" is what settings_store.save_overrides writes.
HISTORY_ACTIONS = (ACTION_UPDATE, ACTION_MODE, ACTION_UNDO, "settings")
LIVE_WORD = "live"

DEFAULT_SIM_DAYS = 30
MAX_SIM_DAYS = 90
# Upper bound on decisions replayed in one request.
MAX_SIM_DECISIONS = 20_000
# Upper bound on changed rows returned; the summary counts cover all of them.
MAX_SIM_CHANGES = 500
LIVE_PREVIEW_DAYS = 7

Viewer = Annotated[User, Depends(require_role(Role.VIEWER))]
Lead = Annotated[User, Depends(require_role(Role.LEAD))]
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]
Db = Annotated[Session, Depends(get_session)]
Base = Annotated[AppConfig, Depends(get_config)]


# ---------------------------------------------------------------- schemas


class EditableSettings(BaseModel):
    mode: Mode
    weights: Weights
    escalation: Escalation


class ReadOnlySettings(BaseModel):
    mask_pii: bool
    llm: LLMConfig
    source: SourceConfig
    notifier: NotifierConfig
    ui: UIConfig


class SettingsOut(BaseModel):
    version: int
    updated_by: str | None
    updated_at: datetime | None
    editable_keys: list[str]
    effective: EditableSettings
    # The same fields as config.yaml gives them.
    base: EditableSettings
    # What the database overrides (empty when nothing was saved).
    override: dict[str, Any]
    readonly: ReadOnlySettings


class SettingsUpdate(BaseModel):
    # The version the client last saw; a different stored version means 409.
    version: int = Field(ge=0)
    weights: Weights | None = None
    escalation: Escalation | None = None


class ModeUpdate(BaseModel):
    version: int = Field(ge=0)
    mode: Mode
    # Must be "live" when switching to live mode.
    confirm: str | None = None


class UndoRequest(BaseModel):
    version: int = Field(ge=0)
    # Must be "live" when the undo would switch to live mode.
    confirm: str | None = None


class HistoryEntry(BaseModel):
    id: int
    actor: str
    action: str
    created_at: datetime
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    # Top-level keys (mode, weights, escalation) that differ.
    changed: list[str]


class SimulateRequest(BaseModel):
    weights: Weights | None = None
    escalation: Escalation | None = None
    days: int = Field(default=DEFAULT_SIM_DAYS, ge=1, le=MAX_SIM_DAYS)


class SimOutcome(BaseModel):
    ces: float
    notify: bool
    channels: list[str]
    reason: str


class SimChange(BaseModel):
    decision_id: int
    ticket_id: str
    created_at: datetime
    before: SimOutcome
    after: SimOutcome


class SimSummary(BaseModel):
    evaluated: int
    tickets_changed: int
    score_changed: int
    newly_alerting: int
    no_longer_alerting: int
    channels_changed: int
    alerts_before: int
    alerts_after: int


class SimulationOut(BaseModel):
    days: int
    since: datetime
    summary: SimSummary
    skipped_unscored: int
    skipped_no_result: int
    # True when more decisions matched than MAX_SIM_DECISIONS; the oldest were left out.
    truncated: bool
    changes_total: int
    changes: list[SimChange]


class LivePreview(BaseModel):
    days: int
    since: datetime
    shadow_decisions: int
    would_alert: int
    by_channel: dict[str, int]
    skipped: int


# ---------------------------------------------------------------- helpers


def _editable(config: AppConfig) -> EditableSettings:
    return EditableSettings(mode=config.mode, weights=config.weights, escalation=config.escalation)


def _readonly(config: AppConfig) -> ReadOnlySettings:
    return ReadOnlySettings(
        mask_pii=config.mask_pii,
        llm=config.llm,
        source=config.source,
        notifier=config.notifier,
        ui=config.ui,
    )


def _validated(base: AppConfig, data: dict[str, Any]) -> AppConfig:
    try:
        return apply_overrides(base, data)
    except SettingsError as exc:
        raise HTTPException(422, str(exc)) from exc


def _candidate(
    current: dict[str, Any], weights: Weights | None, escalation: Escalation | None
) -> dict[str, Any]:
    data = dict(current)
    if weights is not None:
        data["weights"] = weights.model_dump(mode="json")
    if escalation is not None:
        data["escalation"] = escalation.model_dump(mode="json")
    return data


# Serialises every settings write, including the first one, when there is no
# row yet for FOR UPDATE to lock. Held until the transaction ends.
_SETTINGS_LOCK_KEY = 0x45464653  # "EFFS"


def _lock_row(session: Session) -> Setting | None:
    session.execute(select(func.pg_advisory_xact_lock(_SETTINGS_LOCK_KEY)))
    return session.scalars(select(Setting).order_by(Setting.id).limit(1).with_for_update()).first()


def _require_live_confirm(mode: Mode, current: Mode, confirm: str | None) -> None:
    if mode is Mode.LIVE and current is not Mode.LIVE and confirm != LIVE_WORD:
        raise HTTPException(422, f'Switching to live mode needs confirm: "{LIVE_WORD}"')


def _write(
    session: Session,
    base: AppConfig,
    user: User,
    *,
    version: int,
    data: dict[str, Any],
    action: str,
) -> Setting:
    """Store `data` as the whole override set if `version` is current; audit it."""
    row = _lock_row(session)
    stored = 0 if row is None else row.version
    if version != stored:
        raise HTTPException(409, "Settings changed since you loaded them. Reload and try again.")
    _validated(base, data)
    before = None if row is None else dict(row.data)
    actor = user.slack_user_id[:128]
    if row is None:
        row = Setting(data=data, version=1, updated_by=actor)
        session.add(row)
    else:
        row.data = data
        row.version += 1
        row.updated_by = actor
    session.add(AuditLog(actor=actor, action=action, target="settings", before=before, after=data))
    session.flush()
    session.refresh(row)
    return row


def _settings_out(session: Session, base: AppConfig) -> SettingsOut:
    row = load_row(session)
    effective = effective_config(session, base)
    return SettingsOut(
        version=0 if row is None else row.version,
        updated_by=None if row is None else row.updated_by,
        updated_at=None if row is None else row.updated_at,
        editable_keys=sorted(EDITABLE_KEYS),
        effective=_editable(effective),
        base=_editable(base),
        override={} if row is None else row.data,
        readonly=_readonly(effective),
    )


def _history_entry(entry: AuditLog) -> HistoryEntry:
    before = entry.before or {}
    after = entry.after or {}
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    return HistoryEntry(
        id=entry.id,
        actor=entry.actor,
        action=entry.action,
        created_at=entry.created_at,
        before=entry.before,
        after=entry.after,
        changed=changed,
    )


def _load_decisions(
    session: Session, since: datetime, *, mode: str | None = None
) -> tuple[list[StoredDecision], bool]:
    stmt = select(
        Decision.id, Decision.ticket_id, Decision.status, Decision.created_at, Decision.result
    ).where(Decision.created_at >= since)
    if mode is not None:
        stmt = stmt.where(Decision.mode == mode)
    # Newest first so a cap drops the oldest, then flip back for the replay.
    rows = session.execute(
        stmt.order_by(Decision.created_at.desc(), Decision.id.desc()).limit(MAX_SIM_DECISIONS + 1)
    ).all()
    truncated = len(rows) > MAX_SIM_DECISIONS
    decisions = [
        StoredDecision(
            id=r.id,
            ticket_id=r.ticket_id,
            status=r.status,
            created_at=r.created_at,
            result=r.result,
        )
        for r in rows[:MAX_SIM_DECISIONS]
    ]
    decisions.reverse()
    return decisions, truncated


def _sim_outcome(outcome: Outcome) -> SimOutcome:
    return SimOutcome(
        ces=outcome.ces,
        notify=outcome.notify,
        channels=list(outcome.channels),
        reason=outcome.reason,
    )


def _sim_change(change: Change) -> SimChange:
    return SimChange(
        decision_id=change.after.decision_id,
        ticket_id=change.after.ticket_id,
        created_at=change.after.created_at,
        before=_sim_outcome(change.before),
        after=_sim_outcome(change.after),
    )


# ---------------------------------------------------------------- routes


@router.get("")
def get_settings(_: Viewer, session: Db, base: Base) -> SettingsOut:
    return _settings_out(session, base)


@router.put("")
def update_settings(body: SettingsUpdate, user: Admin, session: Db, base: Base) -> SettingsOut:
    """Save new weights and/or escalation rules. The mode has its own endpoint."""
    if body.weights is None and body.escalation is None:
        raise HTTPException(422, "Send weights, escalation, or both")
    row = _lock_row(session)
    data = _candidate({} if row is None else row.data, body.weights, body.escalation)
    _write(session, base, user, version=body.version, data=data, action=ACTION_UPDATE)
    return _settings_out(session, base)


@router.put("/mode")
def update_mode(body: ModeUpdate, user: Admin, session: Db, base: Base) -> SettingsOut:
    """Switch the mode. Going live needs `confirm: "live"`."""
    _lock_row(session)  # read the current mode under the write lock
    current = effective_config(session, base).mode
    if body.mode is current:
        raise HTTPException(400, f"Mode is already {current.value}")
    _require_live_confirm(body.mode, current, body.confirm)
    row = load_row(session)
    data = dict(row.data) if row is not None else {}
    data["mode"] = body.mode.value
    _write(session, base, user, version=body.version, data=data, action=ACTION_MODE)
    return _settings_out(session, base)


@router.get("/history")
def history(
    _: Admin,
    session: Db,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> Page[HistoryEntry]:
    stmt = select(AuditLog).where(
        AuditLog.target == "settings", AuditLog.action.in_(HISTORY_ACTIONS)
    )
    rows = list(
        session.scalars(paginate(stmt, AuditLog.created_at, AuditLog.id, cursor, limit)).all()
    )
    rows, next_cursor = page_of(rows, limit, lambda r: (r.created_at, r.id))
    return Page(items=[_history_entry(r) for r in rows], next_cursor=next_cursor)


@router.post("/history/{entry_id}/undo")
def undo(entry_id: int, body: UndoRequest, user: Admin, session: Db, base: Base) -> SettingsOut:
    """Restore the settings as they were before one history entry, as a new version."""
    entry = session.get(AuditLog, entry_id)
    if entry is None or entry.target != "settings" or entry.action not in HISTORY_ACTIONS:
        raise HTTPException(404, "History entry not found")
    restored = dict(entry.before or {})
    target = _validated(base, restored)
    _lock_row(session)  # read the current mode under the write lock
    _require_live_confirm(target.mode, effective_config(session, base).mode, body.confirm)
    _write(session, base, user, version=body.version, data=restored, action=ACTION_UNDO)
    return _settings_out(session, base)


@router.post("/simulate")
def simulate(body: SimulateRequest, _: Lead, session: Db, base: Base) -> SimulationOut:
    """Replay recent decisions under candidate rules and show what would change.

    Both sides are recomputed from the stored signals and labels: the current
    settings against the candidate. Nothing is written.
    """
    row = load_row(session)
    current = {} if row is None else row.data
    before_config = effective_config(session, base)
    after_config = _validated(base, _candidate(current, body.weights, body.escalation))

    since = datetime.now(UTC) - timedelta(days=body.days)
    decisions, truncated = _load_decisions(session, since)
    before = replay(decisions, before_config)
    after = replay(decisions, after_config)
    diff = compare(before, after)
    return SimulationOut(
        days=body.days,
        since=since,
        summary=SimSummary(
            evaluated=diff.evaluated,
            tickets_changed=diff.tickets_changed,
            score_changed=diff.score_changed,
            newly_alerting=diff.newly_alerting,
            no_longer_alerting=diff.no_longer_alerting,
            channels_changed=diff.channels_changed,
            alerts_before=diff.alerts_before,
            alerts_after=diff.alerts_after,
        ),
        skipped_unscored=before.skipped_unscored,
        skipped_no_result=before.skipped_no_result,
        truncated=truncated,
        changes_total=len(diff.changes),
        changes=[_sim_change(c) for c in diff.changes[:MAX_SIM_CHANGES]],
    )


@router.get("/live-preview")
def live_preview(_: Admin, session: Db, base: Base) -> LivePreview:
    """What switching to live would have sent: last 7 days of shadow decisions, per channel."""
    config = effective_config(session, base)
    since = datetime.now(UTC) - timedelta(days=LIVE_PREVIEW_DAYS)
    decisions, _truncated = _load_decisions(session, since, mode=Mode.SHADOW.value)
    replayed = replay(decisions, config)
    by_channel = alerts_by_channel(replayed)
    return LivePreview(
        days=LIVE_PREVIEW_DAYS,
        since=since,
        shadow_decisions=len(replayed.outcomes),
        would_alert=sum(o.notify for o in replayed.outcomes.values()),
        by_channel=by_channel,
        skipped=replayed.skipped_unscored + replayed.skipped_no_result,
    )
