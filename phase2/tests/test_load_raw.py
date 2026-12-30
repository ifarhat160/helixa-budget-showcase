"""Step 2 tests: the raw layer in DuckDB."""
import duckdb
import pandas as pd
import pytest

from helixa_ingest.load_raw import load_raw
from helixa_ingest.sap_reader import DEFAULT_EXPORT_DIR


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """Load into a temporary database, so tests never touch your real helixa.duckdb."""
    path = tmp_path_factory.mktemp("db") / "test.duckdb"
    counts = load_raw(db_path=path)
    con = duckdb.connect(str(path), read_only=True)
    yield con, counts
    con.close()


def test_one_table_per_file(db):
    con, counts = db
    tables = {r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'raw'").fetchall()}
    assert len(tables) == 14
    assert {"acdoca", "acdocp", "tcurr", "csks_cskt"} <= tables


def test_row_counts_match_manifest(db):
    _, counts = db
    expected = pd.read_csv(DEFAULT_EXPORT_DIR / "_manifest" / "row_counts.csv")
    for row in expected.itertuples():
        assert counts[row.file.lower()] == row.rows, row.file


def test_all_sap_columns_are_text(db):
    con, _ = db
    types = con.execute("""
        SELECT DISTINCT data_type FROM information_schema.columns
        WHERE table_schema = 'raw' AND NOT column_name LIKE '\\_%' ESCAPE '\\'
    """).fetchall()
    assert types == [("VARCHAR",)]


def test_raw_keeps_sap_format(db):
    con, _ = db
    racct, hsl = con.execute(
        "SELECT RACCT, HSL FROM raw.acdoca WHERE _row_number = 3").fetchone()
    assert racct == "0000603100"      # leading zeros still there
    assert hsl == "1.956,48-"         # SAP amount, not converted


def test_reload_does_not_duplicate(tmp_path):
    path = tmp_path / "twice.duckdb"
    load_raw(db_path=path)
    counts = load_raw(db_path=path)
    assert counts["acdoca"] == 5314
