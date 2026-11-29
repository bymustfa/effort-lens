"""Drop and recreate the e2e database named in DATABASE_URL (run with the project's venv)."""

import os
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

url = make_url(os.environ["DATABASE_URL"])
name = url.database
if not name or "e2e" not in name:
    sys.exit(f"Refusing to drop {name!r}: the e2e database name must contain 'e2e'.")

engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
with engine.connect() as conn:
    conn.execute(
        text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n"),
        {"n": name},
    )
    conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
    conn.execute(text(f'CREATE DATABASE "{name}"'))
print(f"recreated {name}")
