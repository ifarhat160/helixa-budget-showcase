"""Step 3: the variance engine. Why is the 2027 actual different from the FINAL budget?

    python -m helixa_variance.variance

For every month, company, account (and cost center / product / material), the gap
"actual result - budget result" is split into causes. Every amount is the EFFECT ON
THE RESULT in EUR: + = favourable (more profit than budgeted), - = unfavourable.

    Revenue (701000), per product
        revenue_volume  (actual total units x budget mix - budget units) x budget price
        revenue_mix     (actual units - actual total units x budget mix) x budget price
        sales_price     (actual price - budget price) x actual units
    Variable costs: the budget allowed a cost for the BUDGET volume. If we produce less,
    the "flexed" budget (= budget standards x actual output) is lower: that part is volume.
        cost_volume     budget standard cost x (actual output - budget output)
        material_yield  extra material / hours because more parts were scrapped than the
                        budget's 3 % (kg or hours for the scrapped parts above 3 %)
        material_usage  more / less kg consumed than the bill of materials says (raw material),
                        more / fewer tools, chemicals, kWh per machine hour (consumables, energy)
        efficiency      actual machine hours - standard hours for the parts made, at the
                        budget cost per hour (tools + energy only: see machine_efficiency below)
        material_price  (actual price - budget price) x actual quantity bought
        stock_timing    raw material bought but not used yet (or the reverse): SAP values the
                        stock at the old standard price, the budget at the 2027 price
    Payroll (641000 + 645000), per cost center
        headcount       (actual FTE - budget FTE) x budget cost per FTE (salary + social charges)
        labour_rate     the rest: actual cost per FTE above / below budget
    Other costs and revenues (rent, maintenance, IT, fees, depreciation, services, FX gains)
        spending        actual - budget, line by line
    US01 only
        fx              the actual result at the actual monthly rate - at the budget rate 1.15
                        (every other effect above is converted at the budget rate)

The pieces add up EXACTLY to the gap (table variance.reconciliation, and a test).

Machine hours have a second, operational view: variance.machine_efficiency shows,
per work center, hours lost or won vs standard, valued at the 2027 activity rate.
That value is NOT in the P&L bridge: the activity allocation (943000) nets to zero in
the company result. It tells how much machine capacity was used up, not cash spent.

Writes schema variance in ../phase2/helixa.duckdb:
    variance.variance_detail      one row per month x company x account x object x variance type
    variance.reconciliation       budget, actual, sum of variances, difference (must be 0)
    variance.machine_efficiency   hours per work center: actual, standard, flexed budget, value
"""
import sys

import duckdb
import numpy as np
import pandas as pd

from helixa_variance.paths import DEFAULT_DB_PATH

from helixa_budget.drivers import BUDGET_YEAR, get_parameter  # noqa: E402  (Phase 3)

FINAL = f"BUD{BUDGET_YEAR}_FINAL"
MATERIAL_ACCOUNTS = ("601000", "603100")
HOURS_ACCOUNTS = ("602100", "606100")       # consumables and energy follow the machine hours
PAYROLL_ACCOUNTS = ("641000", "645000")
INTERNAL_PREFIX = "9"                       # 943000 activity, 944000 assessment: net 0 per company
VARIANCE_ORDER = ["revenue_volume", "revenue_mix", "sales_price", "cost_volume", "material_yield",
                  "material_usage", "efficiency", "material_price", "stock_timing", "headcount",
                  "labour_rate", "spending", "fx"]
KEYS = ["company_code", "period", "account", "cost_center", "object"]


# --------------------------------------------------------------------------- inputs
def load_inputs(con, last_month=None):
    """Everything the engine needs, as DataFrames. Months 1..last_month (default: last month with actuals)."""
    if last_month is None:
        last_month = con.execute(f"SELECT MAX(period) FROM reporting.fact_actuals "
                                 f"WHERE fiscal_year = {BUDGET_YEAR}").fetchone()[0]
        if last_month is None:
            raise RuntimeError(f"No {BUDGET_YEAR} actuals: run step 2 (the 2027 simulation and load) first.")
    y = BUDGET_YEAR
    d = {"last_month": int(last_month)}
    d["budget"] = con.execute(f"""
        SELECT company_code, period, account, cost_center, material, amount_local, amount_eur, quantity
        FROM budget.budget_final WHERE period <= {last_month}""").df()
    d["actual"] = con.execute(f"""
        SELECT company_code, period, account, cost_center, material, amount_local, amount_eur, quantity
        FROM reporting.fact_actuals
        WHERE fiscal_year = {y} AND period <= {last_month} AND dq_status = 'ok'""").df()
    d["production"] = con.execute(f"""
        SELECT p.period_key % 100 AS period, p.plant, p.material, p.operation, p.work_center, w.cost_center,
               p.production_order, p.good_quantity AS good, p.scrap_quantity AS scrap,
               p.actual_hours, r.standard_hours_per_unit AS std_per_unit
        FROM reporting.fact_production p
        JOIN reporting.dim_work_center w USING (work_center, plant)
        JOIN reporting.bridge_routing r USING (material, plant, operation)
        WHERE p.period_key BETWEEN {y}01 AND {y * 100 + last_month} AND p.dq_status = 'ok'""").df()
    d["issues"] = con.execute(f"""
        SELECT period_key % 100 AS period, plant, material, -SUM(quantity) AS quantity
        FROM reporting.fact_stock_movement
        WHERE movement_type = '261' AND period_key BETWEEN {y}01 AND {y * 100 + last_month}
          AND dq_status = 'ok'
        GROUP BY ALL""").df()
    d["bom"] = con.execute("SELECT parent_material, plant, component, quantity_per_unit FROM reporting.bridge_bom").df()
    d["standards"] = con.execute(f"SELECT * FROM budget.final_standards WHERE period <= {last_month}").df()
    d["std_price"] = con.execute("SELECT material, plant, standard_price FROM reporting.dim_material").df()
    d["work_centers"] = con.execute("""SELECT work_center, plant, cost_center, hourly_rate
                                       FROM reporting.dim_work_center""").df()
    d["plants"] = dict(con.execute("SELECT company_code, plant FROM reporting.dim_plant").fetchall())
    d["budget_fx"] = float(get_parameter(con, f"budget_rate_EURUSD_{BUDGET_YEAR}", "ALL"))
    d["scrap_rate"] = float(get_parameter(con, "scrap_rate", "ALL"))
    d["rate_increase"] = {c: float(get_parameter(con, f"hourly_rate_increase_{BUDGET_YEAR}", c))
                          for c in ("FR01", "US01")}
    return d


def _rows(df, variance_type, value_col="value"):
    """Keep the key columns + one variance type. value = effect on the result, local currency."""
    out = df[[c for c in KEYS if c in df.columns]].copy()
    for c in KEYS:
        if c not in out.columns:
            out[c] = None
    out["variance_type"] = variance_type
    out["amount_local"] = df[value_col].astype(float).values
    return out[KEYS + ["variance_type", "amount_local"]]


def _sum(df, keys, cols):
    return df.groupby(keys, dropna=False, as_index=False)[cols].sum()


# --------------------------------------------------------------------------- revenue
def revenue_variances(d):
    """701000 per product: volume (at budget mix), mix, price. Revenue is negative in the books."""
    b = d["budget"][d["budget"].account == "701000"]
    a = d["actual"][d["actual"].account == "701000"]
    b = _sum(b, ["company_code", "period", "material"], ["amount_local", "quantity"])
    a = _sum(a, ["company_code", "period", "material"], ["amount_local", "quantity"])
    m = b.merge(a, on=["company_code", "period", "material"], how="outer", suffixes=("_b", "_a")).fillna(
        {"amount_local_b": 0.0, "quantity_b": 0.0, "amount_local_a": 0.0, "quantity_a": 0.0})
    m["qb"], m["qa"] = -m.quantity_b, -m.quantity_a                   # units sold, positive
    m["rb"], m["ra"] = -m.amount_local_b, -m.amount_local_a           # revenue, positive
    m["pb"] = np.where(m.qb != 0, m.rb / m.qb.replace(0, np.nan), 0.0)
    tot = m.groupby(["company_code", "period"])[["qb", "qa"]].transform("sum")
    m["mix_b"] = np.where(tot.qb != 0, m.qb / tot.qb.replace(0, np.nan), 0.0)
    m["v_volume"] = (tot.qa * m.mix_b - m.qb) * m.pb
    m["v_mix"] = (m.qa - tot.qa * m.mix_b) * m.pb
    m["v_price"] = m.ra - m.qa * m.pb                                 # = remainder, so the 3 add up
    m["account"], m["cost_center"], m["object"] = "701000", None, m.material
    return pd.concat([_rows(m, "revenue_volume", "v_volume"), _rows(m, "revenue_mix", "v_mix"),
                      _rows(m, "sales_price", "v_price")])


# --------------------------------------------------------------------------- raw material
def output_by_month(d):
    """Parts made per company, month and product: good and scrap (first operation of each order)."""
    p = d["production"]
    first = p.sort_values("operation").drop_duplicates("production_order")
    out = _sum(first, ["period", "plant", "material"], ["good", "scrap"])
    company = {plant: c for c, plant in d["plants"].items()}
    out["company_code"] = out.plant.map(company)
    return out


def material_variances(d):
    """601000 purchases + 603100 stock change, per company, month and raw material."""
    out = output_by_month(d)
    s = d["scrap_rate"]
    need = out.merge(d["bom"], left_on=["material", "plant"], right_on=["parent_material", "plant"])
    need["flex_qty"] = need.good * (1 + s) * need.quantity_per_unit           # budget allowance, actual output
    need["std_qty"] = (need.good + need.scrap) * need.quantity_per_unit        # allowance for parts started
    need = _sum(need.rename(columns={"component": "object"}),
                ["company_code", "period", "plant", "object"], ["flex_qty", "std_qty"])

    std = d["standards"][d["standards"].kind == "raw material"]
    bud = _sum(std.rename(columns={"material": "object"}), ["company_code", "period", "cost_center", "object"],
               ["quantity", "amount_local"]).rename(columns={"quantity": "qty_b", "amount_local": "cost_b"})
    price_b = std.groupby(["company_code", "material"]).apply(
        lambda g: g.amount_local.sum() / g.quantity.sum(), include_groups=False).rename("pb").reset_index()
    price_b = price_b.rename(columns={"material": "object"})

    a = d["actual"]
    buy = a[a.account == "601000"]
    buy = _sum(buy.rename(columns={"material": "object"}), ["company_code", "period", "cost_center", "object"],
               ["quantity", "amount_local"]).rename(columns={"quantity": "qty_p", "amount_local": "cost_p"})
    stock = a[a.account == "603100"]
    stock = _sum(stock.rename(columns={"material": "object"}), ["company_code", "period", "cost_center", "object"],
                 ["amount_local"]).rename(columns={"amount_local": "cost_s"})

    keys = ["company_code", "period", "cost_center", "object"]
    m = bud.merge(buy, on=keys, how="outer").merge(stock, on=keys, how="outer")
    m["plant"] = m.company_code.map(d["plants"])
    issues = d["issues"].rename(columns={"material": "object", "quantity": "qty_c"})
    m = m.merge(issues, on=["period", "plant", "object"], how="left").merge(
        need, on=["company_code", "period", "plant", "object"], how="left")
    m = m.merge(price_b, on=["company_code", "object"], how="left")
    if m.pb.isna().any():                                   # bought but never budgeted: standard x 1.03
        sp = d["std_price"].rename(columns={"material": "object"})
        m = m.merge(sp, on=["object", "plant"], how="left")
        m["pb"] = m.pb.fillna(m.standard_price * 1.03)
    m = m.fillna({c: 0.0 for c in ["qty_b", "cost_b", "qty_p", "cost_p", "cost_s", "qty_c", "flex_qty", "std_qty"]})
    # cost effects (actual - budget); the result effect is the opposite sign
    m["c_volume"] = (m.flex_qty - m.qty_b) * m.pb
    m["c_yield"] = (m.std_qty - m.flex_qty) * m.pb
    m["c_usage"] = (m.qty_c - m.std_qty) * m.pb
    m["c_price"] = m.cost_p - m.qty_p * m.pb
    m["c_stock"] = (m.cost_p + m.cost_s - m.cost_b) - (m.c_volume + m.c_yield + m.c_usage + m.c_price)
    m["account"] = "601000"
    rows = []
    for col, vt in (("c_volume", "cost_volume"), ("c_yield", "material_yield"), ("c_usage", "material_usage"),
                    ("c_price", "material_price"), ("c_stock", "stock_timing")):
        m["value"] = -m[col]
        rows.append(_rows(m, vt))
    # the 603100 actual lines are part of the 601000 analysis above: one combined account
    return pd.concat(rows)


# --------------------------------------------------------------------------- hours-driven costs
def hours_by_cost_center(d):
    """Machine hours per company, month, cost center: actual, standard (parts made), flexed (good x 1.03)."""
    p = d["production"].copy()
    s = d["scrap_rate"]
    p["std_hours"] = (p.good + p.scrap) * p.std_per_unit
    p["flex_hours"] = p.good * (1 + s) * p.std_per_unit
    company = {plant: c for c, plant in d["plants"].items()}
    p["company_code"] = p.plant.map(company)
    h = _sum(p, ["company_code", "period", "cost_center"], ["actual_hours", "std_hours", "flex_hours"])
    mh = d["standards"][d["standards"].kind == "machine hours"]
    hb = _sum(mh, ["company_code", "period", "cost_center"], ["quantity"]).rename(columns={"quantity": "budget_hours"})
    return hb.merge(h, on=["company_code", "period", "cost_center"], how="outer").fillna(0.0)


def hours_cost_variances(d):
    """602100 consumables and 606100 energy, per cost center: volume, yield, efficiency, usage, price."""
    hours = hours_by_cost_center(d)
    b = d["budget"][d["budget"].account.isin(HOURS_ACCOUNTS)]
    a = d["actual"][d["actual"].account.isin(HOURS_ACCOUNTS)]
    keys = ["company_code", "period", "account", "cost_center"]
    b = _sum(b, keys, ["amount_local", "quantity"]).rename(columns={"amount_local": "cost_b", "quantity": "qty_b"})
    a = _sum(a, keys, ["amount_local", "quantity"]).rename(columns={"amount_local": "cost_a", "quantity": "qty_a"})
    m = b.merge(a, on=keys, how="outer").merge(hours, on=["company_code", "period", "cost_center"], how="left")
    m = m.fillna({c: 0.0 for c in ["cost_b", "qty_b", "cost_a", "qty_a", "budget_hours", "actual_hours",
                                   "std_hours", "flex_hours"]})
    # budget per hour (cost and quantity) and budget unit price, per cost center and account (whole period)
    tot = m.groupby(["company_code", "account", "cost_center"])[["cost_b", "qty_b", "budget_hours"]].transform("sum")
    m["cost_per_h"] = np.where(tot.budget_hours > 0, tot.cost_b / tot.budget_hours.replace(0, np.nan), 0.0)
    m["qty_per_h"] = np.where(tot.budget_hours > 0, tot.qty_b / tot.budget_hours.replace(0, np.nan), 0.0)
    m["pb"] = np.where(tot.qty_b > 0, tot.cost_b / tot.qty_b.replace(0, np.nan), 0.0)
    m["c_volume"] = (m.flex_hours - m.budget_hours) * m.cost_per_h
    m["c_yield"] = (m.std_hours - m.flex_hours) * m.cost_per_h
    m["c_eff"] = (m.actual_hours - m.std_hours) * m.cost_per_h
    m["c_price"] = m.cost_a - m.qty_a * m.pb
    m["c_usage"] = (m.cost_a - m.cost_b) - (m.c_volume + m.c_yield + m.c_eff + m.c_price)
    m["object"] = None
    rows = []
    for col, vt in (("c_volume", "cost_volume"), ("c_yield", "material_yield"), ("c_eff", "efficiency"),
                    ("c_usage", "material_usage"), ("c_price", "material_price")):
        m["value"] = -m[col]
        rows.append(_rows(m, vt))
    return pd.concat(rows)


def subcontracting_variances(d):
    """611000 heat treatment / NDT per part sold: volume, price. Lines without quantity: spending."""
    keys = ["company_code", "period", "account", "cost_center", "material"]
    b = d["budget"][d["budget"].account == "611000"]
    a = d["actual"][d["actual"].account == "611000"]
    b = _sum(b, keys, ["amount_local", "quantity"]).rename(columns={"amount_local": "cost_b", "quantity": "qty_b"})
    a = _sum(a, keys, ["amount_local", "quantity"]).rename(columns={"amount_local": "cost_a", "quantity": "qty_a"})
    m = b.merge(a, on=keys, how="outer").fillna({"cost_b": 0.0, "qty_b": 0.0, "cost_a": 0.0, "qty_a": 0.0})
    per_part = m.groupby(["company_code", "material"])[["cost_b", "qty_b"]].transform("sum")
    m["pb"] = np.where(per_part.qty_b > 0, per_part.cost_b / per_part.qty_b.replace(0, np.nan), np.nan)
    has_driver = m.pb.notna() & m.material.notna()
    m["c_volume"] = np.where(has_driver, (m.qty_a - m.qty_b) * m.pb.fillna(0), 0.0)
    m["c_price"] = np.where(has_driver, m.cost_a - m.qty_a * m.pb.fillna(0), 0.0)
    m["c_spend"] = (m.cost_a - m.cost_b) - m.c_volume - m.c_price  # manager lines without quantity
    m["object"] = m.material
    rows = []
    for col, vt in (("c_volume", "cost_volume"), ("c_price", "material_price"), ("c_spend", "spending")):
        m["value"] = -m[col]
        rows.append(_rows(m, vt))
    return pd.concat(rows)


# --------------------------------------------------------------------------- payroll
def payroll_variances(d):
    """641000 + 645000 per cost center: headcount at the budget cost per FTE, then rate."""
    keys = ["company_code", "period", "cost_center"]
    b, a = d["budget"], d["actual"]
    bs = _sum(b[b.account == "641000"], keys, ["amount_local", "quantity"]).rename(
        columns={"amount_local": "sal_b", "quantity": "fte_b"})
    bc = _sum(b[b.account.isin(PAYROLL_ACCOUNTS)], keys, ["amount_local"]).rename(columns={"amount_local": "cost_b"})
    aq = _sum(a[a.account == "641000"], keys, ["quantity"]).rename(columns={"quantity": "fte_a"})
    ac = _sum(a[a.account.isin(PAYROLL_ACCOUNTS)], keys, ["amount_local"]).rename(columns={"amount_local": "cost_a"})
    m = bs.merge(bc, on=keys, how="outer").merge(aq, on=keys, how="outer").merge(ac, on=keys, how="outer")
    m = m.fillna({"sal_b": 0.0, "fte_b": 0.0, "cost_b": 0.0, "fte_a": 0.0, "cost_a": 0.0})
    m["cost_per_fte"] = np.where(m.fte_b > 0, m.cost_b / m.fte_b.replace(0, np.nan), 0.0)
    m["c_head"] = (m.fte_a - m.fte_b) * m.cost_per_fte
    m["c_rate"] = (m.cost_a - m.cost_b) - m.c_head
    m["account"], m["object"] = "641000", None
    rows = []
    for col, vt in (("c_head", "headcount"), ("c_rate", "labour_rate")):
        m["value"] = -m[col]
        rows.append(_rows(m, vt))
    return pd.concat(rows)


# --------------------------------------------------------------------------- everything else
def spending_variances(d):
    """Every other account (no driver): actual - budget per cost center. Revenue lines too (706000)."""
    done = {"701000", "611000", *MATERIAL_ACCOUNTS, *HOURS_ACCOUNTS, *PAYROLL_ACCOUNTS}
    keys = ["company_code", "period", "account", "cost_center"]
    b = d["budget"][~d["budget"].account.isin(done) & ~d["budget"].account.str.startswith(INTERNAL_PREFIX)]
    a = d["actual"][~d["actual"].account.isin(done) & ~d["actual"].account.str.startswith(INTERNAL_PREFIX)]
    m = _sum(b, keys, ["amount_local"]).merge(_sum(a, keys, ["amount_local"]), on=keys, how="outer",
                                              suffixes=("_b", "_a")).fillna({"amount_local_b": 0.0,
                                                                             "amount_local_a": 0.0})
    m["value"] = -(m.amount_local_a - m.amount_local_b)
    m["object"] = None
    return _rows(m, "spending")


def fx_variances(d):
    """US01: actual result in EUR at the monthly rate - the same result at the budget rate."""
    a = d["actual"][~d["actual"].account.str.startswith(INTERNAL_PREFIX)].copy()
    a["account"] = a.account.where(a.account != "603100", "601000")
    a["fx"] = -(a.amount_eur - a.amount_local / np.where(a.company_code == "US01", d["budget_fx"], 1.0))
    m = _sum(a, ["company_code", "period", "account"], ["fx"])
    m = m[m.company_code == "US01"]
    m["cost_center"], m["object"] = None, None
    rows = _rows(m, "fx", "fx")
    rows["amount_eur"] = rows.amount_local      # already in EUR
    rows["amount_local"] = 0.0
    return rows


# --------------------------------------------------------------------------- assembly
def build_variances(d):
    """Pure function: inputs -> (variance_detail, reconciliation). Amounts = effect on the result."""
    local = pd.concat([revenue_variances(d), material_variances(d), hours_cost_variances(d),
                       subcontracting_variances(d), payroll_variances(d), spending_variances(d)],
                      ignore_index=True)
    rate = np.where(local.company_code == "US01", d["budget_fx"], 1.0)
    local["amount_eur"] = local.amount_local / rate
    detail = pd.concat([local, fx_variances(d)], ignore_index=True)
    detail = detail[detail.amount_eur.abs() > 0.005]
    detail["fiscal_year"] = BUDGET_YEAR
    detail["period_key"] = BUDGET_YEAR * 100 + detail.period
    detail["sort"] = detail.variance_type.map({v: i for i, v in enumerate(VARIANCE_ORDER)})
    detail = detail.sort_values(["company_code", "period", "sort", "account", "cost_center", "object"],
                                na_position="first").drop(columns="sort")
    detail[["amount_local", "amount_eur"]] = detail[["amount_local", "amount_eur"]].round(2)
    return detail.reset_index(drop=True), reconcile(d, detail)


def reconcile(d, detail):
    """Per company and month: budget result, actual result, sum of the variances, difference."""
    def result(df):
        df = df[~df.account.str.startswith(INTERNAL_PREFIX)]
        return -df.groupby(["company_code", "period"]).amount_eur.sum()

    r = pd.DataFrame({"budget_result_eur": result(d["budget"]), "actual_result_eur": result(d["actual"])}).fillna(0.0)
    r["variance_eur"] = detail.groupby(["company_code", "period"]).amount_eur.sum()
    r = r.fillna(0.0).reset_index()
    r["gap_eur"] = r.actual_result_eur - r.budget_result_eur
    r["difference_eur"] = (r.gap_eur - r.variance_eur).round(2)
    return r.round(2)


def machine_efficiency(d):
    """Operational view: hours per work center vs standard, valued at the 2027 activity rate (not in P&L)."""
    p = d["production"].copy()
    s = d["scrap_rate"]
    p["std_hours"] = (p.good + p.scrap) * p.std_per_unit
    p["flex_hours"] = p.good * (1 + s) * p.std_per_unit
    company = {plant: c for c, plant in d["plants"].items()}
    p["company_code"] = p.plant.map(company)
    h = _sum(p, ["company_code", "period", "work_center", "cost_center"], ["actual_hours", "std_hours", "flex_hours"])
    wc = d["work_centers"].copy()
    wc["company_code"] = wc.plant.map(company)
    wc["rate_2027"] = (wc.hourly_rate * (1 + wc.company_code.map(d["rate_increase"]))).round(2)
    h = h.merge(wc[["work_center", "rate_2027"]], on="work_center")
    rate = np.where(h.company_code == "US01", d["budget_fx"], 1.0)
    h["efficiency_hours"] = h.std_hours - h.actual_hours                   # + = faster than standard
    h["yield_hours"] = h.flex_hours - h.std_hours                          # - = hours spent on extra scrap
    h["efficiency_value_eur"] = (h.efficiency_hours * h.rate_2027 / rate).round(2)
    h["yield_value_eur"] = (h.yield_hours * h.rate_2027 / rate).round(2)
    h["efficiency_pct"] = (100 * h.efficiency_hours / h.std_hours.replace(0, np.nan)).round(1)
    return h.sort_values(["company_code", "work_center", "period"]).reset_index(drop=True)


def run_variance(db_path=DEFAULT_DB_PATH, last_month=None):
    """Compute and write the variance tables. Returns (detail, reconciliation, machine_efficiency)."""
    con = duckdb.connect(str(db_path))
    try:
        d = load_inputs(con, last_month)
        detail, recon = build_variances(d)
        eff = machine_efficiency(d)
        con.execute("CREATE SCHEMA IF NOT EXISTS variance")
        con.execute("CREATE OR REPLACE TABLE variance.variance_detail AS SELECT * FROM detail")
        con.execute("CREATE OR REPLACE TABLE variance.reconciliation AS SELECT * FROM recon")
        con.execute("CREATE OR REPLACE TABLE variance.machine_efficiency AS SELECT * FROM eff")
    finally:
        con.close()
    return detail, recon, eff


def summary_by_type(detail):
    """Variance per company and type, year to date, k EUR (+ = favourable)."""
    t = detail.pivot_table(index="variance_type", columns="company_code", values="amount_eur", aggfunc="sum",
                           fill_value=0.0)
    t = t.reindex([v for v in VARIANCE_ORDER if v in t.index])
    t["total"] = t.sum(axis=1)
    return (t / 1000).round(1)


if __name__ == "__main__":
    if not DEFAULT_DB_PATH.exists():
        print(f"Database not found: {DEFAULT_DB_PATH}. Run Phases 2 to 5 and steps 1-2 first.")
        sys.exit(1)
    try:
        detail, recon, eff = run_variance()
    except RuntimeError as problem:
        print(problem)
        sys.exit(1)
    pd.set_option("display.width", 160)
    last = int(detail.period.max())
    ytd = recon.groupby("company_code")[["budget_result_eur", "actual_result_eur", "gap_eur", "variance_eur",
                                         "difference_eur"]].sum()
    print(f"Result January-{last:02d} {BUDGET_YEAR}, EUR (FINAL budget vs actual):")
    print(ytd.round(0).to_string())
    print(f"\nVariances by cause, year to date, k EUR (+ = favourable, - = unfavourable):")
    print(summary_by_type(detail).to_string())
    top = (detail.groupby(["company_code", "variance_type", "account", "cost_center", "object"], dropna=False)
           .amount_eur.sum().reset_index())
    top = top.reindex(top.amount_eur.abs().sort_values(ascending=False).index).head(12)
    print("\nThe 12 biggest single variances, year to date, EUR:")
    print(top.round(0).to_string(index=False))
    e = eff.groupby(["company_code", "work_center"])[["actual_hours", "std_hours", "efficiency_hours",
                                                      "efficiency_value_eur"]].sum()
    e["efficiency_pct"] = (100 * e.efficiency_hours / e.std_hours).round(1)
    print("\nMachine efficiency (operational view, not in the result), year to date:")
    print(e.round(0).to_string())
    print(f"\nWritten: variance.variance_detail ({len(detail)} rows), variance.reconciliation,"
          " variance.machine_efficiency")
