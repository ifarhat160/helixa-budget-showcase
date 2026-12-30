"""Step 4: build the "cleaned" layer (also called "silver") and the dq_issues table.

raw      = exact copy of SAP, all text           (step 2)
cleaned  = same tables, but usable:               (this step)
           - real types: dates are DATE, amounts are numbers
           - SAP keys without leading zeros (0000603100 -> 603100)
           - exact duplicate rows removed
           - every other problem is KEPT but FLAGGED in a column "dq_rules",
             so nothing disappears silently
           - ACDOCA gets POPER_REPORT: special periods 13-16 are reported in period 12
dq_issues = the list of every problem found by the step 3 rules,
            with what we did about it ("action")

Why not delete bad rows? Because the controller must see them and get them fixed
in SAP. The reporting layer (step 5) decides what to exclude.
"""
from datetime import datetime

import duckdb
import pandas as pd

from helixa_ingest.load_raw import DEFAULT_DB_PATH
from helixa_ingest.prepare import DATE_COLUMNS, typed_tables
from helixa_ingest.quality_rules import KEYS, record_key, run_quality_checks

# What the cleaned layer does about each rule
ACTIONS = {
    "duplicate_row": "removed (exact copy)",
    "special_period": "kept, reported in period 12",
    "missing_fx_rate": "kept, rate still missing",
}
DEFAULT_ACTION = "kept, flagged in dq_rules"


def clean_tables(tables, issues):
    """Return {table: cleaned DataFrame}. tables = typed tables, issues = step 3 output."""
    cleaned = {}
    for name, df in tables.items():
        df = df.drop(columns=["_loaded_at"], errors="ignore")
        if name in KEYS:
            # 1. remove exact duplicate rows (same primary key = same SAP line)
            df = df.drop_duplicates(KEYS[name], keep="first").copy()
            # 2. flag the remaining problems: one text column listing the broken rules
            keys = df.apply(lambda row: record_key(name, row), axis=1)
            mine = issues[(issues["table"] == name.upper()) & (issues["rule"] != "duplicate_row")]
            flags = mine.groupby("record_key")["rule"].agg(", ".join)
            df["dq_rules"] = keys.map(flags)
        if name == "acdoca":
            df["POPER_REPORT"] = df["POPER"].clip(upper=12)
        cleaned[name] = df
    return cleaned


def build_cleaned(db_path=DEFAULT_DB_PATH):
    """Read raw, check, clean, and write schema 'cleaned' + table cleaned.dq_issues."""
    tables = typed_tables(db_path)
    issues = run_quality_checks(tables)
    cleaned = clean_tables(tables, issues)

    issues = issues.copy()
    issues["action"] = issues["rule"].map(ACTIONS).fillna(DEFAULT_ACTION)
    issues["checked_at"] = datetime.now().replace(microsecond=0)

    con = duckdb.connect(str(db_path))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS cleaned")
        for name, df in cleaned.items():
            con.execute(f"CREATE OR REPLACE TABLE cleaned.{name} AS SELECT * FROM df")
            for col in DATE_COLUMNS.get(name, []):            # timestamps -> plain dates
                con.execute(f"ALTER TABLE cleaned.{name} ALTER {col} TYPE DATE")
        if "tcurr" in cleaned:
            con.execute("ALTER TABLE cleaned.tcurr ALTER VALID_FROM TYPE DATE")
        con.execute("CREATE OR REPLACE TABLE cleaned.dq_issues AS SELECT * FROM issues")
        counts = {name: con.execute(f"SELECT COUNT(*) FROM cleaned.{name}").fetchone()[0]
                  for name in [*cleaned, "dq_issues"]}
    finally:
        con.close()
    return counts


if __name__ == "__main__":
    # Run: python -m helixa_ingest.build_cleaned  (after python -m helixa_ingest.load_raw)
    counts = build_cleaned()
    for name, n in counts.items():
        print(f"cleaned.{name:<10} {n:>6} rows")

    con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
    print("\nWhat happened to each problem:")
    print(con.sql("""
        SELECT action, COUNT(*) AS issues
        FROM cleaned.dq_issues GROUP BY action ORDER BY issues DESC
    """))
    print("ACDOCA rows flagged (first 5):")
    print(con.sql("""
        SELECT RBUKRS, BELNR, BUDAT, RACCT, RCNTR, HSL, dq_rules
        FROM cleaned.acdoca WHERE dq_rules IS NOT NULL ORDER BY BELNR LIMIT 5
    """))
    con.close()
