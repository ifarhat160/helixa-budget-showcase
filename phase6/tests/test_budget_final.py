"""Step 1: the final 2027 budget (V1 + challenge outcome) and its standards."""
import duckdb
import pandas as pd
import pytest

from helixa_variance.budget_final import (DRV, FINAL, V1, V2, apply_challenge, build_final_budget,
                                          build_standards)


def _read(db, sql):
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(sql).df()
    finally:
        con.close()


@pytest.fixture
def built(budget_db):
    casc, log = build_final_budget(db_path=budget_db)
    return budget_db, casc, log


def test_cascade_matches_phase5_after_challenge(built):
    db, casc, _ = built
    result = dict(zip(casc.version, casc.result_k_eur))
    assert list(casc.version) == [DRV, V1, V2, FINAL]
    assert result[FINAL] == result[V2]
    # Phase 5 report: after challenge = V1 + savings of the challenged lines
    f = _read(db, "SELECT proposed_saving, currency FROM budget.challenge_findings WHERE verdict = 'challenge'")
    fx = _read(db, "SELECT value FROM drivers.parameters WHERE driver = 'budget_rate_EURUSD_2027'").value[0]
    saving = (f.proposed_saving / f.currency.map({"EUR": 1.0, "USD": fx})).sum() / 1000
    assert result[V2] == pytest.approx(result[V1] + saving, abs=0.2)
    assert result[V1] < result[V2] <= result[DRV] + 0.1


def test_only_challenged_lines_change(built):
    db, _, log = built
    diff = _read(db, f"""
        SELECT cost_center, account, ROUND(SUM(CASE WHEN version = '{V1}' THEN amount_local ELSE -amount_local END), 2) d
        FROM (SELECT version, cost_center, account, amount_local FROM budget.budget_v1
              UNION ALL SELECT version, cost_center, account, amount_local FROM budget.budget_v2)
        GROUP BY 1, 2 HAVING ABS(d) > 0.01""")
    changed = set(diff.cost_center + "-" + diff.account)
    challenged = {line.rsplit("-", 1)[0] for line in log.line_id}
    assert changed == challenged
    assert len(log) == 12


def test_accepted_lines_keep_the_manager_amount(built):
    db, _, _ = built
    accepted = _read(db, "SELECT cost_center, account, total_v1 FROM budget.challenge_findings WHERE verdict='accept'")
    v2 = _read(db, "SELECT cost_center, account, SUM(amount_local) a FROM budget.budget_v2 GROUP BY 1, 2")
    m = accepted.merge(v2, on=["cost_center", "account"])
    assert len(m) == len(accepted)
    # a 'new' accepted line may share its account with DRV lines, so V2 >= the manager's amount
    assert (m.a + 0.01 >= m.total_v1).all()


def test_apply_challenge_three_cases():
    base = dict(version=V1, company_code="FR01", fiscal_year=2027, material=None, plant="FR10",
                local_currency="EUR", quantity=None, unit=None)
    v1 = pd.DataFrame([dict(base, period_key=202700 + p, period=p, account=acc, cost_center=cc,
                            amount_local=amt, amount_eur=amt, line_type=kind, driver="x", source="manager")
                       for p in (1, 2)
                       for cc, acc, amt, kind in (("A", "615200", 100.0, "n1"), ("B", "622600", 50.0, "new"),
                                                  ("C", "626000", 80.0, "n1"))])
    drv = pd.DataFrame([dict(base, version=DRV, period_key=202700 + p, period=p, account="615200",
                             cost_center="A", amount_local=70.0, amount_eur=70.0, line_type="n1", driver="d")
                        for p in (1, 2)])
    findings = pd.DataFrame([
        dict(line_id="A-615200-n1", cost_center="A", account="615200", line_kind="n1", verdict="challenge",
             total_drv=140.0, total_v1=200.0, accepted_amount=140.0, currency="EUR"),
        dict(line_id="B-622600-new", cost_center="B", account="622600", line_kind="new", verdict="challenge",
             total_drv=0.0, total_v1=100.0, accepted_amount=0.0, currency="EUR"),
        dict(line_id="C-626000-n1", cost_center="C", account="626000", line_kind="n1", verdict="challenge",
             total_drv=120.0, total_v1=160.0, accepted_amount=128.0, currency="EUR"),
    ])
    v2, log = apply_challenge(v1, drv, findings)
    totals = v2.groupby("cost_center").amount_local.sum()
    assert totals["A"] == 140.0                     # DRV months restored
    assert "B" not in totals                        # removed
    assert totals["C"] == pytest.approx(128.0)      # scaled x 0.8
    assert list(log.action) == ["DRV restored", "line removed", "scaled x 0.800"]
    assert (v2.version == V2).all()


def test_standards_are_quantity_times_price(built):
    db, _, _ = built
    s = _read(db, "SELECT * FROM budget.final_standards")
    assert set(s.kind) == {"sales units", "raw material", "consumables", "energy", "subcontracting",
                           "headcount", "machine hours"}
    assert (s.quantity > 0).all()
    assert (s.amount_local - s.quantity * s.unit_price_local).abs().max() < 1.0
    hours = s[s.kind == "machine hours"]
    assert hours.work_center.notna().all() and hours.cost_center.notna().all()
    # machine hours in the standards = machine hours of the production plan
    plan = _read(db, "SELECT SUM(hours) h FROM budget.machine_hours").h[0]
    assert hours.quantity.sum() == pytest.approx(plan, rel=1e-6)
    # sales units = demand of the finished products
    demand = _read(db, "SELECT SUM(quantity) q FROM budget.driver_budget WHERE account = '701000'").q[0]
    assert s[s.kind == "sales units"].quantity.sum() == pytest.approx(-demand)


def test_fact_budget_gets_the_2027_versions_once(built):
    db, _, _ = built
    build_final_budget(db_path=db)                  # twice: no duplicates
    counts = _read(db, "SELECT version, COUNT(*) n FROM reporting.fact_budget GROUP BY 1")
    n = dict(zip(counts.version, counts.n))
    assert n[FINAL] == len(_read(db, "SELECT * FROM budget.budget_final"))
    assert n[V1] == len(_read(db, "SELECT * FROM budget.budget_v1"))
    assert "BUD2026" in n


def test_build_standards_flips_credit_and_revenue_signs():
    rows = pd.DataFrame([
        dict(company_code="FR01", period_key=202701, period=1, account="943000", cost_center="410100",
             material=None, unit="H", local_currency="EUR", quantity=-10.0, amount_local=-1500.0,
             amount_eur=-1500.0, driver="10.0 h FR-5AX x 150.00 (credit)"),
        dict(company_code="FR01", period_key=202701, period=1, account="943000", cost_center=None,
             material="HX-1001", unit="H", local_currency="EUR", quantity=10.0, amount_local=1500.0,
             amount_eur=1500.0, driver="debit"),
        dict(company_code="FR01", period_key=202701, period=1, account="701000", cost_center=None,
             material="HX-1001", unit="EA", local_currency="EUR", quantity=-5.0, amount_local=-5000.0,
             amount_eur=-5000.0, driver="5 parts x 1,000"),
    ])
    s = build_standards(rows).set_index("kind")
    assert s.loc["machine hours", "quantity"] == 10.0
    assert s.loc["machine hours", "work_center"] == "FR-5AX"
    assert s.loc["machine hours", "unit_price_local"] == 150.0
    assert s.loc["sales units", "unit_price_local"] == 1000.0
