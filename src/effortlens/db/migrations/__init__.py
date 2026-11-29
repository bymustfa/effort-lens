"""Schema migrations (Alembic).

`alembic upgrade head` from the repository root uses alembic.ini;
`upgrade_to_head` does the same from code, from any working directory.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).resolve().parent


def upgrade_to_head(database_url: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Passed as an attribute, not an ini option: ini values treat "%" as
    # interpolation, and URL-encoded passwords contain it.
    config.attributes["database_url"] = database_url
    command.upgrade(config, "head")
