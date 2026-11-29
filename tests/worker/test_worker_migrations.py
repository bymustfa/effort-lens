from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from effortlens.db.migrations import upgrade_to_head
from effortlens.db.models import Base

pytestmark = pytest.mark.db

ADMIN_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://effortlens:effortlens@localhost:54329/effortlens_test",
)


@pytest.fixture
def empty_database_url() -> Iterator[str]:
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    name = f"effortlens_migr_{uuid.uuid4().hex[:10]}"
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    except OperationalError:
        admin.dispose()
        pytest.skip("Postgres is not reachable; run `docker compose up -d`")
    try:
        yield make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def test_upgrade_head_matches_models(empty_database_url: str) -> None:
    upgrade_to_head(empty_database_url)

    engine = create_engine(empty_database_url)
    try:
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            assert tables == {
                "jobs",
                "decisions",
                "corrections",
                "notifications",
                "users",
                "settings",
                "audit_log",
                "gold_labels",
                "eval_runs",
                "alembic_version",
            }
            ctx = MigrationContext.configure(
                conn, opts={"compare_type": True, "compare_server_default": True}
            )
            assert compare_metadata(ctx, Base.metadata) == []
    finally:
        engine.dispose()

    # Running it again is a no-op.
    upgrade_to_head(empty_database_url)
