"""Web UI: users, settings, audit log, gold labels, eval runs; job kinds.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29

"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _created_at() -> sa.Column[datetime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    # Existing jobs are all score jobs; the server default fills them in.
    op.add_column("jobs", sa.Column("kind", sa.String(16), server_default="score", nullable=False))
    op.add_column("jobs", sa.Column("payload", postgresql.JSONB(), nullable=True))
    op.alter_column("jobs", "ticket_id", existing_type=sa.String(64), nullable=True)
    op.add_column("corrections", sa.Column("note", sa.Text(), nullable=True))

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slack_user_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("locale", sa.String(8), nullable=False),
        _created_at(),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("slack_user_id", name="uq_users_slack_user_id"),
    )

    op.create_table(
        "settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )

    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target", sa.String(128), nullable=True),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=True),
        _created_at(),
    )
    op.create_index("ix_audit_log_action_created", "audit_log", ["action", "created_at"])

    op.create_table(
        "gold_labels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ticket_id", sa.String(64), nullable=False),
        sa.Column("labeler", sa.String(128), nullable=False),
        sa.Column("effort", sa.String(8), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("category", sa.String(32), nullable=True),
        sa.Column("business_impact", sa.String(16), nullable=True),
        sa.Column("decision_id", sa.Integer(), sa.ForeignKey("decisions.id"), nullable=True),
        _created_at(),
        sa.UniqueConstraint("ticket_id", "labeler", name="uq_gold_labels_ticket_labeler"),
    )
    op.create_index("ix_gold_labels_ticket_id", "gold_labels", ["ticket_id"])

    op.create_table(
        "eval_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("dataset", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("prompt_version", sa.String(32), nullable=True),
        sa.Column("runs", sa.Integer(), nullable=False),
        sa.Column("tickets", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("report", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_by", sa.String(128), nullable=True),
        _created_at(),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("eval_runs")
    op.drop_index("ix_gold_labels_ticket_id", table_name="gold_labels")
    op.drop_table("gold_labels")
    op.drop_index("ix_audit_log_action_created", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_table("settings")
    op.drop_table("users")
    op.drop_column("corrections", "note")
    # Jobs without a ticket cannot survive the old schema.
    op.execute("DELETE FROM jobs WHERE ticket_id IS NULL")
    op.alter_column("jobs", "ticket_id", existing_type=sa.String(64), nullable=False)
    op.drop_column("jobs", "payload")
    op.drop_column("jobs", "kind")
