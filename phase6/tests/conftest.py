"""Shared test setup for Phase 6.

The tests never touch your real helixa.duckdb: budget_db rebuilds a fresh database
in a temporary folder with the Phase 2 to 5 code (actuals, driver budget, templates,
simulated managers' returns = BUD2027_V1, rules-only challenge = budget.challenge_findings).
No Ollama needed: the rules-only challenger gives the same verdicts as the AI run.
"""
import shutil
import sys
from pathlib import Path

import pytest

PHASE6 = Path(__file__).resolve().parents[1]
ROOT = PHASE6.parent
for folder in (PHASE6, ROOT / "phase2", ROOT / "phase5"):
    sys.path.insert(0, str(folder))

import helixa_variance.paths  # noqa: E402,F401  (adds phase3)
import helixa_challenger.paths  # noqa: E402,F401  (adds phase3 and phase4)


@pytest.fixture(scope="session")
def budget_db_master(tmp_path_factory):
    """Phases 2-5 in a temporary folder. Built once per test run (a few seconds)."""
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

    base = tmp_path_factory.mktemp("phase6")
    db = base / "test.duckdb"
    for step in (load_raw, build_cleaned, build_reporting, load_drivers, build_production_plan, build_driver_budget):
        step(db_path=db)
    templates = base / "templates"
    build_templates(db_path=db, out_dir=templates)
    returns = base / "returns"
    simulate(template_dir=templates, out_dir=returns, key_path=base / "key.csv", db_path=db)
    load_returns(returns_dir=returns, db_path=db)
    build_evidence(db_path=db)
    run_challenger(db_path=db, rules_only=True, progress=lambda text: None)
    return db


@pytest.fixture
def budget_db(budget_db_master, tmp_path):
    """A fresh copy of that database for one test."""
    copy = tmp_path / "test.duckdb"
    shutil.copy(budget_db_master, copy)
    return copy


@pytest.fixture(scope="session")
def actuals_db_master(budget_db_master, tmp_path_factory):
    """budget_db + step 1 (final budget) + step 2 (2027 actuals simulated and loaded). Built once."""
    from helixa_variance.budget_final import build_final_budget
    from helixa_variance.load_2027 import load_2027
    from helixa_variance.simulate_2027 import simulate

    base = tmp_path_factory.mktemp("phase6_actuals")
    db = base / "test.duckdb"
    shutil.copy(budget_db_master, db)
    build_final_budget(db_path=db)
    exports = base / "sap_exports_2027"
    simulate(db_path=db, out_dir=exports, key_path=exports / "_manifest" / "key.csv")
    load_2027(db_path=db, export_2027=exports)
    return db


@pytest.fixture
def actuals_db(actuals_db_master, tmp_path):
    """A fresh copy of the database with the 2027 actuals, for one test."""
    copy = tmp_path / "test.duckdb"
    shutil.copy(actuals_db_master, copy)
    return copy


@pytest.fixture(scope="session")
def exports_2027(actuals_db_master):
    """The 2027 SAP files written by the simulator for actuals_db_master."""
    return actuals_db_master.parent / "sap_exports_2027"
