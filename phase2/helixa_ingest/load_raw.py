"""Step 2: load every SAP export, as-is, into the "raw" layer of a DuckDB database.

What is DuckDB? A database that lives in ONE file on your PC (helixa.duckdb).
No server to install: Python opens the file and you can query it with SQL.

The raw layer (also called "bronze") is an exact copy of the source files:
- one table per file: ACDOCA.txt -> raw.acdoca
- every column stays TEXT (VARCHAR): we do not convert or fix anything yet,
  so we can always go back and see what SAP really sent
- 3 extra "audit" columns tell us where each row came from:
    _source_file  the file name (ACDOCA.txt)
    _row_number   the line number in the file (1 = first data line)
    _loaded_at    when the load ran
"""
from datetime import datetime
from pathlib import Path

import duckdb

from helixa_ingest.sap_reader import DEFAULT_EXPORT_DIR, list_export_files, read_sap_file

# The database file is created in the phase2 folder
DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "helixa.duckdb"


def load_raw(export_dir=DEFAULT_EXPORT_DIR, db_path=DEFAULT_DB_PATH):
    """Load all .txt exports into raw.<table>. Returns {table name: row count}."""
    loaded_at = datetime.now().replace(microsecond=0)
    counts = {}
    con = duckdb.connect(str(db_path))            # opens the file (creates it if missing)
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS raw")   # a schema = a folder for tables
        for path in list_export_files(export_dir):
            df = read_sap_file(path)                     # step 1: all text
            df["_source_file"] = path.name
            df["_row_number"] = range(1, len(df) + 1)
            df["_loaded_at"] = loaded_at
            table = path.stem.lower()                    # ACDOCA -> acdoca
            # DuckDB can read a pandas table directly by its Python variable name (df).
            # CREATE OR REPLACE = each run starts from a clean copy (safe to re-run).
            con.execute(f"CREATE OR REPLACE TABLE raw.{table} AS SELECT * FROM df")
            counts[table] = con.execute(f"SELECT COUNT(*) FROM raw.{table}").fetchone()[0]
    finally:
        con.close()                                      # always release the file
    return counts


if __name__ == "__main__":
    # Run: python -m helixa_ingest.load_raw
    counts = load_raw()
    print(f"Database: {DEFAULT_DB_PATH}\n")
    for table, n in counts.items():
        print(f"raw.{table:<10} {n:>6} rows")

    # A first SQL query on the raw layer: amounts are still SAP text
    con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
    print("\nFirst 3 rows of raw.acdoca (still text):")
    print(con.sql("""
        SELECT RBUKRS, BELNR, BUDAT, RACCT, HSL, _source_file, _row_number
        FROM raw.acdoca
        LIMIT 3
    """))
    con.close()
