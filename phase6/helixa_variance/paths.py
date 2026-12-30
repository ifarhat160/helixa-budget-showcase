"""Where Phase 6 finds its inputs and writes its outputs.

Phase 6 has no database of its own: it reads the budget versions and the actuals
from the same DuckDB file as Phases 2 to 5 and writes its own tables there.

    helixa-budget-showcase/
      phase2/helixa.duckdb      <- the database (Phases 2 to 5 tables)
      phase6/                   <- this folder
"""
import sys
from pathlib import Path

PHASE6_DIR = Path(__file__).resolve().parents[1]          # ...\helixa-budget-showcase\phase6
ROOT_DIR = PHASE6_DIR.parent                              # ...\helixa-budget-showcase
DEFAULT_DB_PATH = ROOT_DIR / "phase2" / "helixa.duckdb"
REPORTS_DIR = PHASE6_DIR / "reports"

# Phase 6 reuses Phase 3 constants (budget year, parameters).
PHASE3_DIR = ROOT_DIR / "phase3"
if str(PHASE3_DIR) not in sys.path:
    sys.path.insert(0, str(PHASE3_DIR))

# Phase 6 re-uses the Phase 0 reference data and the Phase 1 simulator to create the 2027 actuals.
PHASE0_REF_DIR = ROOT_DIR / "phase0" / "reference-data"
PHASE1_DIR = ROOT_DIR / "phase1"
PHASE1_EXPORT_DIR = PHASE1_DIR / "sap_exports"
PHASE2_DIR = ROOT_DIR / "phase2"
EXPORT_2027_DIR = PHASE6_DIR / "sap_exports_2027"
