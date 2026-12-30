"""Step 5: the 6+6 reforecast (latest estimate): 6 months of actuals + 6 months of forecast.

    python -m helixa_variance.reforecast

Question: knowing January-June, where will 2027 land? The forecast for July-December
starts from the FINAL budget months and re-drives each line with what H1 taught us.
Rule of thumb of a controller: carry on what is LASTING, do not repeat what was a ONE-OFF,
and do not extrapolate noise (thresholds below).

    driver               measured on              applied to                       threshold
    sales volume         Q2 actual / budget units 701000, 611000, material, hours  5 %
    selling price        Q2 actual / budget price 701000                           1 %
    scrap rate           H1 scrap per product     material kg and machine hours    1 point
    machine efficiency   Q2 hours / standard      602100 tools, 606100 energy      3 %
    material price       Q2 bought / budget price 601000 (per material)            1 %
    headcount            June FTE / budget FTE    641000, 645000 (per cost center) 0.5 FTE
    labour rate          H1 cost per FTE / budget 641000, 645000 (per company)     0.5 %
    other spending       H1 actual / budget,      n1 and manager lines             10 %
                         WITHOUT the one-off months (> 2 x the budget month, same
                         rule as the Phase 3 N-1 normalisation): one-offs are not repeated
    EUR/USD              June closing rate        every US01 line                  -

Q2 (April-June) rather than H1: the most recent quarter shows the run rate (the HX-1002
price concession only started in March, the US-5AX slowdown in April).

Writes to ../phase2/helixa.duckdb:
    budget.reforecast               version RF2027_6P6: actual months 1-6 + forecast 7-12,
                                    same columns as budget.budget_final (+ basis)
    variance.reforecast_assumptions one row per driver change: budget value, latest value, factor, why
    variance.reforecast_effects     effect of each driver on the H2 result vs budget, per company (EUR)
    variance.reforecast_summary     per company and GROUP: budget, actual H1, forecast H2, landing
    reporting.fact_budget           + version RF2027_6P6 (for Power BI)
    reporting.dim_version           + RF2027_6P6
"""
import sys

import duckdb
import numpy as np
import pandas as pd

from helixa_variance.paths import DEFAULT_DB_PATH

from helixa_budget.drivers import BUDGET_YEAR, get_parameter  # noqa: E402  (Phase 3)

FINAL = f"BUD{BUDGET_YEAR}_FINAL"
CUTOFF = 6                                     # actuals up to June -> "6+6"
VERSION = f"RF{BUDGET_YEAR}_{CUTOFF}P{12 - CUTOFF}"
RUN_RATE_MONTHS = 3                            # Q2: the most recent quarter
VOLUME_THRESHOLD = 0.05
PRICE_THRESHOLD = 0.01
SCRAP_THRESHOLD = 0.01                         # 1 point of scrap rate
EFFICIENCY_THRESHOLD = 0.03
FTE_THRESHOLD = 0.5
RATE_THRESHOLD = 0.005
SPEND_THRESHOLD = 0.10
ONE_OFF_FACTOR = 2.0                           # a month > 2 x its budget month is a one-off
PARENT = {"HX-2001": "HX-1004"}                # sub-part follows its assembly
FACTOR_ORDER = ["volume", "scrap", "efficiency", "selling price", "material price", "headcount", "labour rate",
                "spending"]
FACT_BUDGET_COLUMNS = ["version", "company_code", "period_key", "fiscal_year", "period", "account",
                       "cost_center", "material", "plant", "amount_local", "local_currency",
                       "amount_eur", "quantity", "unit"]


def _ratio(a, b):
    return a / b if b else 1.0


def _keep(f, threshold):
    """1.0 when the change is below the threshold (noise, not a trend)."""
    return f if abs(f - 1) > threshold else 1.0


# --------------------------------------------------------------------------- drivers
def measure_drivers(con, cutoff=CUTOFF):
    """All the forecast factors + one assumption row per factor that differs from 1."""
    y = BUDGET_YEAR
    q_from = cutoff - RUN_RATE_MONTHS + 1
    assumptions = []

    def note(kind, company, scope, budget_value, latest_value, factor, basis):
        assumptions.append(dict(driver=kind, company_code=company, scope=scope, budget_value=budget_value,
                                latest_value=latest_value, factor=round(factor, 4), basis=basis))

    # sales volume and price per product, last quarter
    s = con.execute(f"""
        WITH b AS (SELECT company_code, material, -SUM(quantity) q, -SUM(amount_local) r FROM budget.budget_final
                   WHERE account = '701000' AND period BETWEEN {q_from} AND {cutoff} GROUP BY ALL),
             a AS (SELECT company_code, material, -SUM(quantity) q, -SUM(amount_local) r FROM reporting.fact_actuals
                   WHERE account = '701000' AND fiscal_year = {y} AND period BETWEEN {q_from} AND {cutoff}
                     AND dq_status = 'ok' GROUP BY ALL)
        SELECT company_code, material, b.q AS qb, a.q AS qa, b.r / b.q AS pb, a.r / a.q AS pa
        FROM b JOIN a USING (company_code, material)""").df()
    volume, price, company_of = {}, {}, {}
    for r in s.itertuples():
        company_of[r.material] = r.company_code
        volume[r.material] = _keep(_ratio(r.qa, r.qb), VOLUME_THRESHOLD)
        price[r.material] = _keep(_ratio(r.pa, r.pb), PRICE_THRESHOLD)
        if volume[r.material] != 1:
            note("volume", r.company_code, r.material, round(r.qb), round(r.qa), volume[r.material],
                 f"Q2 units sold {r.qa:,.0f} vs {r.qb:,.0f} budgeted: run rate kept for H2")
        if price[r.material] != 1:
            note("selling price", r.company_code, r.material, round(r.pb, 2), round(r.pa, 2), price[r.material],
                 f"Q2 average selling price {r.pa:,.2f} vs {r.pb:,.2f}: kept for H2")
    for child, parent in PARENT.items():
        volume[child] = volume.get(parent, 1.0)

    # scrap per product (H1, first operation of each order)
    scrap_rate = float(get_parameter(con, "scrap_rate", "ALL"))
    sc = con.execute(f"""
        WITH first_op AS (SELECT production_order, MIN(operation) op FROM reporting.fact_production
                          WHERE period_key BETWEEN {y}01 AND {y * 100 + cutoff} GROUP BY 1)
        SELECT material, SUM(scrap_quantity) / SUM(good_quantity) AS rate
        FROM reporting.fact_production JOIN first_op USING (production_order)
        WHERE operation = op AND dq_status = 'ok' GROUP BY 1""").df()
    scrap = {}
    for r in sc.itertuples():
        scrap[r.material] = (1 + r.rate) / (1 + scrap_rate) if abs(r.rate - scrap_rate) > SCRAP_THRESHOLD else 1.0
        if scrap[r.material] != 1:
            note("scrap", company_of.get(PARENT.get(r.material, r.material), ""), r.material, scrap_rate,
                 round(r.rate, 4), scrap[r.material],
                 f"H1 scrap {r.rate:.1%} vs {scrap_rate:.0%} in the budget: kept for H2")

    # machine efficiency per work center, last quarter
    ef = con.execute(f"""
        SELECT work_center, SUM(actual_hours) / SUM(standard_hours) AS ratio FROM reporting.fact_production
        WHERE period_key BETWEEN {y * 100 + q_from} AND {y * 100 + cutoff} AND dq_status = 'ok' GROUP BY 1""").df()
    wc_company = dict(con.execute("""SELECT w.work_center, p.company_code FROM reporting.dim_work_center w
                                     JOIN reporting.dim_plant p USING (plant)""").fetchall())
    efficiency = {}
    for r in ef.itertuples():
        efficiency[r.work_center] = _keep(r.ratio, EFFICIENCY_THRESHOLD)
        if efficiency[r.work_center] != 1:
            note("efficiency", wc_company.get(r.work_center, ""), r.work_center, 1.0, round(r.ratio, 4),
                 efficiency[r.work_center],
                 f"Q2 hours {r.ratio - 1:+.1%} vs standard: no recovery assumed in H2")

    # material purchase price, last quarter
    mp = con.execute(f"""
        WITH b AS (SELECT company_code, material, SUM(amount_local) / SUM(quantity) p FROM budget.budget_final
                   WHERE account = '601000' GROUP BY ALL),
             a AS (SELECT company_code, material, SUM(amount_local) / SUM(quantity) p FROM reporting.fact_actuals
                   WHERE account = '601000' AND fiscal_year = {y} AND period BETWEEN {q_from} AND {cutoff}
                     AND dq_status = 'ok' GROUP BY ALL)
        SELECT company_code, material, b.p AS pb, a.p AS pa FROM b JOIN a USING (company_code, material)""").df()
    material_price = {}
    for r in mp.itertuples():
        material_price[(r.company_code, r.material)] = _keep(_ratio(r.pa, r.pb), PRICE_THRESHOLD)
        if material_price[(r.company_code, r.material)] != 1:
            note("material price", r.company_code, r.material, round(r.pb, 2), round(r.pa, 2),
                 material_price[(r.company_code, r.material)],
                 f"Q2 purchase price {r.pa:,.2f} vs {r.pb:,.2f}: kept for H2")

    # headcount (June) and labour rate (H1)
    hc = con.execute(f"""
        WITH b AS (SELECT company_code, cost_center, SUM(quantity) f FROM budget.budget_final
                   WHERE account = '641000' AND period = {cutoff} GROUP BY ALL),
             a AS (SELECT company_code, cost_center, SUM(quantity) f FROM reporting.fact_actuals
                   WHERE account = '641000' AND fiscal_year = {y} AND period = {cutoff} AND dq_status = 'ok'
                   GROUP BY ALL)
        SELECT company_code, cost_center, b.f AS fb, a.f AS fa FROM b JOIN a USING (company_code, cost_center)""").df()
    headcount = {}
    for r in hc.itertuples():
        headcount[r.cost_center] = r.fa / r.fb if abs(r.fa - r.fb) >= FTE_THRESHOLD and r.fb else 1.0
        if headcount[r.cost_center] != 1:
            note("headcount", r.company_code, r.cost_center, r.fb, r.fa, headcount[r.cost_center],
                 f"{r.fa:g} FTE in June vs {r.fb:g} budgeted: assumed to stay until December")
    rt = con.execute(f"""
        WITH b AS (SELECT company_code, SUM(amount_local) FILTER (WHERE account IN ('641000', '645000')) c,
                          SUM(quantity) FILTER (WHERE account = '641000') f
                   FROM budget.budget_final WHERE period <= {cutoff} GROUP BY 1),
             a AS (SELECT company_code, SUM(amount_local) FILTER (WHERE account IN ('641000', '645000')) c,
                          SUM(quantity) FILTER (WHERE account = '641000') f
                   FROM reporting.fact_actuals WHERE fiscal_year = {y} AND period <= {cutoff} AND dq_status = 'ok'
                   GROUP BY 1)
        SELECT company_code, b.c / b.f AS cb, a.c / a.f AS ca FROM b JOIN a USING (company_code)""").df()
    rate = {}
    for r in rt.itertuples():
        rate[r.company_code] = _keep(_ratio(r.ca, r.cb), RATE_THRESHOLD)
        if rate[r.company_code] != 1:
            note("labour rate", r.company_code, r.company_code, round(r.cb, 2), round(r.ca, 2), rate[r.company_code],
                 f"H1 cost per FTE-month {r.ca:,.0f} vs {r.cb:,.0f}: kept for H2")

    # other spending: H1 without one-off months
    sp = con.execute(f"""
        WITH b AS (SELECT company_code, cost_center, account, period, SUM(amount_local) v FROM budget.budget_final
                   WHERE line_type IN ('n1', 'new') AND account <> '706000' AND period <= {cutoff} GROUP BY ALL),
             a AS (SELECT company_code, cost_center, account, period, SUM(amount_local) v FROM reporting.fact_actuals
                   WHERE fiscal_year = {y} AND period <= {cutoff} AND dq_status = 'ok' GROUP BY ALL)
        SELECT b.company_code, b.cost_center, b.account, b.period, b.v AS vb, COALESCE(a.v, 0) AS va
        FROM b LEFT JOIN a USING (company_code, cost_center, account, period)""").df()
    spending = {}
    for (company, cc, account), g in sp.groupby(["company_code", "cost_center", "account"], dropna=False):
        one_off = g.va > ONE_OFF_FACTOR * g.vb.abs()
        for r in g[one_off].itertuples():
            note("one-off", company, f"{cc}-{account}", round(r.vb), round(r.va), 1.0,
                 f"{r.va - r.vb:,.0f} above budget in month {r.period}: one-off, NOT repeated in H2")
        normal = g[~one_off]
        f = _keep(_ratio(normal.va.sum(), normal.vb.sum()), SPEND_THRESHOLD)
        spending[(cc, account)] = f
        if f != 1:
            note("spending", company, f"{cc}-{account}", round(normal.vb.sum()), round(normal.va.sum()), f,
                 "H1 run rate (one-off months excluded) kept for H2")

    # EUR/USD: latest closing rate
    fx_rate = con.execute(f"""SELECT rate FROM reporting.fact_fx_rate WHERE rate_type = 'closing'
                              AND period_key = {y * 100 + cutoff}""").fetchone()[0]
    budget_fx = float(get_parameter(con, f"budget_rate_EURUSD_{y}", "ALL"))
    note("EUR/USD", "US01", "USD", budget_fx, fx_rate, budget_fx / fx_rate,
         f"H2 converted at the June closing rate {fx_rate} instead of {budget_fx}")
    return dict(volume=volume, price=price, scrap=scrap, efficiency=efficiency, material_price=material_price,
                headcount=headcount, rate=rate, spending=spending, fx_rate=float(fx_rate), budget_fx=budget_fx,
                assumptions=pd.DataFrame(assumptions))


def line_factors(con, f, cutoff=CUTOFF):
    """Volume, scrap and efficiency factors for raw material (per material) and hours (per cost center)."""
    y = BUDGET_YEAR
    plan = con.execute(f"""SELECT material, SUM(production_qty) q FROM budget.production_plan
                           WHERE fiscal_year = {y} AND period > {cutoff} GROUP BY 1""").df().set_index("material").q
    bom = con.execute("SELECT parent_material, plant, component, quantity_per_unit FROM reporting.bridge_bom").df()
    mh = con.execute(f"""SELECT material, work_center, cost_center, SUM(hours) h FROM budget.machine_hours
                         WHERE period_key > {y * 100 + cutoff} GROUP BY ALL""").df()
    vol = lambda p: f["volume"].get(p, 1.0)                     # noqa: E731
    scr = lambda p: f["scrap"].get(p, 1.0)                      # noqa: E731

    # raw material needs: budget -> forecast volume -> + forecast scrap
    bom["base"] = bom.parent_material.map(plan).fillna(0) * bom.quantity_per_unit
    bom["v"] = bom.base * bom.parent_material.map(vol)
    bom["vs"] = bom.v * bom.parent_material.map(scr)
    m = bom.groupby(["plant", "component"])[["base", "v", "vs"]].sum()       # per plant: the same aluminium
    material = {key: (r.v / r.base if r.base else 1.0, r.vs / r.v if r.v else 1.0)   # feeds FR and US parts
                for key, r in m.iterrows()}
    # machine hours per cost center: volume, scrap, efficiency, weighted by the budget hours
    mh["v"] = mh.h * mh.material.map(vol)
    mh["vs"] = mh.v * mh.material.map(scr)
    mh["vse"] = mh.vs * mh.work_center.map(lambda w: f["efficiency"].get(w, 1.0))
    g = mh.groupby("cost_center")[["h", "v", "vs", "vse"]].sum()
    hours = {cc: (r.v / r.h, r.vs / r.v, r.vse / r.vs) for cc, r in g.iterrows() if r.h}
    return material, hours


def forecast_line(r, f, material, hours):
    """{factor kind: factor} for one budget line of the forecast months (only factors != 1)."""
    acc, cc, mat = r.account, r.cost_center, r.material
    out = {}
    if acc == "701000":
        out = {"volume": f["volume"].get(mat, 1.0), "selling price": f["price"].get(mat, 1.0)}
    elif acc == "601000":
        v, s = material.get((r.plant, mat), (1.0, 1.0))
        out = {"volume": v, "scrap": s, "material price": f["material_price"].get((r.company_code, mat), 1.0)}
    elif acc in ("602100", "606100"):
        v, s, e = hours.get(cc, (1.0, 1.0, 1.0))
        out = {"volume": v, "scrap": s, "efficiency": e}
    elif acc == "611000" and isinstance(mat, str):
        out = {"volume": f["volume"].get(mat, 1.0)}
    elif acc in ("641000", "645000"):
        out = {"headcount": f["headcount"].get(cc, 1.0), "labour rate": f["rate"].get(r.company_code, 1.0)}
    elif r.line_type in ("n1", "new") and acc != "706000":
        out = {"spending": f["spending"].get((cc, acc), 1.0)}
    return {k: v for k, v in out.items() if abs(v - 1.0) > 1e-9}


def build_forecast(con, f, cutoff=CUTOFF):
    """Forecast months from the FINAL budget + the effect of every factor on the H2 result (EUR)."""
    material, hours = line_factors(con, f, cutoff)
    b = con.execute(f"SELECT * FROM budget.budget_final WHERE period > {cutoff}").df()
    amounts, qty, basis, effects = [], [], [], []
    for r in b.itertuples():
        factors = forecast_line(r, f, material, hours)
        rate = f["budget_fx"] if r.company_code == "US01" else 1.0
        running = r.amount_local
        for kind in FACTOR_ORDER:
            if kind in factors:
                delta = running * (factors[kind] - 1)
                effects.append((r.company_code, kind, -delta / rate))      # effect on the result, budget rate
                running += delta
        amounts.append(running)
        q_factor = np.prod([v for k, v in factors.items() if k in ("volume", "scrap", "efficiency", "headcount")])
        qty.append(r.quantity * q_factor if pd.notna(r.quantity) else r.quantity)
        basis.append(", ".join(f"{k} x {v:.3f}" for k, v in factors.items()) or "budget")
    fc = b.assign(amount_local=np.round(amounts, 2), quantity=qty, basis=basis, version=VERSION,
                  line_type="forecast")
    fx = np.where(fc.company_code == "US01", f["fx_rate"], 1.0)
    fc["amount_eur"] = (fc.amount_local / fx).round(2)
    eff = pd.DataFrame(effects, columns=["company_code", "driver", "effect_eur"])
    # FX: the forecast at the latest rate instead of the budget rate
    us = fc[(fc.company_code == "US01") & ~fc.account.str.startswith("9")]
    fx_effect = -(us.amount_eur - us.amount_local / f["budget_fx"]).sum()
    eff = pd.concat([eff, pd.DataFrame([("US01", "EUR/USD", fx_effect)], columns=eff.columns)])
    return fc, eff.groupby(["company_code", "driver"], as_index=False).effect_eur.sum()


def actual_months(con, cutoff=CUTOFF):
    """Actuals January..cutoff in the budget's shape (one line per company, month, account, cost center, material)."""
    return con.execute(f"""
        SELECT '{VERSION}' AS version, company_code, period_key, fiscal_year, period, account, cost_center,
               material, plant, SUM(amount_local) AS amount_local, local_currency, SUM(amount_eur) AS amount_eur,
               SUM(quantity) AS quantity, unit, 'actual' AS line_type, 'SAP actual' AS driver,
               'actual' AS basis
        FROM reporting.fact_actuals
        WHERE fiscal_year = {BUDGET_YEAR} AND period <= {cutoff} AND dq_status = 'ok'
        GROUP BY ALL""").df()


def summary(con):
    return con.execute(f"""
        WITH v AS (
            SELECT company_code, 'budget' AS col, period, account, amount_eur FROM budget.budget_final
            UNION ALL SELECT company_code, CASE WHEN line_type = 'actual' THEN 'actual_h1' ELSE 'forecast_h2' END,
                             period, account, amount_eur FROM budget.reforecast),
        r AS (SELECT company_code, col, -SUM(amount_eur) FILTER (WHERE account NOT LIKE '9%') AS result,
                     -SUM(amount_eur) FILTER (WHERE account LIKE '7%') AS revenue
              FROM v GROUP BY ALL),
        p AS (SELECT company_code,
                     SUM(result) FILTER (WHERE col = 'budget') AS budget_result,
                     SUM(result) FILTER (WHERE col = 'actual_h1') AS actual_h1,
                     SUM(result) FILTER (WHERE col = 'forecast_h2') AS forecast_h2,
                     SUM(revenue) FILTER (WHERE col = 'budget') AS budget_revenue,
                     SUM(revenue) FILTER (WHERE col <> 'budget') AS landing_revenue
              FROM r GROUP BY 1)
        SELECT company_code, budget_revenue, landing_revenue, budget_result, actual_h1, forecast_h2,
               actual_h1 + forecast_h2 AS landing_result, actual_h1 + forecast_h2 - budget_result AS gap
        FROM p
        UNION ALL
        SELECT 'GROUP', SUM(budget_revenue), SUM(landing_revenue), SUM(budget_result), SUM(actual_h1),
               SUM(forecast_h2), SUM(actual_h1 + forecast_h2), SUM(actual_h1 + forecast_h2 - budget_result) FROM p
        ORDER BY company_code = 'GROUP', company_code""").df().round(0)


def run_reforecast(db_path=DEFAULT_DB_PATH, cutoff=CUTOFF):
    """Build version RF2027_6P6 and its tables. Returns (summary, assumptions, effects)."""
    con = duckdb.connect(str(db_path))
    try:
        if not con.execute(f"SELECT COUNT(*) FROM reporting.fact_actuals WHERE fiscal_year = {BUDGET_YEAR} "
                           f"AND period = {cutoff}").fetchone()[0]:
            raise RuntimeError(f"No actuals for month {cutoff} of {BUDGET_YEAR}: run step 2 first.")
        f = measure_drivers(con, cutoff)
        fc, effects = build_forecast(con, f, cutoff)
        act = actual_months(con, cutoff)
        cols = list(act.columns)
        rf = pd.concat([act, fc[cols]], ignore_index=True)
        con.execute("CREATE OR REPLACE TABLE budget.reforecast AS SELECT * FROM rf")
        assumptions = f["assumptions"]
        con.execute("CREATE SCHEMA IF NOT EXISTS variance")
        con.execute("CREATE OR REPLACE TABLE variance.reforecast_assumptions AS SELECT * FROM assumptions")
        con.execute("CREATE OR REPLACE TABLE variance.reforecast_effects AS SELECT * FROM effects")
        summ = summary(con)
        con.execute("CREATE OR REPLACE TABLE variance.reforecast_summary AS SELECT * FROM summ")
        fb_cols = ", ".join(FACT_BUDGET_COLUMNS)
        con.execute("DELETE FROM reporting.fact_budget WHERE version = ?", [VERSION])
        con.execute(f"INSERT INTO reporting.fact_budget ({fb_cols}) SELECT {fb_cols} FROM budget.reforecast")
        con.execute(f"""INSERT INTO reporting.dim_version
                        SELECT '{VERSION}', 'Reforecast {CUTOFF}+{12 - CUTOFF} {BUDGET_YEAR}', 'forecast'
                        WHERE '{VERSION}' NOT IN (SELECT version FROM reporting.dim_version)""")
    finally:
        con.close()
    return summ, f["assumptions"], effects


if __name__ == "__main__":
    if not DEFAULT_DB_PATH.exists():
        print(f"Database not found: {DEFAULT_DB_PATH}.")
        sys.exit(1)
    try:
        summ, assumptions, effects = run_reforecast()
    except RuntimeError as problem:
        print(problem)
        sys.exit(1)
    pd.set_option("display.width", 170)
    pd.set_option("display.max_colwidth", 80)
    print(f"Reforecast {VERSION}: actual January-{CUTOFF:02d} + forecast {CUTOFF + 1:02d}-12\n")
    print("What H1 taught us (the forecast assumptions):")
    print(assumptions[["driver", "company_code", "scope", "budget_value", "latest_value", "basis"]]
          .to_string(index=False))
    print("\nEffect of each assumption on the H2 result vs budget, k EUR:")
    e = effects.pivot_table(index="driver", columns="company_code", values="effect_eur", aggfunc="sum",
                            fill_value=0.0)
    e["total"] = e.sum(axis=1)
    print((e / 1000).round(1).to_string())
    print("\nFull year 2027, k EUR:")
    print((summ.set_index("company_code") / 1000).round(1).to_string())
    print(f"\nWritten: budget.reforecast ({VERSION}), variance.reforecast_assumptions, "
          "variance.reforecast_effects, variance.reforecast_summary, + reporting.fact_budget")
