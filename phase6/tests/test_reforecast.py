"""Step 5: the 6+6 reforecast."""
import shutil
from types import SimpleNamespace

import duckdb
import pytest

from helixa_variance.reforecast import VERSION, forecast_line, run_reforecast


@pytest.fixture(scope="module")
def rf(actuals_db_master, tmp_path_factory):
    db = tmp_path_factory.mktemp("rf") / "test.duckdb"
    shutil.copy(actuals_db_master, db)
    summ, assumptions, effects = run_reforecast(db_path=db)
    return db, summ, assumptions, effects


def _q(db, sql):
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(sql).df()
    finally:
        con.close()


def test_six_actual_months_then_six_forecast_months(rf):
    db = rf[0]
    months = _q(db, "SELECT line_type, MIN(period) lo, MAX(period) hi FROM budget.reforecast GROUP BY 1").set_index("line_type")
    assert (months.loc["actual", "lo"], months.loc["actual", "hi"]) == (1, 6)
    assert (months.loc["forecast", "lo"], months.loc["forecast", "hi"]) == (7, 12)
    a = _q(db, "SELECT SUM(amount_eur) s FROM reporting.fact_actuals WHERE fiscal_year = 2027 AND dq_status = 'ok'").s[0]
    r = _q(db, "SELECT SUM(amount_eur) s FROM budget.reforecast WHERE line_type = 'actual'").s[0]
    assert r == pytest.approx(a, abs=1)


def test_lasting_changes_are_carried_and_noise_is_not(rf):
    a = rf[2]
    found = set(zip(a.driver, a.scope))
    for item in [("volume", "HX-1101"), ("selling price", "HX-1002"), ("scrap", "HX-1003"),
                 ("efficiency", "US-5AX"), ("material price", "RM-AL7050-PL"), ("headcount", "410100"),
                 ("labour rate", "FR01"), ("one-off", "420100-615200"), ("EUR/USD", "USD")]:
        assert item in found, item
    fr_volume = a[(a.driver == "volume") & (a.company_code == "FR01")]
    assert fr_volume.empty                                  # FR volumes are within 5 % of budget: noise


def test_one_off_is_not_repeated(rf):
    db = rf[0]
    h2 = _q(db, """SELECT version, SUM(amount_local) s FROM (
                     SELECT 'rf' AS version, amount_local FROM budget.reforecast
                     WHERE line_type = 'forecast' AND cost_center = '420100' AND account = '615200'
                     UNION ALL SELECT 'bud', amount_local FROM budget.budget_final
                     WHERE period > 6 AND cost_center = '420100' AND account = '615200') GROUP BY 1""").set_index("version").s
    assert h2["rf"] == pytest.approx(h2["bud"])


def test_effects_explain_the_h2_gap(rf):
    db, summ, _, effects = rf
    budget_h2 = _q(db, """SELECT company_code, -SUM(amount_eur) r FROM budget.budget_final
                          WHERE period > 6 AND account NOT LIKE '9%' GROUP BY 1""").set_index("company_code").r
    s = summ.set_index("company_code")
    for company in ("FR01", "US01"):
        gap = s.loc[company, "forecast_h2"] - budget_h2[company]
        assert effects[effects.company_code == company].effect_eur.sum() == pytest.approx(gap, abs=2)
    assert s.loc["GROUP", "landing_result"] == pytest.approx(s.loc["GROUP", "actual_h1"] + s.loc["GROUP", "forecast_h2"], abs=1)
    assert s.loc["GROUP", "landing_result"] < s.loc["GROUP", "budget_result"]


def test_rerun_and_power_bi_tables(rf):
    db = rf[0]
    n = _q(db, f"SELECT COUNT(*) n FROM reporting.fact_budget WHERE version = '{VERSION}'").n[0]
    run_reforecast(db_path=db)
    assert _q(db, f"SELECT COUNT(*) n FROM reporting.fact_budget WHERE version = '{VERSION}'").n[0] == n
    assert _q(db, f"SELECT COUNT(*) n FROM reporting.dim_version WHERE version = '{VERSION}'").n[0] == 1


def test_forecast_line_factors():
    f = dict(volume={"HX-1101": 0.8}, price={"HX-1101": 1.0}, material_price={("US01", "RM-AL7050-PL"): 1.08},
             headcount={"410100": 1.125}, rate={"FR01": 1.015}, spending={("490100", "613200"): 1.0})
    line = lambda **k: SimpleNamespace(**{**dict(company_code="US01", plant="US10", cost_center=None,  # noqa: E731
                                                material=None, line_type="driver"), **k})
    assert forecast_line(line(account="701000", material="HX-1101"), f, {}, {}) == {"volume": 0.8}
    m = forecast_line(line(account="601000", material="RM-AL7050-PL"), f, {("US10", "RM-AL7050-PL"): (0.85, 1.0)}, {})
    assert m == {"volume": 0.85, "material price": 1.08}
    p = forecast_line(line(company_code="FR01", account="641000", cost_center="410100"), f, {}, {})
    assert p == {"headcount": 1.125, "labour rate": 1.015}
    assert forecast_line(line(account="613200", cost_center="490100", line_type="n1"), f, {}, {}) == {}
