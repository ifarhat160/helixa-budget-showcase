"""Where Phase 5 finds its inputs and writes its outputs.

Phase 5 has no database of its own: it reads the managers' returns (BUD2027_V1)
from the same DuckDB file and writes its findings there, in schema budget.

    helixa-budget-showcase/
      phase2/helixa.duckdb      <- the database (Phase 2 + 3 + 4 tables)
      phase5/                   <- this folder

IMPORTANT: this file does NOT point to the Phase 4 answer key (the CSV of the manager simulator).
The challenger must never see the answers. Only evaluate.py (step 4) opens it.
"""
import sys
from pathlib import Path

PHASE5_DIR = Path(__file__).resolve().parents[1]          # ...\helixa-budget-showcase\phase5
ROOT_DIR = PHASE5_DIR.parent                              # ...\helixa-budget-showcase
DEFAULT_DB_PATH = ROOT_DIR / "phase2" / "helixa.duckdb"
SETTINGS_PATH = PHASE5_DIR / "ollama_settings.json"
CACHE_DIR = PHASE5_DIR / "llm_cache"
REPORTS_DIR = PHASE5_DIR / "reports"

# Phase 5 reuses Phase 3 and Phase 4 constants (budget year, versions, accounts).
for phase in ("phase3", "phase4"):
    folder = str(ROOT_DIR / phase)
    if folder not in sys.path:
        sys.path.insert(0, folder)
