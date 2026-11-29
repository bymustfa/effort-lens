"""CLI commands for the web UI: openapi, users grant, eval import."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from effortlens.cli import app
from effortlens.db.models import AuditLog, EvalRun, EvalRunStatus, User
from effortlens.db.session import SessionFactory, session_scope

REPO = Path(__file__).resolve().parents[1]
DEMO_TICKETS = REPO / "data" / "demo" / "tickets.jsonl"
DEMO_LABELS = REPO / "data" / "demo" / "labels.jsonl"


@pytest.fixture
def db_env(
    session_factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SessionFactory:
    # Away from the repo, so the CLI finds no local .env or config.yaml.
    monkeypatch.chdir(tmp_path)
    engine = session_factory.kw["bind"]
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    return session_factory


def test_openapi_needs_no_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://nobody@127.0.0.1:1/none")
    result = CliRunner().invoke(app, ["openapi"])
    assert result.exit_code == 0, result.output
    paths = json.loads(result.output)["paths"]
    assert "/api/v1/auth/me" in paths


def test_users_grant_creates_then_updates(db_env: SessionFactory) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["users", "grant", "U9", "admin"]).exit_code == 0
    assert runner.invoke(app, ["users", "grant", "U9", "developer"]).exit_code == 0
    with session_scope(db_env) as session:
        user = session.scalars(select(User)).one()
        assert (user.slack_user_id, user.role) == ("U9", "developer")
        logs = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
        assert [(log.before, log.after) for log in logs] == [
            (None, {"role": "admin"}),
            ({"role": "admin"}, {"role": "developer"}),
        ]


def test_users_grant_rejects_unknown_roles(db_env: SessionFactory) -> None:
    result = CliRunner().invoke(app, ["users", "grant", "U9", "owner"])
    assert result.exit_code == 2
    with session_scope(db_env) as session:
        assert session.scalars(select(User)).first() is None


def test_eval_import_stores_a_finished_run(db_env: SessionFactory, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("mode: dry-run\n", encoding="utf-8")
    report = tmp_path / "fake.json"
    runner = CliRunner()
    made = runner.invoke(
        app,
        [
            "backtest",
            "--config",
            str(config),
            "--llm",
            "fake",
            "--limit",
            "20",
            "--tickets",
            str(DEMO_TICKETS),
            "--labels",
            str(DEMO_LABELS),
            "--out",
            str(tmp_path / "fake.md"),
            "--json",
            str(report),
        ],
    )
    assert made.exit_code == 0, made.output

    result = runner.invoke(app, ["eval", "import", str(report)])
    assert result.exit_code == 0, result.output
    with session_scope(db_env) as session:
        run = session.scalars(select(EvalRun)).one()
        assert run.status == EvalRunStatus.DONE
        assert run.dataset == "import:fake.json"
        assert run.tickets == 20
        assert run.report is not None and run.report["tickets"] == 20
        assert run.finished_at is not None
