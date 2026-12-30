"""Step 1 tests: the 2027 drivers in DuckDB."""
import shutil

import duckdb
import pandas as pd
import pytest

from helixa_budget.drivers import get_parameter, load_drivers, read_drivers
from helixa_budget.paths import DEFAULT_DRIVER_DIR


@pytest.fixture(scope="module")
def loaded(phase2_db):
    counts, problems = load_drivers(db_path=phase2_db)
    con = duckdb.connect(str(phase2_db), read_only=True)
    yield con, counts, problems
    con.close()


def test_three_driver_tables_loaded(loaded):
    _, counts, _ = loaded
    assert counts == {"sales_volume": 72, "headcount": 19, "parameters": 14}


def test_real_drivers_have_no_problem(loaded):
    _, _, problems = loaded
    assert problems == []


def test_codes_stay_text_and_periods_become_numbers(loaded):
    con, _, _ = loaded
    cc, period, key = con.execute("""SELECT h.cost_center, s.period, s.period_key
                                     FROM drivers.headcount h, drivers.sales_volume s
                                     LIMIT 1""").fetchone()
    assert isinstance(cc, str) and isinstance(period, int)
    assert 202701 <= key <= 202712


def test_headcount_totals(loaded):
    con, _, _ = loaded
    fte = dict(con.execute("SELECT company_code, SUM(fte) FROM drivers.headcount GROUP BY 1").fetchall())
    assert fte == {"FR01": 72, "US01": 41}      # decision of 2026-12-12


def test_company_parameter_wins_over_all(loaded):
    con, _, _ = loaded
    assert get_parameter(con, "average_gross_salary", "FR01") == 42000
    assert get_parameter(con, "average_gross_salary", "US01") == 62000
    assert get_parameter(con, "scrap_rate", "US01") == 0.03       # comes from the ALL line
    with pytest.raises(KeyError):
        get_parameter(con, "no_such_driver", "FR01")


def test_check_catches_broken_drivers(phase2_db, tmp_path):
    """Break the driver files on purpose: the check must complain."""
    db = tmp_path / "broken.duckdb"
    shutil.copy(phase2_db, db)
    drv = tmp_path / "drivers"
    shutil.copytree(DEFAULT_DRIVER_DIR, drv)
    sales = pd.read_csv(drv / "drv_sales_volume_2027.csv", dtype=str)
    sales = sales[~((sales.MATNR == "HX-1002") & (sales.POPER == "005"))]   # one month missing
    sales.loc[sales.index[0], "MATNR"] = "HX-9999"                         # unknown product
    sales.to_csv(drv / "drv_sales_volume_2027.csv", index=False)
    hc = pd.read_csv(drv / "drv_headcount_2027.csv", dtype=str)
    hc = hc[hc.KOSTL != "490400"]                                           # cost center forgotten
    hc.to_csv(drv / "drv_headcount_2027.csv", index=False)

    _, problems = load_drivers(db_path=db, driver_dir=drv)
    text = "\n".join(problems)
    assert "HX-9999 unknown" in text
    assert "HX-1002 has 11 months" in text
    assert "490400 has no headcount" in text


def test_read_drivers_does_not_need_a_database():
    tables = read_drivers()
    assert set(tables) == {"sales_volume", "headcount", "parameters"}
    assert tables["sales_volume"]["quantity"].sum() > 0
