"""Step 5 tests: the reporting (star schema) layer."""
import duckdb
import pytest

from helixa_ingest.build_cleaned import build_cleaned
from helixa_ingest.build_reporting import TABLES, build_reporting
from helixa_ingest.load_raw import load_raw


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "test.duckdb"
    load_raw(db_path=db)
    build_cleaned(db_path=db)
    build_reporting(db_path=db)
    con = duckdb.connect(str(db), read_only=True)
    yield con
    con.close()


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def test_all_tables_built_and_not_empty(con):
    for name in TABLES:
        assert one(con, f"SELECT COUNT(*) FROM reporting.{name}") > 0, name


def test_actuals_total_matches_cleaned(con):
    """Nothing lost or invented between cleaned and reporting."""
    rep = one(con, "SELECT ROUND(SUM(amount_eur), 2) FROM reporting.fact_actuals")
    cln = one(con, "SELECT ROUND(SUM(KSL), 2) FROM cleaned.acdoca")
    assert rep == cln


def test_only_flagged_rows_break_the_links(con):
    """A fact row whose cost center or account is not in its dimension must be flagged."""
    orphans = one(con, """
        SELECT COUNT(*) FROM reporting.fact_actuals f
        LEFT JOIN reporting.dim_cost_center c USING (cost_center)
        LEFT JOIN reporting.dim_account a USING (account)
        WHERE ((f.cost_center IS NOT NULL AND c.cost_center IS NULL) OR a.account IS NULL)
          AND f.dq_status = 'ok'""")
    assert orphans == 0


def test_every_fact_period_exists_in_dim_period(con):
    for fact in ("fact_actuals", "fact_budget", "fact_production", "fact_stock_movement"):
        missing = one(con, f"""SELECT COUNT(*) FROM reporting.{fact} f
                               ANTI JOIN reporting.dim_period p USING (period_key)""")
        assert missing == 0, fact


def test_budget_versions_are_known(con):
    assert one(con, """SELECT COUNT(*) FROM reporting.fact_budget
                       ANTI JOIN reporting.dim_version USING (version)""") == 0


def test_special_period_lands_in_december(con):
    assert one(con, "SELECT MAX(period) FROM reporting.fact_actuals") == 12


def test_standard_hours_on_every_clean_confirmation(con):
    assert one(con, """SELECT COUNT(*) FROM reporting.fact_production
                       WHERE standard_hours IS NULL AND dq_status = 'ok'""") == 0


def test_every_account_has_a_reporting_line(con):
    assert one(con, "SELECT COUNT(*) FROM reporting.dim_account WHERE reporting_line IS NULL") == 0
