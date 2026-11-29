"""Command line entry point: `effortlens <command>`."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import select

from effortlens.config import (
    AppConfig,
    LLMConfig,
    NotifierConfig,
    Secrets,
    SourceConfig,
    load_config,
)
from effortlens.core.models import Mode
from effortlens.db.models import Decision, Job
from effortlens.db.session import SessionFactory, make_engine, make_session_factory, session_scope
from effortlens.logging_setup import configure_logging

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Customer effort scoring.")

ConfigOption = Annotated[
    Path | None,
    typer.Option("--config", "-c", help="Path to config.yaml. Defaults are used if absent."),
]

DEMO_TICKETS = ["demo-first-contact", "demo-escalation"]


def _load(config_path: Path | None) -> tuple[AppConfig, Secrets]:
    if config_path is None and Path("config.yaml").exists():
        config_path = Path("config.yaml")
    return load_config(config_path), Secrets()


def _sessions(secrets: Secrets) -> SessionFactory:
    return make_session_factory(make_engine(secrets.database_url))


@app.command()
def migrate() -> None:
    """Create or upgrade the database tables."""
    from effortlens.db.migrations import upgrade_to_head

    upgrade_to_head(Secrets().database_url)
    typer.echo("Database is up to date.")


@app.command()
def serve(
    config: ConfigOption = None,
    host: str = "127.0.0.1",
    port: int = 8000,
) -> None:
    """Run the webhook API."""
    import uvicorn

    from effortlens.api.app import create_app
    from effortlens.wiring import build_source

    configure_logging()
    cfg, secrets = _load(config)
    sessions = _sessions(secrets)
    source = build_source(cfg, secrets)

    slack_handler = None
    if secrets.slack_bot_token and secrets.slack_signing_secret:
        from slack_bolt.adapter.fastapi import SlackRequestHandler

        from effortlens.adapters.notifiers.slack_app import build_bolt_app

        slack_handler = SlackRequestHandler(
            build_bolt_app(
                bot_token=secrets.slack_bot_token,
                signing_secret=secrets.slack_signing_secret,
                session_factory=sessions,
                source=source,
            )
        )

    api = create_app(
        config=cfg,
        secrets=secrets,
        session_factory=sessions,
        source=source,
        slack_handler=slack_handler,
    )
    uvicorn.run(api, host=host, port=port, log_config=None)


@app.command()
def worker(config: ConfigOption = None) -> None:
    """Process queued tickets until interrupted."""
    from effortlens.wiring import build_deps
    from effortlens.worker.runner import run_worker

    configure_logging()
    cfg, secrets = _load(config)
    try:
        run_worker(_sessions(secrets), build_deps(cfg, secrets))
    except KeyboardInterrupt:
        typer.echo("Worker stopped.")


@app.command()
def slack(config: ConfigOption = None) -> None:
    """Listen for Slack button clicks over Socket Mode (no public URL needed)."""
    from effortlens.adapters.notifiers.slack_app import build_bolt_app, run_socket_mode
    from effortlens.wiring import ConfigError, build_source

    configure_logging()
    cfg, secrets = _load(config)
    if not secrets.slack_bot_token or not secrets.slack_app_token:
        raise ConfigError("SLACK_BOT_TOKEN and SLACK_APP_TOKEN must be set for Socket Mode")
    bolt = build_bolt_app(
        bot_token=secrets.slack_bot_token,
        signing_secret=None,
        session_factory=_sessions(secrets),
        source=build_source(cfg, secrets),
    )
    run_socket_mode(bolt, secrets.slack_app_token)


@app.command()
def demo(
    config: ConfigOption = None,
    llm: Annotated[str, typer.Option(help="fake (offline) or any configured provider.")] = "fake",
    notifier: Annotated[str, typer.Option(help="console or slack.")] = "console",
    tickets: Annotated[
        list[str] | None, typer.Option("--ticket", help="Ticket ids from the demo file.")
    ] = None,
) -> None:
    """Score demo tickets end to end: queue, worker, score, alert.

    Needs only Postgres. With the defaults nothing leaves your machine.
    """
    from effortlens.db.migrations import upgrade_to_head
    from effortlens.wiring import build_deps
    from effortlens.worker.queue import enqueue
    from effortlens.worker.runner import run_once

    cfg, secrets = _load(config)
    cfg = cfg.model_copy(
        update={
            "mode": Mode.LIVE,
            "source": SourceConfig(type="file", path=cfg.source.path),
            "notifier": NotifierConfig.model_validate({"type": notifier}),
            "llm": cfg.llm
            if llm == cfg.llm.provider
            else LLMConfig.model_validate({"provider": llm}),
        }
    )
    upgrade_to_head(secrets.database_url)
    sessions = _sessions(secrets)
    deps = build_deps(cfg, secrets)

    ids = tickets or DEMO_TICKETS
    event_id = f"demo-{uuid.uuid4().hex[:8]}"
    with session_scope(sessions) as session:
        for ticket_id in ids:
            enqueue(session, ticket_id, event_id)
    while run_once(sessions, deps):
        pass

    with session_scope(sessions) as session:
        for ticket_id in ids:
            # Only this run's job and decision, never an earlier run's result.
            job = session.scalars(
                select(Job).where(Job.ticket_id == ticket_id, Job.event_id == event_id)
            ).one()
            decision = session.scalars(
                select(Decision).where(Decision.job_id == job.id).order_by(Decision.id.desc())
            ).first()
            if decision is None or decision.ces is None:
                why = job.last_error or (decision.error if decision else None) or job.status
                typer.echo(f"{ticket_id}: not scored ({why})")
                continue
            typer.echo(
                f"{ticket_id}: CES {decision.ces:.1f}  {decision.category}/"
                f"{decision.business_impact}  escalation={decision.escalation_reason}"
            )
            if decision.error:
                typer.echo(f"  {decision.error}")


@app.command()
def backtest(
    config: ConfigOption = None,
    llm: Annotated[
        str | None, typer.Option(help="Override llm.provider (e.g. fake, anthropic, laya).")
    ] = None,
    model: Annotated[str | None, typer.Option(help="Override llm.model.")] = None,
    runs: Annotated[int, typer.Option(help="Score each ticket this many times.")] = 1,
    workers: Annotated[int, typer.Option(help="Parallel LLM calls.")] = 4,
    limit: Annotated[int | None, typer.Option(help="Only the first N tickets.")] = None,
    tickets_path: Annotated[Path, typer.Option("--tickets")] = Path("data/demo/tickets.jsonl"),
    labels_path: Annotated[Path, typer.Option("--labels")] = Path("data/demo/labels.jsonl"),
    out: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
    json_out: Annotated[Path | None, typer.Option("--json", help="Write JSON here.")] = None,
) -> None:
    """Score the labelled dataset and print precision, recall and the rest."""
    from effortlens.eval.backtest import run_backtest
    from effortlens.eval.dataset import load_dataset
    from effortlens.eval.report import render_markdown, to_json
    from effortlens.wiring import build_llm

    cfg, secrets = _load(config)
    llm_cfg = cfg.llm
    if llm is not None and llm != llm_cfg.provider:
        llm_cfg = LLMConfig.model_validate({"provider": llm})
    if model is not None:
        llm_cfg = llm_cfg.model_copy(update={"model": model})
    cfg = cfg.model_copy(update={"llm": llm_cfg})

    tickets, labels = load_dataset(tickets_path, labels_path)
    report = run_backtest(
        tickets, labels, build_llm(cfg, secrets), cfg, runs=runs, workers=workers, limit=limit
    )
    markdown = render_markdown(report)
    if out is None:
        typer.echo(markdown)
    else:
        out.write_text(markdown, encoding="utf-8")
        typer.echo(f"Report written to {out}")
    if json_out is not None:
        json_out.write_text(to_json(report), encoding="utf-8")


if __name__ == "__main__":
    app()
