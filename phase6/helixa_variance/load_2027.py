"""Step 2b: load the 2027 actuals into the database, through the Phase 2 pipeline.

    python -m helixa_variance.load_2027

The 2027 files get exactly the same treatment as the 2025-26 files: Phase 2 reads
them (SAP formats), checks them (the 27 quality rules) and builds the reporting
tables. To leave your Phase 2 database untouched while doing that, we work in a
STAGING copy:

    1. a temporary folder = the Phase 1 master data files (T001, CSKS, MARA ...)
       + TCURR with the 2027 rates added + the 2027 ACDOCA, AFKO_AFRU, MATDOC
    2. Phase 2 load_raw -> build_cleaned -> build_reporting into a temporary database
    3. the 2027 rows of 4 reporting tables are copied into ../phase2/helixa.duckdb:
           fact_actuals         fiscal_year 2027 (version ACT, dq_status ok / flagged)
           fact_production      confirmations from 01.2027
           fact_stock_movement  goods movements from 01.2027
           fact_fx_rate         2027 average and closing rates
       Old 2027 rows are deleted first, so you can re-run it.

Note: re-running the Phase 2 pipeline rebuilds the reporting tables without 2027.
Then simply run this step again.
"""
import shutil
import sys
import tempfile
from pathlib import Path

import duckdb

from helixa_variance.paths import DEFAULT_DB_PATH, EXPORT_2027_DIR, PHASE1_EXPORT_DIR, PHASE2_DIR

if str(PHASE2_DIR) not in sys.path:
    sys.path.insert(0, str(PHASE2_DIR))

from helixa_ingest.build_cleaned import build_cleaned  # noqa: E402  (Phase 2)
from helixa_ingest.build_reporting import build_reporting  # noqa: E402
from helixa_ingest.load_raw import load_raw  # noqa: E402

YEAR = 2027
LAST_MONTH = 6
TRANSACTION_FILES = ("ACDOCA.txt", "AFKO_AFRU.txt", "MATDOC.txt")
HEADER_LINES = 6            # SE16N: 4 technical lines, 1 blank line, 1 column header
COPIED = {                  # table -> which rows are 2027
    "fact_actuals": f"fiscal_year = {YEAR}",
    "fact_production": f"period_key >= {YEAR}01",
    "fact_stock_movement": f"period_key >= {YEAR}01",
    "fact_fx_rate": f"period_key >= {YEAR}01 AND rate_type IN ('average', 'closing')",
}


def build_staging_folder(staging, export_2027=EXPORT_2027_DIR, phase1_exports=PHASE1_EXPORT_DIR):
    """Master data from Phase 1, transactions from 2027, TCURR = Phase 1 rates + 2027 rates."""
    staging = Path(staging)
    staging.mkdir(parents=True, exist_ok=True)
    for path in sorted(Path(phase1_exports).glob("*.txt")):
        if path.name not in TRANSACTION_FILES:
            shutil.copy(path, staging / path.name)
    for name in TRANSACTION_FILES:
        source = Path(export_2027) / name
        if not source.exists():
            raise FileNotFoundError(f"{source} not found: run python -m helixa_variance.simulate_2027 first.")
        shutil.copy(source, staging / name)
    # TCURR.txt = the Phase 1 file + the data lines of TCURR_2027.txt (same columns, same format)
    new_lines = (Path(export_2027) / "TCURR_2027.txt").read_bytes().split(b"\r\n")[HEADER_LINES:]
    old = (staging / "TCURR.txt").read_bytes()
    (staging / "TCURR.txt").write_bytes(old + b"\r\n".join(line for line in new_lines if line) + b"\r\n")
    return staging


def load_2027(db_path=DEFAULT_DB_PATH, export_2027=EXPORT_2027_DIR, phase1_exports=PHASE1_EXPORT_DIR):
    """Run Phase 2 on the staging folder and copy the 2027 rows. Returns a summary DataFrame."""
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}. Run Phases 2 to 5 first.")
    with tempfile.TemporaryDirectory(prefix="helixa2027_") as tmp:
        staging = build_staging_folder(Path(tmp) / "sap_exports", export_2027, phase1_exports)
        staging_db = Path(tmp) / "staging.duckdb"
        load_raw(export_dir=staging, db_path=staging_db)
        build_cleaned(db_path=staging_db)
        build_reporting(db_path=staging_db)

        con = duckdb.connect(str(db_path))
        try:
            con.execute(f"ATTACH '{staging_db.as_posix()}' AS staging (READ_ONLY)")
            for table, where in COPIED.items():
                con.execute(f"DELETE FROM reporting.{table} WHERE {where}")
                con.execute(f"INSERT INTO reporting.{table} SELECT * FROM staging.reporting.{table} WHERE {where}")
            summary = con.execute(f"""
                SELECT company_code, period,
                       COUNT(*) AS rows,
                       COUNT(*) FILTER (WHERE dq_status <> 'ok') AS flagged,
                       ROUND(-SUM(amount_eur) FILTER (WHERE account LIKE '7%') / 1000, 1) AS revenue_k_eur,
                       ROUND(-SUM(amount_eur) FILTER (WHERE account NOT LIKE '9%') / 1000, 1) AS result_k_eur
                FROM reporting.fact_actuals WHERE fiscal_year = {YEAR}
                GROUP BY ALL ORDER BY ALL""").df()
            budget = con.execute(f"""
                SELECT company_code,
                       ROUND(-SUM(amount_eur) FILTER (WHERE account LIKE '7%') / 1000, 1) AS budget_revenue_k_eur,
                       ROUND(-SUM(amount_eur) FILTER (WHERE account NOT LIKE '9%') / 1000, 1) AS budget_result_k_eur
                FROM budget.budget_final WHERE period <= {LAST_MONTH} GROUP BY 1""").df()
            summary = summary.merge(budget, on="company_code", how="left")
            issues = con.execute(" UNION ALL ".join(
                f"SELECT '{table}' AS table_name, dq_rules, COUNT(*) AS n FROM reporting.{table} "
                f"WHERE {where} AND dq_status <> 'ok' GROUP BY ALL"
                for table, where in COPIED.items() if table != "fact_fx_rate")).df()
            con.execute("DETACH staging")
        finally:
            con.close()
    return summary, issues


if __name__ == "__main__":
    import pandas as pd

    try:
        summary, issues = load_2027()
    except FileNotFoundError as problem:
        print(problem)
        sys.exit(1)
    pd.set_option("display.width", 140)
    print(f"2027 actuals loaded into {DEFAULT_DB_PATH} (reporting.fact_actuals, version ACT):\n")
    print(summary.drop(columns=["budget_revenue_k_eur", "budget_result_k_eur"]).to_string(index=False))
    total = summary.groupby("company_code").agg(
        actual_revenue=("revenue_k_eur", "sum"), budget_revenue=("budget_revenue_k_eur", "first"),
        actual_result=("result_k_eur", "sum"), budget_result=("budget_result_k_eur", "first"))
    print("\nJanuary-June 2027, actual vs FINAL budget, k EUR:")
    print(total.round(1).to_string())
    print(f"\n2027 rows flagged by the Phase 2 quality rules: {int(issues.n.sum()) if len(issues) else 0}")
    if len(issues):
        print(issues.to_string(index=False))
    print("\nNext (step 3): the variance engine.")
