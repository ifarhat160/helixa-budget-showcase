"""Where Phase 3 finds its inputs.

Phase 3 does not have its own database: it adds new schemas (drivers, budget)
to the Phase 2 database, so Power BI later reads ONE file with actuals AND budget.

    helixa-budget-showcase/
      phase0/reference-data/   <- driver files (drv_*.csv)
      phase2/helixa.duckdb     <- the database built by Phase 2
      phase3/                  <- this folder
"""
from pathlib import Path

PHASE3_DIR = Path(__file__).resolve().parents[1]          # ...\helixa-budget-showcase\phase3
ROOT_DIR = PHASE3_DIR.parent                              # ...\helixa-budget-showcase
DEFAULT_DB_PATH = ROOT_DIR / "phase2" / "helixa.duckdb"
DEFAULT_DRIVER_DIR = ROOT_DIR / "phase0" / "reference-data"
