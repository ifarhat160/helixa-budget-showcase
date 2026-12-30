"""Shared test setup for Phase 3.

Phase 3 reads the database built by Phase 2. The tests never touch your real
helixa.duckdb: they rebuild a fresh copy in a temporary folder using the
Phase 2 code (that is why we add ../phase2 to Python's search path).
"""
import sys
from pathlib import Path

import pytest

PHASE2_DIR = Path(__file__).resolve().parents[2] / "phase2"
sys.path.insert(0, str(PHASE2_DIR))

from helixa_ingest.build_cleaned import build_cleaned      # noqa: E402  (import after sys.path)
from helixa_ingest.build_reporting import build_reporting  # noqa: E402
from helixa_ingest.load_raw import load_raw                # noqa: E402


@pytest.fixture(scope="session")
def phase2_db(tmp_path_factory):
    """A temporary database with the Phase 2 raw, cleaned and reporting layers (built once)."""
    db = tmp_path_factory.mktemp("db") / "test.duckdb"
    load_raw(db_path=db)
    build_cleaned(db_path=db)
    build_reporting(db_path=db)
    return db
