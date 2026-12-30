"""Where Phase 7 finds its inputs and writes its outputs.

Phase 7 only READS the shared database (it never changes it):

    helixa-budget-showcase/
      phase2/helixa.duckdb      <- the database (Phases 2 to 6 tables)
      phase7/                   <- this folder
        powerbi_data/           <- Parquet files that Power BI reads (step 1)
        powerbi/                <- the .pbix file and its screenshots (steps 2 to 4)
        reports/                <- budget book and commentary (steps 5 and 6)
"""
import sys
from pathlib import Path

PHASE7_DIR = Path(__file__).resolve().parents[1]          # ...\helixa-budget-showcase\phase7
ROOT_DIR = PHASE7_DIR.parent                              # ...\helixa-budget-showcase
DEFAULT_DB_PATH = ROOT_DIR / "phase2" / "helixa.duckdb"
POWERBI_DATA_DIR = PHASE7_DIR / "powerbi_data"
POWERBI_DIR = PHASE7_DIR / "powerbi"
REPORTS_DIR = PHASE7_DIR / "reports"

# Phase 7 reuses Phase 3 constants (budget year), the Phase 5 Ollama client and the Phase 6 bridge steps.
for folder in (ROOT_DIR / "phase3", ROOT_DIR / "phase5", ROOT_DIR / "phase6"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
