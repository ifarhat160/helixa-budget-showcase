"""Step 1: export the database tables that Power BI needs as Parquet files.

    python -m helixa_cockpit.export_parquet

Power BI Desktop cannot open a DuckDB file, but it reads Parquet files natively
(typed columns, small files, fast). This script opens ../phase2/helixa.duckdb in
READ-ONLY mode and writes one Parquet file per table into phase7/powerbi_data/,
shaped as a star schema: dimensions (dim_*) around facts (fact_*).

    dim_date, dim_company, dim_cost_center, dim_account, dim_material,
    dim_work_center, dim_version, dim_variance_type
    fact_pnl                 every P&L line: actuals (ACT, data-quality ok only), BUD2026,
                             the four 2027 budget versions and the 6+6 reforecast RF2027_6P6
    fact_variance            the 13 variance causes per month (Phase 6 step 3)
    fact_bridge, fact_top_causes, fact_reforecast_summary, fact_reforecast_effects,
    fact_reforecast_assumptions, fact_machine_efficiency, fact_production,
    fact_production_plan, fact_budget_cascade, fact_challenge, fact_fx_rate
    meta                     one row: as-of month, versions used, export time

Also writes _dictionary.csv (every table and column, in plain words) and
_row_counts.csv. Old .parquet files in the folder are deleted first.

The Phase 6 GROUP rows (bridge, reforecast summary) are left out: in Power BI the group is
FR01 + US01 added up, so one company slicer filters every page.

Sign convention for Power BI: SAP stores revenue as negative and costs as positive.
fact_pnl.result_eur = -amount_eur, so revenue is + and costs are -, and a plain SUM
gives the result. fact_variance.amount_eur: + favourable, - unfavourable (as in Phase 6).
"""
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

from helixa_cockpit.paths import DEFAULT_DB_PATH, POWERBI_DATA_DIR

from helixa_variance.bridge import STEPS  # noqa: E402  (Phase 6: cause -> bridge step)

BUDGET_VERSION = "BUD2027_FINAL"
FORECAST_VERSION = "RF2027_6P6"
FISCAL_YEAR = 2027

LINE_ORDER = ["Revenue", "Material", "Subcontracting", "Labour", "Overheads", "Depreciation",
              "FX result", "Internal allocation"]
VERSION_ORDER = ["ACT", "BUD2026", "BUD2027_DRV", "BUD2027_V1", "BUD2027_V2", "BUD2027_FINAL",
                 "RF", "RF2027_6P6"]
CAUSE_LABELS = {
    "revenue_volume": "Sales volume",
    "revenue_mix": "Sales mix",
    "sales_price": "Sales price",
    "cost_volume": "Volume effect on costs",
    "material_price": "Material price",
    "material_usage": "Material usage",
    "material_yield": "Scrap (yield)",
    "stock_timing": "Stock timing",
    "efficiency": "Machine efficiency",
    "headcount": "Headcount",
    "labour_rate": "Labour rate",
    "spending": "Other spending",
    "fx": "FX",
}

# Power BI reads these Parquet types without surprises.
POWERBI_TYPES = {"VARCHAR", "BIGINT", "INTEGER", "DOUBLE", "DATE", "TIMESTAMP", "BOOLEAN"}


def _material_key(material="material", plant="plant"):
    """One column key for dim_material (the same material number can exist in both plants)."""
    return f"CASE WHEN {material} IS NULL OR {plant} IS NULL THEN NULL ELSE {material} || '|' || {plant} END"


def _values(rows, columns):
    """A small inline SQL table: VALUES (...), (...) with column names."""
    body = ", ".join("(" + ", ".join(f"'{v}'" if isinstance(v, str) else str(v) for v in row) + ")" for row in rows)
    return f"(SELECT * FROM (VALUES {body}) AS t({', '.join(columns)}))"


def table_queries(as_of_period, exported_at):
    """table name -> SELECT run on the database. Every column gets an explicit Power BI friendly type."""
    line_order = _values([(name, i) for i, name in enumerate(LINE_ORDER, start=1)], ["reporting_line", "line_order"])
    version_order = _values([(v, i) for i, v in enumerate(VERSION_ORDER, start=1)], ["version", "sort_order"])
    causes = _values(
        [(vt, CAUSE_LABELS[vt], step, i) for i, (step, types) in enumerate(STEPS, start=1) for vt in types],
        ["variance_type", "cause", "bridge_step", "step_order"],
    )
    mk = _material_key()
    return {
        # ---------------------------------------------------------------- dimensions
        "dim_date": f"""
            SELECT CAST(period_key AS BIGINT) AS period_key, CAST(fiscal_year AS BIGINT) AS fiscal_year,
                   CAST(period AS BIGINT) AS period, CAST(month_start AS DATE) AS month_start, quarter,
                   label AS period_label, strftime(month_start, '%b %Y') AS month_name,
                   strftime(month_start, '%b') AS month_short,
                   CAST(fiscal_year = {FISCAL_YEAR} AND period <= {as_of_period % 100} AS BOOLEAN) AS is_ytd,
                   CASE WHEN fiscal_year < {FISCAL_YEAR} THEN 'history'
                        WHEN period <= {as_of_period % 100} THEN 'actual'
                        ELSE 'forecast' END AS month_status
            FROM reporting.dim_period ORDER BY period_key""",
        "dim_company": """
            SELECT company_code, company_name, city, country, currency FROM reporting.dim_company
            ORDER BY company_code""",
        "dim_cost_center": """
            SELECT c.cost_center, c.cost_center_name, c.cost_center || ' ' || c.cost_center_name AS cost_center_label,
                   c.company_code, c.category,
                   CASE c.category WHEN 'P' THEN 'Production' WHEN 'S' THEN 'Support' ELSE 'Administration' END
                       AS category_name,
                   c.responsible
            FROM reporting.dim_cost_center c ORDER BY c.cost_center""",
        "dim_account": f"""
            SELECT a.account, a.account_name, a.account || ' ' || a.account_name AS account_label, a.account_type,
                   a.reporting_line, CAST(l.line_order AS BIGINT) AS line_order,
                   CAST(a.account_type IN ('P', 'N') AS BOOLEAN) AS in_result
            FROM reporting.dim_account a LEFT JOIN {line_order} l USING (reporting_line)
            ORDER BY l.line_order, a.account""",
        "dim_material": f"""
            SELECT {mk} AS material_key, material, plant, material_name, material || ' ' || material_name
                       AS material_label, material_type, program, unit,
                   CAST(standard_price AS DOUBLE) AS standard_price, currency
            FROM reporting.dim_material ORDER BY material, plant""",
        "dim_work_center": """
            SELECT work_center, plant, work_center_name, cost_center, CAST(hourly_rate AS DOUBLE) AS hourly_rate,
                   currency, CAST(machines AS BIGINT) AS machines,
                   CAST(monthly_capacity_hours AS DOUBLE) AS monthly_capacity_hours
            FROM reporting.dim_work_center ORDER BY work_center""",
        "dim_version": f"""
            SELECT v.version, v.version_name, v.version_type, CAST(COALESCE(o.sort_order, 99) AS BIGINT) AS sort_order
            FROM reporting.dim_version v LEFT JOIN {version_order} o USING (version)
            ORDER BY sort_order""",
        "dim_variance_type": f"""
            SELECT variance_type, cause, bridge_step, CAST(step_order AS BIGINT) AS step_order FROM {causes}
            ORDER BY step_order, variance_type""",
        # ---------------------------------------------------------------- facts
        "fact_pnl": f"""
            WITH lines AS (
                SELECT version, company_code, period_key, account, cost_center, material, plant,
                       amount_local, local_currency, amount_eur, quantity, unit
                FROM reporting.fact_actuals WHERE dq_status = 'ok'
                UNION ALL
                SELECT version, company_code, period_key, account, cost_center, material, plant,
                       amount_local, local_currency, amount_eur, quantity, unit
                FROM reporting.fact_budget
            )
            SELECT version, company_code, CAST(period_key AS BIGINT) AS period_key, account, cost_center,
                   {mk} AS material_key, material, plant,
                   CAST(amount_local AS DOUBLE) AS amount_local, local_currency,
                   CAST(amount_eur AS DOUBLE) AS amount_eur, CAST(-amount_eur AS DOUBLE) AS result_eur,
                   CAST(quantity AS DOUBLE) AS quantity, unit
            FROM lines ORDER BY version, period_key, company_code, account""",
        "fact_variance": f"""
            SELECT d.company_code, CAST(d.period_key AS BIGINT) AS period_key, d.account, d.cost_center,
                   d.object, d.variance_type, CAST(d.amount_local AS DOUBLE) AS amount_local,
                   CAST(d.amount_eur AS DOUBLE) AS amount_eur
            FROM variance.variance_detail d ORDER BY d.period_key, d.company_code, d.variance_type""",
        "fact_bridge": """
            SELECT company_code, CAST(step_order AS BIGINT) AS step_order, step,
                   CAST(amount_eur AS DOUBLE) AS amount_eur
            FROM variance.bridge WHERE company_code <> 'GROUP' ORDER BY company_code, step_order""",
        "fact_top_causes": """
            SELECT CAST(rank AS BIGINT) AS rank, company_code, cause, account, cost_center, object,
                   CAST(amount_eur AS DOUBLE) AS amount_eur, explanation
            FROM variance.top_causes ORDER BY rank""",
        "fact_reforecast_summary": """
            SELECT company_code, CAST(budget_revenue AS DOUBLE) AS budget_revenue,
                   CAST(landing_revenue AS DOUBLE) AS landing_revenue, CAST(budget_result AS DOUBLE) AS budget_result,
                   CAST(actual_h1 AS DOUBLE) AS actual_h1, CAST(forecast_h2 AS DOUBLE) AS forecast_h2,
                   CAST(landing_result AS DOUBLE) AS landing_result, CAST(gap AS DOUBLE) AS gap
            FROM variance.reforecast_summary WHERE company_code <> 'GROUP' ORDER BY company_code""",
        "fact_reforecast_effects": """
            SELECT company_code, driver, CAST(effect_eur AS DOUBLE) AS effect_eur
            FROM variance.reforecast_effects ORDER BY company_code, effect_eur""",
        "fact_reforecast_assumptions": """
            SELECT driver, company_code, scope, CAST(budget_value AS DOUBLE) AS budget_value,
                   CAST(latest_value AS DOUBLE) AS latest_value, CAST(factor AS DOUBLE) AS factor, basis
            FROM variance.reforecast_assumptions ORDER BY company_code, driver""",
        "fact_machine_efficiency": f"""
            SELECT company_code, CAST({FISCAL_YEAR} * 100 + period AS BIGINT) AS period_key, work_center,
                   cost_center, CAST(actual_hours AS DOUBLE) AS actual_hours, CAST(std_hours AS DOUBLE) AS std_hours,
                   CAST(flex_hours AS DOUBLE) AS flex_hours, CAST(rate_2027 AS DOUBLE) AS rate_2027,
                   CAST(efficiency_hours AS DOUBLE) AS efficiency_hours, CAST(yield_hours AS DOUBLE) AS yield_hours,
                   CAST(efficiency_value_eur AS DOUBLE) AS efficiency_value_eur,
                   CAST(yield_value_eur AS DOUBLE) AS yield_value_eur, CAST(efficiency_pct AS DOUBLE) AS efficiency_pct
            FROM variance.machine_efficiency ORDER BY period_key, work_center""",
        "fact_production": f"""
            SELECT CAST(period_key AS BIGINT) AS period_key, plant, work_center, {mk} AS material_key, material,
                   CAST(SUM(good_quantity) AS DOUBLE) AS good_quantity,
                   CAST(SUM(scrap_quantity) AS DOUBLE) AS scrap_quantity,
                   CAST(SUM(actual_hours) AS DOUBLE) AS actual_hours,
                   CAST(SUM(standard_hours) AS DOUBLE) AS standard_hours
            FROM reporting.fact_production WHERE dq_status = 'ok'
            GROUP BY ALL ORDER BY period_key, work_center, material""",
        "fact_production_plan": f"""
            SELECT CAST(period_key AS BIGINT) AS period_key, plant, {mk} AS material_key, material, material_type,
                   CAST(demand_qty AS DOUBLE) AS demand_qty, CAST(scrap_rate AS DOUBLE) AS scrap_rate,
                   CAST(production_qty AS DOUBLE) AS production_qty
            FROM budget.production_plan ORDER BY period_key, plant, material""",
        "fact_budget_cascade": f"""
            SELECT c.version, CAST(o.sort_order AS BIGINT) AS sort_order,
                   CAST(c.revenue_k_eur AS DOUBLE) AS revenue_k_eur, CAST(c.costs_k_eur AS DOUBLE) AS costs_k_eur,
                   CAST(c.result_k_eur AS DOUBLE) AS result_k_eur
            FROM budget.budget_cascade c LEFT JOIN {version_order} o USING (version) ORDER BY o.sort_order""",
        "fact_challenge": """
            SELECT line_id, cost_center, company_code, currency, account, line_kind,
                   CAST(total_drv AS DOUBLE) AS total_drv, CAST(total_v1 AS DOUBLE) AS total_v1,
                   CAST(change AS DOUBLE) AS change, CAST(change_eur AS DOUBLE) AS change_eur, comment,
                   verdict, bias_type, severity, reason, question_to_manager,
                   CAST(accepted_amount AS DOUBLE) AS accepted_amount, CAST(proposed_saving AS DOUBLE) AS proposed_saving,
                   source
            FROM budget.challenge_findings ORDER BY cost_center, account""",
        "fact_fx_rate": """
            SELECT rate_type, CAST(period_key AS BIGINT) AS period_key, CAST(rate_date AS DATE) AS rate_date,
                   from_currency, to_currency, CAST(rate AS DOUBLE) AS rate
            FROM reporting.fact_fx_rate ORDER BY rate_type, period_key""",
        "meta": f"""
            SELECT CAST({as_of_period} AS BIGINT) AS as_of_period,
                   '{as_of_period % 100:02d}.{as_of_period // 100}' AS as_of_label,
                   '{BUDGET_VERSION}' AS budget_version, '{FORECAST_VERSION}' AS forecast_version,
                   CAST('{exported_at:%Y-%m-%d %H:%M:%S}' AS TIMESTAMP) AS exported_at""",
    }


TABLE_DESCRIPTIONS = {
    "dim_date": "One row per month (2025 to 2027). Link facts on period_key.",
    "dim_company": "The two company codes: FR01 (EUR) and US01 (USD).",
    "dim_cost_center": "The 19 cost centers, with their company and category.",
    "dim_account": "General ledger accounts and the P&L line they belong to.",
    "dim_material": "Products and raw materials per plant (key = material|plant).",
    "dim_work_center": "Machines groups with their hourly rate and capacity.",
    "dim_version": "Actuals, budget versions and reforecasts, in a logical order.",
    "dim_variance_type": "The 13 variance causes, their label and their step in the bridge.",
    "fact_pnl": "Every P&L line per month: actuals, budgets and reforecasts.",
    "fact_variance": "Actual - budget 2027 split into 13 causes, per month (Phase 6).",
    "fact_bridge": "Budget result -> 10 steps -> actual result, year to date, per company (waterfall; group = FR01 + US01).",
    "fact_top_causes": "The 10 biggest causes year to date, with one sentence each.",
    "fact_reforecast_summary": "Budget, actual H1, forecast H2 and full-year landing per company.",
    "fact_reforecast_effects": "Effect of each reforecast assumption on the H2 result.",
    "fact_reforecast_assumptions": "What H1 taught: driver, budget value, latest value, factor.",
    "fact_machine_efficiency": "Machine hours actual vs standard per work center and month (2027).",
    "fact_production": "Good parts, scrap and hours per month, work center and material (actuals).",
    "fact_production_plan": "Budget 2027 production plan: demand, scrap rate, quantity to make.",
    "fact_budget_cascade": "Budget 2027 result per version: DRV -> V1 -> V2 -> FINAL (k EUR).",
    "fact_challenge": "The AI challenger's verdict on each changed budget line (Phase 5).",
    "fact_fx_rate": "EUR/USD rates: budget rate and monthly actual rates.",
    "meta": "One row: the as-of month and the versions the cockpit compares.",
}

COLUMN_DESCRIPTIONS = {
    "period_key": "Month as yyyymm (e.g. 202706). Key to dim_date.",
    "fiscal_year": "Year.",
    "period": "Month number 1 to 12.",
    "month_start": "First day of the month (a real date for Power BI axes).",
    "quarter": "Q1 to Q4.",
    "period_label": "Month as mm.yyyy, like in SAP.",
    "month_name": "Month as 'Jun 2027'.",
    "month_short": "Month as 'Jun'.",
    "is_ytd": "True for the 2027 months already closed (year to date).",
    "month_status": "history (before 2027), actual (2027 closed months) or forecast (2027 months to come).",
    "company_code": "SAP company code: FR01 or US01 (the group = both added up). Key to dim_company.",
    "company_name": "Company name.",
    "city": "City.",
    "country": "Country.",
    "currency": "Currency code.",
    "cost_center": "SAP cost center number.",
    "cost_center_name": "Cost center name (SAP short text, 20 characters).",
    "cost_center_label": "Number + name, for slicers.",
    "category": "P production, S support, A administration.",
    "category_name": "Category in words.",
    "responsible": "Person responsible (SAP short text).",
    "account": "General ledger account.",
    "account_name": "Account name.",
    "account_label": "Number + name, for slicers.",
    "account_type": "P primary cost/revenue, N financial, S secondary (internal allocation).",
    "reporting_line": "P&L line: Revenue, Material, Subcontracting, Labour, Overheads, Depreciation, FX result, Internal allocation.",
    "line_order": "Sort order of the P&L lines (use 'Sort by column').",
    "in_result": "True for accounts counted in the result (internal allocations net to 0 per company).",
    "material_key": "material|plant. Key to dim_material.",
    "material": "SAP material number.",
    "plant": "SAP plant.",
    "material_name": "Material description.",
    "material_label": "Number + name, for slicers.",
    "material_type": "FERT finished product, ROH raw material, ...",
    "program": "Aircraft program the product belongs to.",
    "unit": "Unit of measure.",
    "standard_price": "SAP standard price per unit, local currency.",
    "work_center": "SAP work center (machine group).",
    "work_center_name": "Work center name.",
    "hourly_rate": "Machine hour rate, local currency.",
    "machines": "Number of machines.",
    "monthly_capacity_hours": "Machine hours available per month.",
    "version": "ACT = actuals; BUD... = budget versions; RF2027_6P6 = 6+6 reforecast.",
    "version_name": "Version in words.",
    "version_type": "actual, budget or forecast.",
    "sort_order": "Logical order of the versions (use 'Sort by column').",
    "variance_type": "Technical name of the cause (Phase 6).",
    "cause": "Cause in words.",
    "bridge_step": "Step of the budget -> actual bridge the cause belongs to.",
    "step_order": "Order of the bridge steps (0 = budget result, 11 = actual result).",
    "amount_local": "Amount in local currency (SAP sign: revenue -, costs +; in fact_variance: + favourable).",
    "local_currency": "EUR for FR01, USD for US01.",
    "amount_eur": "Amount in EUR. fact_pnl: SAP sign. Variance tables: + favourable, - unfavourable.",
    "result_eur": "Effect on the result in EUR: revenue +, costs -. SUM = result.",
    "quantity": "Quantity (units sold, kg, hours, FTE...).",
    "object": "What the variance is about: a product, a material or empty.",
    "step": "Bridge step in words.",
    "rank": "1 = biggest cause in absolute value.",
    "explanation": "One sentence with the driver figures (units, prices, FTE).",
    "budget_revenue": "Full-year budget revenue, EUR.",
    "landing_revenue": "Full-year landing revenue (actual H1 + forecast H2), EUR.",
    "budget_result": "Full-year budget result, EUR.",
    "actual_h1": "Actual result January to June, EUR.",
    "forecast_h2": "Forecast result July to December, EUR.",
    "landing_result": "Full-year landing result, EUR.",
    "gap": "Landing result - budget result, EUR.",
    "driver": "Reforecast driver (volume, price, headcount ...).",
    "effect_eur": "Effect on the H2 result vs budget, EUR.",
    "scope": "What the factor applies to (product, material, cost center ...).",
    "budget_value": "Value in the budget.",
    "latest_value": "Value seen in H1 (or Q2, or June).",
    "factor": "latest / budget, applied to July-December.",
    "basis": "Why (or why not) the factor is used.",
    "actual_hours": "Machine hours booked.",
    "std_hours": "Standard hours for the good parts made.",
    "flex_hours": "Standard hours including the budget scrap.",
    "rate_2027": "2027 activity rate per machine hour, local currency.",
    "efficiency_hours": "Standard - actual hours: + faster than standard, - hours lost.",
    "yield_hours": "Flexed - standard hours: - = hours spent on scrap above the budget rate.",
    "efficiency_value_eur": "Efficiency hours x activity rate, EUR: + favourable (operational view, not in the result).",
    "yield_value_eur": "Yield hours valued at the activity rate, EUR.",
    "efficiency_pct": "Efficiency hours / standard hours x 100: 0 = on standard, -13.5 = 13.5% slower.",
    "good_quantity": "Good parts confirmed.",
    "scrap_quantity": "Scrapped parts confirmed.",
    "standard_hours": "Standard hours for the confirmed parts.",
    "demand_qty": "Parts to deliver (sales plan).",
    "scrap_rate": "Budget scrap rate.",
    "production_qty": "Parts to make including scrap.",
    "revenue_k_eur": "Revenue, k EUR.",
    "costs_k_eur": "Costs, k EUR.",
    "result_k_eur": "Result, k EUR.",
    "line_id": "Budget line: cost center-account-n1 or -new.",
    "line_kind": "n1 = line that existed in 2026, new = line added by the manager.",
    "total_drv": "Driver-based proposal for the year, local currency.",
    "total_v1": "Manager's figure (V1) for the year, local currency.",
    "change": "V1 - DRV, local currency.",
    "change_eur": "V1 - DRV, EUR.",
    "comment": "Manager's justification.",
    "verdict": "accept or challenge.",
    "bias_type": "Kind of budget game found (padding, one-off, double count ...).",
    "severity": "low, medium, high.",
    "reason": "Why the challenger accepted or challenged the line.",
    "question_to_manager": "Question sent to the manager.",
    "accepted_amount": "Amount the challenger accepts for the year, local currency.",
    "proposed_saving": "V1 - accepted amount, local currency.",
    "source": "ai or rules (who decided).",
    "rate_type": "average (monthly actual), closing (month end) or budget.",
    "rate_date": "Date of the rate.",
    "from_currency": "From currency.",
    "to_currency": "To currency.",
    "rate": "Exchange rate (1 EUR = x USD).",
    "as_of_period": "Last closed month (yyyymm).",
    "as_of_label": "Last closed month as mm.yyyy.",
    "budget_version": "Budget the cockpit compares with.",
    "forecast_version": "Reforecast the cockpit shows.",
    "exported_at": "When this export was made.",
}


def as_of(con):
    """Last month with 2027 actuals, e.g. 202706."""
    value = con.execute(
        f"SELECT MAX(period_key) FROM reporting.fact_actuals WHERE fiscal_year = {FISCAL_YEAR}").fetchone()[0]
    if value is None:
        raise RuntimeError("No 2027 actuals in the database. Run Phase 6 first (python -m helixa_variance.run_phase6).")
    return int(value)


def export(db_path=DEFAULT_DB_PATH, out_dir=POWERBI_DATA_DIR, exported_at=None):
    """Write every table as <out_dir>/<name>.parquet + _dictionary.csv + _row_counts.csv. Returns the row counts."""
    db_path, out_dir = Path(db_path), Path(out_dir)
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}. Run Phases 2 to 6 first.")
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.parquet"):
        if old.name != "fact_commentary.parquet":        # written by step 6 (commentary.py), kept
            old.unlink()
    exported_at = exported_at or datetime.now().replace(microsecond=0)
    counts, dictionary = [], []
    with duckdb.connect(str(db_path), read_only=True) as con:
        queries = table_queries(as_of(con), exported_at)
        for name, sql in queries.items():
            target = (out_dir / f"{name}.parquet").as_posix().replace("'", "''")
            con.execute(f"COPY ({sql}) TO '{target}' (FORMAT parquet, COMPRESSION snappy)")
            schema = con.execute(f"DESCRIBE {sql}").fetchall()
            rows = con.execute(f"SELECT COUNT(*) FROM ({sql})").fetchone()[0]
            counts.append((name, rows, len(schema)))
            for column, dtype, *_ in schema:
                dictionary.append((name, TABLE_DESCRIPTIONS.get(name, ""), column, dtype,
                                   COLUMN_DESCRIPTIONS.get(column, "")))
    counts = pd.DataFrame(counts, columns=["table", "rows", "columns"])
    dictionary = pd.DataFrame(dictionary, columns=["table", "table_description", "column", "type", "description"])
    counts.to_csv(out_dir / "_row_counts.csv", index=False)
    dictionary.to_csv(out_dir / "_dictionary.csv", index=False, encoding="utf-8-sig")
    return counts, dictionary


if __name__ == "__main__":
    try:
        counts, dictionary = export()
    except (RuntimeError, FileNotFoundError, duckdb.IOException) as problem:
        print(problem)
        print("(If the database is open in another program, close it and try again.)")
        sys.exit(1)
    print(counts.to_string(index=False))
    print(f"\n{len(counts)} Parquet files, {int(counts.rows.sum()):,} rows -> {POWERBI_DATA_DIR}")
    print(f"Column descriptions: {POWERBI_DATA_DIR / '_dictionary.csv'}")
