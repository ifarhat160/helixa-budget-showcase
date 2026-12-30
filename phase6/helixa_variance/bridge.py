"""Step 4a: the budget -> actual bridge (waterfall) and the top causes in plain words.

    python -m helixa_variance.bridge

Reads variance.variance_detail (step 3) and groups the 13 causes into the steps a
plant controller shows the management, for FR01, US01 and the GROUP (both, in EUR):

    Budget result
      + Sales volume & mix        revenue_volume + revenue_mix
      + Volume effect on costs    cost_volume (fewer parts made -> less material, energy, tools)
      + Sales price               sales_price
      + Material price            material_price
      + Material usage & scrap    material_usage + material_yield + stock_timing
      + Machine efficiency        efficiency (energy and tools only; hours: see machine_efficiency)
      + Headcount                 headcount
      + Labour rate               labour_rate
      + Other spending            spending
      + FX                        fx
    = Actual result

Volume and mix are read TOGETHER per product ("quantity effect"): with a unit-based mix,
a product that sells less also moves the mix of the others, so the two pieces of one
product only make sense added up.

Writes to ../phase2/helixa.duckdb:
    variance.bridge       company_code (FR01, US01, GROUP), step_order, step, amount_eur, cumulative_eur
    variance.top_causes   the biggest causes year to date, one sentence each, with the driver figures
"""
import sys

import duckdb
import pandas as pd

from helixa_variance.paths import DEFAULT_DB_PATH

from helixa_budget.drivers import BUDGET_YEAR  # noqa: E402  (Phase 3)

STEPS = [
    ("Sales volume & mix", ["revenue_volume", "revenue_mix"]),
    ("Volume effect on costs", ["cost_volume"]),
    ("Sales price", ["sales_price"]),
    ("Material price", ["material_price"]),
    ("Material usage & scrap", ["material_usage", "material_yield", "stock_timing"]),
    ("Machine efficiency", ["efficiency"]),
    ("Headcount", ["headcount"]),
    ("Labour rate", ["labour_rate"]),
    ("Other spending", ["spending"]),
    ("FX", ["fx"]),
]
STEP_OF = {vt: step for step, types in STEPS for vt in types}
TOP_N = 10
QUANTITY = "quantity (volume + mix)"


def build_bridge(detail, recon):
    """Pure function: variance_detail + reconciliation -> bridge rows (FR01, US01, GROUP)."""
    rows = []
    budget = recon.groupby("company_code").budget_result_eur.sum()
    actual = recon.groupby("company_code").actual_result_eur.sum()
    by_step = detail.assign(step=detail.variance_type.map(STEP_OF)).groupby(["company_code", "step"]).amount_eur.sum()
    for company in [*sorted(budget.index), "GROUP"]:
        pick = (lambda s: s.sum()) if company == "GROUP" else (lambda s: s.get(company, 0.0))
        start = pick(budget)
        rows.append((company, 0, "Budget result", start, start))
        running = start
        for i, (step, _) in enumerate(STEPS, start=1):
            if company == "GROUP":
                value = by_step.xs(step, level="step").sum() if step in by_step.index.get_level_values(1) else 0.0
            else:
                value = by_step.get((company, step), 0.0)
            running += value
            rows.append((company, i, step, value, running))
        rows.append((company, len(STEPS) + 1, "Actual result", pick(actual), pick(actual)))
    out = pd.DataFrame(rows, columns=["company_code", "step_order", "step", "amount_eur", "cumulative_eur"])
    out[["amount_eur", "cumulative_eur"]] = out[["amount_eur", "cumulative_eur"]].round(0)
    return out


def _cause_key(detail):
    """One line per cause: volume and mix of a product merged into one quantity effect."""
    d = detail.copy()
    d["cause"] = d.variance_type.where(~d.variance_type.isin(["revenue_volume", "revenue_mix"]), QUANTITY)
    d["cost_center"] = d.cost_center.fillna("")
    d["object"] = d.object.fillna("")
    return (d.groupby(["company_code", "cause", "account", "cost_center", "object"], as_index=False)
            .amount_eur.sum())


def _drivers(con, last_month):
    """Budget vs actual driver figures used in the sentences (units, prices, FTE)."""
    y = BUDGET_YEAR
    units = con.execute(f"""
        WITH b AS (SELECT material, -SUM(quantity) q, -SUM(amount_local) r FROM budget.budget_final
                   WHERE account = '701000' AND period <= {last_month} GROUP BY 1),
             a AS (SELECT material, -SUM(quantity) q, -SUM(amount_local) r FROM reporting.fact_actuals
                   WHERE account = '701000' AND fiscal_year = {y} AND period <= {last_month}
                     AND dq_status = 'ok' GROUP BY 1)
        SELECT material, b.q AS units_b, a.q AS units_a, b.r / b.q AS price_b, a.r / a.q AS price_a
        FROM b FULL JOIN a USING (material)""").df().set_index("material")
    material = con.execute(f"""
        WITH b AS (SELECT company_code, material, SUM(amount_local) / SUM(quantity) p FROM budget.budget_final
                   WHERE account = '601000' AND period <= {last_month} GROUP BY ALL),
             a AS (SELECT company_code, material, SUM(amount_local) / SUM(quantity) p FROM reporting.fact_actuals
                   WHERE account = '601000' AND fiscal_year = {y} AND period <= {last_month}
                     AND dq_status = 'ok' GROUP BY ALL)
        SELECT company_code, material, b.p AS price_b, a.p AS price_a FROM b JOIN a USING (company_code, material)
        """).df().set_index(["company_code", "material"])
    fte = con.execute(f"""
        WITH b AS (SELECT cost_center, AVG(q) q FROM (SELECT cost_center, period, SUM(quantity) q
                   FROM budget.budget_final WHERE account = '641000' AND period <= {last_month} GROUP BY ALL) GROUP BY 1),
             a AS (SELECT cost_center, AVG(q) q FROM (SELECT cost_center, period, SUM(quantity) q
                   FROM reporting.fact_actuals WHERE account = '641000' AND fiscal_year = {y}
                     AND period <= {last_month} AND dq_status = 'ok' GROUP BY ALL) GROUP BY 1)
        SELECT cost_center, b.q AS fte_b, a.q AS fte_a FROM b JOIN a USING (cost_center)""").df().set_index(
        "cost_center")
    names = dict(con.execute("SELECT DISTINCT material, material_name FROM reporting.dim_material").fetchall())
    names.update(con.execute("SELECT cost_center, cost_center_name FROM reporting.dim_cost_center").fetchall())
    accounts = dict(con.execute("SELECT account, account_name FROM reporting.dim_account").fetchall())
    return units, material, fte, names, accounts


def sentence(c, units, material, fte, names, accounts):
    """One plain sentence per cause."""
    obj, cc = c.object, c.cost_center
    who = f"{obj} {names.get(obj, '')}".strip() if obj else f"{cc} {names.get(cc, '')}".strip()
    acc = accounts.get(c.account, c.account)
    if c.cause == QUANTITY and obj in units.index:
        u = units.loc[obj]
        return (f"{who}: {u.units_a:,.0f} units sold vs {u.units_b:,.0f} budgeted "
                f"({100 * (u.units_a / u.units_b - 1):+.0f}%)")
    if c.cause == "sales_price" and obj in units.index:
        u = units.loc[obj]
        return f"{who}: average price {u.price_a:,.2f} vs {u.price_b:,.2f} budgeted ({100 * (u.price_a / u.price_b - 1):+.1f}%)"
    if c.cause == "material_price" and (c.company_code, obj) in material.index:
        m = material.loc[(c.company_code, obj)]
        return f"{who}: bought at {m.price_a:,.2f} vs {m.price_b:,.2f} budgeted ({100 * (m.price_a / m.price_b - 1):+.1f}%)"
    if c.cause == "headcount" and cc in fte.index:
        f = fte.loc[cc]
        return f"{who}: {f.fte_a:,.1f} FTE on average vs {f.fte_b:,.1f} budgeted"
    if c.cause == "fx":
        return f"{c.company_code} {acc}: converted at the actual EUR/USD rates instead of the budget rate"
    if c.cause == "spending":
        return f"{who}: {acc} {'above' if c.amount_eur < 0 else 'below'} budget"
    if c.cause == "cost_volume":
        return f"{who}: {acc}, budget allowance follows the parts actually made"
    return f"{who}: {c.cause.replace('_', ' ')} on {acc}"


def top_causes(con, detail, n=TOP_N):
    causes = _cause_key(detail)
    causes = causes.reindex(causes.amount_eur.abs().sort_values(ascending=False).index).head(n)
    units, material, fte, names, accounts = _drivers(con, int(detail.period.max()))
    causes["explanation"] = [sentence(c, units, material, fte, names, accounts) for c in causes.itertuples()]
    causes["rank"] = range(1, len(causes) + 1)
    causes["amount_eur"] = causes.amount_eur.round(0)
    return causes[["rank", "company_code", "cause", "account", "cost_center", "object", "amount_eur", "explanation"]]


def run_bridge(db_path=DEFAULT_DB_PATH, n=TOP_N):
    con = duckdb.connect(str(db_path))
    try:
        try:
            detail = con.execute("SELECT * FROM variance.variance_detail").df()
            recon = con.execute("SELECT * FROM variance.reconciliation").df()
        except duckdb.CatalogException:
            raise RuntimeError("variance.variance_detail not found: run step 3 (python -m helixa_variance.variance).")
        bridge = build_bridge(detail, recon)
        top = top_causes(con, detail, n)
        con.execute("CREATE OR REPLACE TABLE variance.bridge AS SELECT * FROM bridge")
        con.execute("CREATE OR REPLACE TABLE variance.top_causes AS SELECT * FROM top")
    finally:
        con.close()
    return bridge, top


if __name__ == "__main__":
    if not DEFAULT_DB_PATH.exists():
        print(f"Database not found: {DEFAULT_DB_PATH}.")
        sys.exit(1)
    try:
        bridge, top = run_bridge()
    except RuntimeError as problem:
        print(problem)
        sys.exit(1)
    pd.set_option("display.width", 160)
    pd.set_option("display.max_colwidth", 90)
    table = bridge.pivot(index=["step_order", "step"], columns="company_code", values="amount_eur") / 1000
    table = table[["FR01", "US01", "GROUP"]].round(1).droplevel(0)
    print("Budget -> actual result, year to date, k EUR (+ = favourable)")
    print(table.to_string())
    print(f"\nTop {len(top)} causes, year to date, EUR:")
    print(top[["rank", "company_code", "cause", "amount_eur", "explanation"]].to_string(index=False))
    print("\nWritten: variance.bridge, variance.top_causes")
