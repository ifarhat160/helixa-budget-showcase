"""Where Phase 4 finds its inputs and writes its outputs.

Phase 4 has no database of its own either: the managers' returns are written
to the same DuckDB file as actuals and the driver budget.

    helixa-budget-showcase/
      phase2/helixa.duckdb      <- the database (Phase 2 + Phase 3 schemas)
      phase3/templates/         <- the 19 templates sent to the managers
      phase4/returns/           <- the workbooks sent back by the managers
      phase4/                   <- this folder
"""
import sys
from pathlib import Path

PHASE4_DIR = Path(__file__).resolve().parents[1]          # ...\helixa-budget-showcase\phase4
ROOT_DIR = PHASE4_DIR.parent                              # ...\helixa-budget-showcase
DEFAULT_DB_PATH = ROOT_DIR / "phase2" / "helixa.duckdb"
TEMPLATE_DIR = ROOT_DIR / "phase3" / "templates"
RETURNS_DIR = PHASE4_DIR / "returns"

# Phase 4 reuses a few Phase 3 constants (column positions, accounts a manager may add).
PHASE3_DIR = ROOT_DIR / "phase3"
if str(PHASE3_DIR) not in sys.path:
    sys.path.insert(0, str(PHASE3_DIR))
