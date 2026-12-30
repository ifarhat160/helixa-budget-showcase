"""Step 3 tests: the driver-based budget in money."""
import duckdb
import pandas as pd
import pytest

from helixa_budget.driver_budget import VERSION, build_driver_budget, normalise_n1
from helixa_budget.drivers import load_drivers
from helixa_budget.production_plan import build_production_plan


@pytest.fixture(scope="module")
def con(phase2_db):
    load_drivers(db_path=phase2_db)
    build_production_plan(db_path=phase2_db)
    build_driver_budget(db_path=phase2_db)
    con = duckdb.connect(str(phase2_db), read_only=True)
    yield con
    con.close()


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def test_normalise_n1_removes_one_off_keeps_seasonal_fills_gap():
    """Toy line: 100 a month; 2026 has a one-off in Oct, a March spike seen in 2025 too, May missing."""
    rows = []
    for year in (2025, 2026):
        for m in range(1, 13):
            amount = 100.0
            if m == 3:
                amount = 300.0                       # every year: seasonal
            if year == 2026 and m == 10:
                amount = 500.0                       # only 2026: one-off
            if year == 2026 and m == 5:
                continue                             # flagged in Phase 2: missing
            rows.append(("FR01", "490200", "622600", year, m, amount))
    act = pd.DataFrame(rows, columns=["company_code", "cost_center", "account", "fiscal_year", "period", "amount"])
    lines, adj = normalise_n1(act)
    by_month = dict(zip(lines["period"], lines["amount"]))
    assert by_month[3] == 300 and by_month[10] == 100 and by_month[5] == 100
    assert sorted(adj["period"]) == [5, 10]


def test_payroll_is_fte_times_salary(con):
    fr = one(con, "SELECT SUM(amount_local) FROM budget.driver_budget WHERE company_code='FR01' AND account='641000'")
    us = one(con, "SELECT SUM(amount_local) FROM budget.driver_budget WHERE company_code='US01' AND account='641000'")
    assert fr == pytest.approx(72 * 42000, abs=1)
    assert us == pytest.approx(41 * 62000, abs=1)
    social = one(con, "SELECT SUM(amount_local) FROM budget.driver_budget WHERE company_code='FR01' AND account='645000'")
    assert social == pytest.approx(fr * 0.45, abs=1)


def test_french_13th_month_paid_in_december(con):
    dec, jan = con.execute("""SELECT SUM(amount_local) FILTER (WHERE period = 12), SUM(amount_local) FILTER (WHERE period = 1)
                              FROM budget.driver_budget WHERE company_code = 'FR01' AND account = '641000'""").fetchone()
    assert dec == pytest.approx(2 * jan)


def test_activity_allocation_nets_to_zero(con):
    for company in ("FR01", "US01"):
        total = one(con, f"""SELECT SUM(amount_local) FROM budget.driver_budget
                             WHERE company_code = '{company}' AND account = '943000'""")
        assert total == pytest.approx(0, abs=1)


def test_material_cost_uses_step2_quantities_and_price_increase(con):
    kg, cost = con.execute("""SELECT SUM(quantity), SUM(amount_local) FROM budget.driver_budget
                              WHERE company_code = 'FR01' AND account = '601000' AND material = 'RM-TI64-BAR'""").fetchone()
    need = one(con, "SELECT SUM(quantity) FROM budget.material_requirements WHERE plant='FR10' AND material='RM-TI64-BAR'")
    assert kg == pytest.approx(need)
    assert cost == pytest.approx(need * 38.0 * 1.03, rel=1e-6)


def test_revenue_is_negative_and_matches_volumes(con):
    qty, amount = con.execute("""SELECT -SUM(quantity), SUM(amount_local) FROM budget.driver_budget
                                 WHERE account = '701000' AND material = 'HX-1002'""").fetchone()
    assert qty == one(con, "SELECT SUM(quantity) FROM drivers.sales_volume WHERE material = 'HX-1002'")
    assert amount < 0


def test_one_off_overhaul_not_copied_to_2027(con):
    oct_ = one(con, """SELECT amount_local FROM budget.driver_budget
                       WHERE cost_center = '420100' AND account = '615200' AND period = 10""")
    assert oct_ < 30000                                  # the 85,000 spindle overhaul stays in 2026
    months = one(con, "SELECT COUNT(*) FROM budget.driver_budget WHERE cost_center = '420100' AND account = '615200'")
    assert months == 12                                  # months flagged in Phase 2 are filled


def test_usd_converted_at_budget_rate(con):
    local, eur = con.execute("""SELECT SUM(amount_local), SUM(amount_eur) FROM budget.driver_budget
                                WHERE company_code = 'US01' AND account = '641000'""").fetchone()
    assert eur == pytest.approx(local / 1.15, abs=1)


def test_every_cost_center_has_a_budget(con):
    """Each of the 19 cost centers needs lines, or its Excel template (step 4) would be empty."""
    assert one(con, """SELECT COUNT(*) FROM reporting.dim_cost_center
                       WHERE cost_center NOT IN (SELECT cost_center FROM budget.driver_budget
                                                 WHERE cost_center IS NOT NULL)""") == 0


def test_version_known_and_company_profitable(con):
    assert one(con, f"SELECT COUNT(*) FROM reporting.dim_version WHERE version = '{VERSION}'") == 1
    for company in ("FR01", "US01"):
        result = one(con, f"SELECT SUM(amount_eur) FROM budget.driver_budget WHERE company_code = '{company}'")
        assert result < 0                                # negative = profit (revenue is a credit)
