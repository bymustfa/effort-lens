"""Runtime settings: the database row that overrides config.yaml.

config.yaml gives the starting values. The web UI may change `mode`,
`weights` and `escalation`; those land in the single `settings` row and
win over the YAML. Everything else (llm, source, notifier, mask_pii, ui)
needs adapters rebuilt, so it stays YAML-only.

With no row, the effective config is exactly the YAML config.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.config import AppConfig
from effortlens.core.errors import ConfigurationError
from effortlens.db.models import AuditLog, Setting

EDITABLE_KEYS: frozenset[str] = frozenset({"mode", "weights", "escalation"})
CACHE_SECONDS = 10.0


class SettingsError(ConfigurationError):
    """The overrides are not valid settings. The message names settings only."""


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        current = out.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            out[key] = _merge(current, value)
        else:
            out[key] = value
    return out


def apply_overrides(base: AppConfig, data: dict[str, Any]) -> AppConfig:
    """Return `base` with the editable parts replaced by `data`.

    Raises SettingsError for keys that are not editable or values that do
    not validate.
    """
    extra = set(data) - EDITABLE_KEYS
    if extra:
        raise SettingsError(f"Not editable at runtime: {', '.join(sorted(extra))}")
    merged = _merge(base.model_dump(mode="json"), data)
    try:
        return AppConfig.model_validate(merged)
    except ValueError as exc:
        raise SettingsError(str(exc)) from exc


def load_row(session: Session) -> Setting | None:
    return session.scalars(select(Setting).order_by(Setting.id).limit(1)).first()


def effective_config(session: Session, base: AppConfig) -> AppConfig:
    """The config in force right now, read fresh from the database."""
    row = load_row(session)
    return base if row is None else apply_overrides(base, row.data)


def save_overrides(
    session: Session, base: AppConfig, data: dict[str, Any], *, actor: str
) -> Setting:
    """Validate and store new overrides, bump the version, write the audit log.

    `data` replaces the stored overrides as a whole. Does not commit.
    """
    apply_overrides(base, data)  # validate before touching anything
    row = load_row(session)
    before = None if row is None else dict(row.data)
    if row is None:
        row = Setting(data=data, version=1, updated_by=actor[:128])
        session.add(row)
    else:
        row.data = data
        row.version += 1
        row.updated_by = actor[:128]
    action = "settings.mode" if (before or {}).get("mode") != data.get("mode") else "settings"
    session.add(
        AuditLog(actor=actor[:128], action=action, target="settings", before=before, after=data)
    )
    session.flush()
    return row


class SettingsCache:
    """effective_config with a short per-process cache.

    The worker calls `get` once per job. Within CACHE_SECONDS it reuses the
    last answer; after that it reads only the version and reparses when it
    changed. A saved change therefore reaches the worker in at most
    CACHE_SECONDS, without a restart.
    """

    def __init__(
        self,
        base: AppConfig,
        *,
        ttl: float = CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base = base
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._checked_at: float | None = None
        self._version: int | None = None
        self._config = base

    def get(self, session: Session) -> AppConfig:
        with self._lock:
            now = self._clock()
            if self._checked_at is not None and now - self._checked_at < self._ttl:
                return self._config
            version = session.scalar(select(Setting.version).order_by(Setting.id).limit(1))
            if version != self._version or self._checked_at is None:
                self._config = effective_config(session, self.base)
                self._version = version
            self._checked_at = now
            return self._config

    def invalidate(self) -> None:
        with self._lock:
            self._checked_at = None
