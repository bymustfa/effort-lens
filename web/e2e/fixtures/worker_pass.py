"""Drain the job queue once and exit: a deterministic stand-in for a long-lived worker.

Mirrors `effortlens worker` (runtime settings from the database included) but
stops when no job is due. Usage: worker_pass.py <config.yaml>
"""

import sys
from pathlib import Path

from effortlens.config import Secrets, load_config
from effortlens.db.session import make_engine, make_session_factory
from effortlens.settings_store import SettingsCache
from effortlens.wiring import build_deps
from effortlens.worker.runner import run_once

cfg = load_config(Path(sys.argv[1]))
secrets = Secrets()
sessions = make_session_factory(make_engine(secrets.database_url))
deps = build_deps(cfg, secrets)
settings = SettingsCache(cfg)
done = 0
while run_once(sessions, deps, settings=settings):
    done += 1
print(f"processed {done} job(s)")
