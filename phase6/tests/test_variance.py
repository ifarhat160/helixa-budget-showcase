"""Step 3: the variance engine. The pieces must add up, and the planted stories must show."""
import duckdb
import pandas as pd
import pytest

from helixa_variance.variance import (VARIANCE_ORDER, payroll_variances, revenue_variances, run_variance,
                                      summary_by_type)


@pytest.fixture(scope="module")
def result(actuals_db_master, tmp_path_factory):
    import shutil
    db = tmp_path_factory.mktemp("variance") / "test.duckdb"
    shutil.copy(actuals_db_master, db)
    detail, recon, eff = run_variance(db_path=db)
    return db, detail, recon, eff


def test_variances_add_up_to_the_gap_every_month(result):
    _, detail, recon, _ = result
    assert len(recon) == 12                                     # 2 companies x 6 months
    assert recon.difference_eur.abs().max() < 1.0
    assert set(detail.variance_type) <= set(VARIANCE_ORDER)


def test_fx_only_for_us01_and_equals_the_rate_effect(result):
    db, detail, _, _ = result
    fx = detail[detail.variance_type == "fx"]
    assert set(fx.company_code) == {"US01"}
    con = duckdb.connect(str(db), read_only=True)
    expected = con.execute("""SELECT -SUM(amount_eur - amount_local / 1.15) FROM reporting.fact_actuals
                              WHERE fiscal_year = 2027 AND company_code = 'US01' AND account NOT LIKE '9%'""").fetchone()[0]
    con.close()
    assert fx.amount_eur.sum() == pytest.approx(expected, abs=1.0)


def test_planted_stories_are_visible(result):
    _, detail, _, eff = result
    def ytd(company, vtype, account, cost_center=None, obj=None):
        rows = detail[(detail.company_code == company) & (detail.variance_type == vtype)
                      & (detail.account == account)]
        if cost_center:
            rows = rows[rows.cost_center == cost_center]
        if obj:
            rows = rows[rows.object == obj]
        return rows.amount_eur.sum()

    # one-off maintenance in May on 420100
    may = detail[(detail.period == 5) & (detail.cost_center == "420100") & (detail.account == "615200")]
    assert may.amount_eur.sum() < -50000
    # temporary operators on 410100 = headcount, not rate
    assert ytd("FR01", "headcount", "641000", "410100") < -30000
    # price concession on HX-1002
    assert ytd("FR01", "sales_price", "701000", obj="HX-1002") < -40000
    # the US 5-axis machines are slow from April only
    us5 = eff[eff.work_center == "US-5AX"].set_index("period")
    assert (us5.loc[[4, 5, 6], "efficiency_pct"] < -8).all()
    assert (us5.loc[[1, 2, 3], "efficiency_pct"].abs() < 5).all()


def test_summary_table(result):
    _, detail, recon, _ = result
    t = summary_by_type(detail)
    assert list(t.columns) == ["FR01", "US01", "total"]
    assert t.total.sum() == pytest.approx(recon.gap_eur.sum() / 1000, abs=0.5)


def test_revenue_split_volume_mix_price():
    d = {"budget": pd.DataFrame([
            dict(company_code="FR01", period=1, account="701000", material="A", amount_local=-1000.0, quantity=-10.0),
            dict(company_code="FR01", period=1, account="701000", material="B", amount_local=-3000.0, quantity=-10.0)]),
         "actual": pd.DataFrame([
            dict(company_code="FR01", period=1, account="701000", material="A", amount_local=-1650.0, quantity=-15.0),
            dict(company_code="FR01", period=1, account="701000", material="B", amount_local=-1500.0, quantity=-5.0)])}
    v = revenue_variances(d).pivot_table(index="object", columns="variance_type", values="amount_local")
    # same total units (20): no volume effect; 5 more cheap A, 5 fewer expensive B: mix
    assert v.revenue_volume.abs().max() < 1e-9
    assert v.loc["A", "revenue_mix"] == 500.0 and v.loc["B", "revenue_mix"] == -1500.0
    assert v.loc["A", "sales_price"] == 150.0 and v.loc["B", "sales_price"] == 0.0
    assert v.values.sum() == pytest.approx(3150.0 - 4000.0)


def test_payroll_split_headcount_then_rate():
    row = dict(company_code="FR01", period=1, cost_center="410100", material=None)
    d = {"budget": pd.DataFrame([dict(row, account="641000", amount_local=10000.0, quantity=10.0),
                                 dict(row, account="645000", amount_local=4500.0, quantity=None)]),
         "actual": pd.DataFrame([dict(row, account="641000", amount_local=12240.0, quantity=12.0),
                                 dict(row, account="645000", amount_local=5508.0, quantity=None)])}
    v = payroll_variances(d).set_index("variance_type").amount_local
    assert v["headcount"] == pytest.approx(-2 * 1450.0)          # 2 FTE x 1,450 budget cost per FTE
    assert v["labour_rate"] == pytest.approx(-(17748.0 - 14500.0) + 2900.0)


def test_shorter_period_and_rerun(actuals_db):
    detail, recon, _ = run_variance(db_path=actuals_db, last_month=3)
    assert detail.period.max() == 3 and recon.difference_eur.abs().max() < 1.0
    run_variance(db_path=actuals_db)
    con = duckdb.connect(str(actuals_db), read_only=True)
    assert con.execute("SELECT MAX(period) FROM variance.variance_detail").fetchone()[0] == 6
    con.close()
