"""Shared test setup for Phase 7.

The tests never touch your real helixa.duckdb: cockpit_db builds a fresh database in a
temporary folder with the Phase 2 to 6 code (rules-only challenger, no Ollama needed,
2027 actuals simulated by Phase 6). Built once per test run (about 15 seconds).
"""
import shutil
import sys
from pathlib import Path

import pytest

PHASE7 = Path(__file__).resolve().parents[1]
ROOT = PHASE7.parent
for folder in (PHASE7, ROOT / "phase2", ROOT / "phase5", ROOT / "phase6"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import helixa_cockpit.paths  # noqa: E402,F401  (adds phase3 and phase6)
import helixa_variance.paths  # noqa: E402,F401
import helixa_challenger.paths  # noqa: E402,F401  (adds phase4)


@pytest.fixture(scope="session")
def cockpit_db_master(tmp_path_factory):
    """Phases 2 to 6 in a temporary folder."""
    from helixa_budget.driver_budget import build_driver_budget
    from helixa_budget.drivers import load_drivers
    from helixa_budget.excel_templates import build_templates
    from helixa_budget.production_plan import build_production_plan
    from helixa_challenger.challenger import run_challenger
    from helixa_challenger.evidence import build_evidence
    from helixa_ingest.build_cleaned import build_cleaned
    from helixa_ingest.build_reporting import build_reporting
    from helixa_ingest.load_raw import load_raw
    from helixa_returns.manager_simulator import simulate
    from helixa_returns.read_returns import load_returns
    from helixa_variance.run_phase6 import run as run_phase6

    base = tmp_path_factory.mktemp("phase7")
    db = base / "test.duckdb"
    for step in (load_raw, build_cleaned, build_reporting, load_drivers, build_production_plan, build_driver_budget):
        step(db_path=db)
    build_templates(db_path=db, out_dir=base / "templates")
    simulate(template_dir=base / "templates", out_dir=base / "returns", key_path=base / "key.csv", db_path=db)
    load_returns(returns_dir=base / "returns", db_path=db)
    build_evidence(db_path=db)
    run_challenger(db_path=db, rules_only=True, progress=lambda text: None)
    exports = base / "sap_exports_2027"
    run_phase6(db_path=db, export_dir=exports, key_path=exports / "_manifest" / "key.csv",
               reports_dir=base / "reports6")
    return db


@pytest.fixture
def cockpit_db(cockpit_db_master, tmp_path):
    """A fresh copy of that database for one test."""
    copy = tmp_path / "test.duckdb"
    shutil.copy(cockpit_db_master, copy)
    return copy


@pytest.fixture(scope="session")
def powerbi_data(cockpit_db_master, tmp_path_factory):
    """The Parquet export of cockpit_db_master (step 1), written once."""
    from helixa_cockpit.export_parquet import export

    out = tmp_path_factory.mktemp("powerbi_data")
    export(db_path=cockpit_db_master, out_dir=out)
    return out
