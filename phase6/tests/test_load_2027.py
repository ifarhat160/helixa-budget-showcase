"""Step 2b: the 2027 actuals in the database, through the Phase 2 pipeline."""
import duckdb

from helixa_variance.load_2027 import build_staging_folder, load_2027


def _one(db, sql):
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_2027_rows_are_loaded_and_clean(actuals_db):
    rows, flagged, months = _one(actuals_db, """
        SELECT COUNT(*), COUNT(*) FILTER (WHERE dq_status <> 'ok'), COUNT(DISTINCT period)
        FROM reporting.fact_actuals WHERE fiscal_year = 2027""")[0]
    assert rows > 1000 and flagged == 0 and months == 6
    assert _one(actuals_db, "SELECT COUNT(*) FROM reporting.fact_production WHERE period_key >= 202701")[0][0] > 0
    assert _one(actuals_db, """SELECT COUNT(*) FROM reporting.fact_fx_rate
                               WHERE period_key BETWEEN 202701 AND 202706 AND rate_type <> 'budget'""")[0][0] == 12


def test_us01_is_converted_at_the_actual_rate(actuals_db):
    (ratio,) = _one(actuals_db, """
        SELECT SUM(amount_local) / SUM(amount_eur) FROM reporting.fact_actuals
        WHERE fiscal_year = 2027 AND period = 6 AND company_code = 'US01' AND account = '701000'""")[0]
    assert abs(ratio - 1.215) < 0.001


def test_2025_2026_untouched_and_rerun_is_safe(actuals_db, budget_db_master, exports_2027):
    before = _one(budget_db_master, "SELECT COUNT(*), SUM(amount_eur) FROM reporting.fact_actuals")[0]
    after = _one(actuals_db, "SELECT COUNT(*), SUM(amount_eur) FROM reporting.fact_actuals WHERE fiscal_year < 2027")[0]
    assert before[0] == after[0] and abs(before[1] - after[1]) < 0.01
    n = _one(actuals_db, "SELECT COUNT(*) FROM reporting.fact_actuals WHERE fiscal_year = 2027")[0][0]
    load_2027(db_path=actuals_db, export_2027=exports_2027)          # twice: no duplicates
    assert _one(actuals_db, "SELECT COUNT(*) FROM reporting.fact_actuals WHERE fiscal_year = 2027")[0][0] == n


def test_staging_folder_has_tcurr_with_2027(tmp_path, exports_2027):
    staging = build_staging_folder(tmp_path / "s", export_2027=exports_2027)
    text = (staging / "TCURR.txt").read_bytes().decode("cp1252")
    assert "1,21500" in text and "1,16500" in text          # June 2027 average + a 2026 rate
    assert (staging / "CSKS_CSKT.txt").exists() and (staging / "ACDOCA.txt").exists()


def test_answer_key_never_reaches_the_database(actuals_db):
    tables = [t for (t,) in _one(actuals_db, "SELECT table_name FROM information_schema.tables")]
    assert not [t for t in tables if "answer" in t.lower() or "key" in t.lower()]
