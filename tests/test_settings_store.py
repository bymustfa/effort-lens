from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

from effortlens.config import AppConfig
from effortlens.core.models import Mode
from effortlens.db.models import AuditLog, Setting
from effortlens.settings_store import (
    SettingsCache,
    SettingsError,
    apply_overrides,
    effective_config,
    save_overrides,
)


def test_apply_overrides_merges_nested_values() -> None:
    base = AppConfig()
    cfg = apply_overrides(base, {"escalation": {"threshold": 6.5}, "mode": "shadow"})
    assert cfg.escalation.threshold == 6.5
    assert cfg.escalation.cooldown_hours == base.escalation.cooldown_hours
    assert cfg.mode == Mode.SHADOW


def test_apply_overrides_rejects_non_editable_keys() -> None:
    with pytest.raises(SettingsError, match="llm"):
        apply_overrides(AppConfig(), {"llm": {"model": "x"}})


def test_apply_overrides_rejects_invalid_values() -> None:
    with pytest.raises(SettingsError):
        apply_overrides(AppConfig(), {"escalation": {"threshold": "high"}})
    with pytest.raises(SettingsError):
        apply_overrides(AppConfig(), {"escalation": {"unknown": 1}})


@pytest.mark.db
def test_no_row_means_yaml_config(session: Any) -> None:
    base = AppConfig()
    assert effective_config(session, base) is base


@pytest.mark.db
def test_save_bumps_version_and_audits(session: Any) -> None:
    base = AppConfig()
    first = save_overrides(session, base, {"escalation": {"threshold": 6.0}}, actor="U1")
    assert first.version == 1
    second = save_overrides(
        session, base, {"mode": "shadow", "escalation": {"threshold": 6.0}}, actor="U2"
    )
    session.commit()
    assert second.id == first.id
    assert second.version == 2
    assert effective_config(session, base).mode == Mode.SHADOW

    audits = list(session.scalars(select(AuditLog).order_by(AuditLog.id)))
    assert [a.action for a in audits] == ["settings", "settings.mode"]
    assert audits[0].before is None
    assert audits[1].before == {"escalation": {"threshold": 6.0}}
    assert audits[1].actor == "U2"


@pytest.mark.db
def test_save_rejects_invalid_without_writing(session: Any) -> None:
    with pytest.raises(SettingsError):
        save_overrides(session, AppConfig(), {"source": {"type": "file"}}, actor="U1")
    assert session.scalar(select(Setting)) is None
    assert session.scalar(select(AuditLog)) is None


@pytest.mark.db
def test_cache_reuses_within_ttl_and_rereads_on_version_change(session_factory: Any) -> None:
    base = AppConfig()
    now = [0.0]
    cache = SettingsCache(base, ttl=10.0, clock=lambda: now[0])

    with session_factory() as s:
        assert cache.get(s).escalation.threshold == 5.0
        save_overrides(s, base, {"escalation": {"threshold": 6.0}}, actor="U1")
        s.commit()

    now[0] = 5.0
    with session_factory() as s:
        assert cache.get(s).escalation.threshold == 5.0  # still cached

    now[0] = 11.0
    with session_factory() as s:
        assert cache.get(s).escalation.threshold == 6.0

    with session_factory() as s:
        save_overrides(s, base, {"escalation": {"threshold": 7.0}}, actor="U1")
        s.commit()
    cache.invalidate()
    with session_factory() as s:
        assert cache.get(s).escalation.threshold == 7.0
