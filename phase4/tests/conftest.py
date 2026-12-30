"""Shared test setup for Phase 4.

The tests never touch your real helixa.duckdb or your real returns folder:
they rebuild a fresh database in a temporary folder with the Phase 2 and
Phase 3 code, and write the 19 templates there too.
"""
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for phase in ("phase2", "phase3"):
    sys.path.insert(0, str(ROOT / phase))

from helixa_budget.driver_budget import build_driver_budget       # noqa: E402  (import after sys.path)
from helixa_budget.drivers import load_drivers                    # noqa: E402
from helixa_budget.excel_templates import build_templates         # noqa: E402
from helixa_budget.production_plan import build_production_plan   # noqa: E402
from helixa_ingest.build_cleaned import build_cleaned             # noqa: E402
from helixa_ingest.build_reporting import build_reporting         # noqa: E402
from helixa_ingest.load_raw import load_raw                       # noqa: E402


@pytest.fixture(scope="session")
def budget_db(tmp_path_factory):
    """A temporary database with Phase 2 + Phase 3 (driver budget), and the 19 templates. Built once."""
    base = tmp_path_factory.mktemp("phase4")
    db = base / "test.duckdb"
    load_raw(db_path=db)
    build_cleaned(db_path=db)
    build_reporting(db_path=db)
    load_drivers(db_path=db)
    build_production_plan(db_path=db)
    build_driver_budget(db_path=db)
    templates = base / "templates"
    dist = build_templates(db_path=db, out_dir=templates)
    return db, templates, dist


@pytest.fixture
def workspace(budget_db, tmp_path):
    """A fresh copy of the database and an empty returns folder, for one test."""
    db, templates, dist = budget_db
    copy = tmp_path / "test.duckdb"
    shutil.copy(db, copy)
    returns = tmp_path / "returns"
    returns.mkdir()
    return copy, templates, returns, dist
