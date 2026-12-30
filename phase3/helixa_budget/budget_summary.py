"""Step 5a: the 2027 budget summary (one html file to open in your browser).

It answers what a CFO asks when the driver budget is ready:
1. What profit do we plan?        KPIs and P&L 2027 vs actual 2026 vs budget 2026
2. Where does the cost sit?       cost per cost center, 2027 vs 2026
3. Can the plant make it?         capacity load per work center
4. What did we NOT copy from 2026? the normalised N-1 lines
5. What should be challenged?     watch points found automatically:
     - sales volume far from 2026 actual (> 10%)
     - material bought at a budget price BELOW the price paid at the end of 2026
     - work centers above the 80% target load
   These are the questions the AI challenger (Phase 5) will ask too.
"""
import html
from datetime import datetime

import duckdb
import pandas as pd

from helixa_budget.drivers import BUDGET_YEAR
from helixa_budget.paths import DEFAULT_DB_PATH, PHASE3_DIR

DEFAULT_REPORT_PATH = PHASE3_DIR / "reports" / "budget_2027_summary.html"
N1 = BUDGET_YEAR - 1
VOLUME_ALERT = 0.10

CSS = """
body { font-family: Segoe UI, Arial, sans-serif; margin: 32px; color: #222; max-width: 1150px; }
h1 { margin-bottom: 4px; } .sub { color: #666; margin-top: 0; }
.kpis { display: flex; gap: 16px; margin: 24px 0; flex-wrap: wrap; }
.kpi { border: 1px solid #ddd; border-radius: 8px; padding: 12px 20px; min-width: 160px; }
.kpi b { display: block; font-size: 26px; } .kpi span { color: #666; font-size: 13px; }
table { border-collapse: collapse; margin: 8px 0 24px; font-size: 13px; }
th, td { border-bottom: 1px solid #e5e5e5; padding: 5px 10px; text-align: left; }
th { background: #f4f4f4; } td.num { text-align: right; }
tr.total td { font-weight: 700; border-top: 2px solid #999; }
.watch { background: #fff4e5; border-left: 4px solid #b26a00; padding: 8px 14px; margin: 6px 0; }
"""


def table_html(df, total_label=None):
    """DataFrame -> html table; numbers right-aligned; the row whose first cell is total_label in bold."""
    out = ["<table><tr>" + "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns) + "</tr>"]
    for row in df.itertuples(index=False):
        cells = []
        for value in row:
            if value is None or (isinstance(value, float) and pd.isna(value)):
                cells.append("<td></td>")
            elif isinstance(value, (int, float)):
                cells.append(f'<td class="num">{value:,.1f}</td>' if isinstance(value, float) and abs(value) < 100
                             else f'<td class="num">{value:,.0f}</td>')
            else:
                cells.append(f"<td>{html.escape(str(value))}</td>")
        css = ' class="total"' if total_label is not None and row[0] == total_label else ""
        out.append(f"<tr{css}>" + "".join(cells) + "</tr>")
    return "\n".join(out) + "</table>"


def collect(con):
    """All the numbers of the summary. Returns a dict of DataFrames and values."""
    q = lambda sql: con.execute(sql).df()      # noqa: E731
    d = {}
    d["pl"] = q(f"""
        WITH lines AS (
            SELECT company_code, account, amount_eur AS b27, 0.0 AS a26, 0.0 AS b26 FROM budget.driver_budget
            UNION ALL SELECT company_code, account, 0, amount_eur, 0 FROM reporting.fact_actuals
                      WHERE fiscal_year = {N1} AND dq_status = 'ok'
            UNION ALL SELECT company_code, account, 0, 0, amount_eur FROM reporting.fact_budget
                      WHERE version = 'BUD{N1}')
        SELECT a.reporting_line AS "line (k EUR)",
               ROUND(-SUM(b27) / 1000, 1) AS "budget {BUDGET_YEAR}",
               ROUND(-SUM(a26) / 1000, 1) AS "actual {N1}",
               ROUND(-SUM(b26) / 1000, 1) AS "budget {N1}",
               ROUND(-(SUM(b27) - SUM(a26)) / 1000, 1) AS "change vs actual"
        FROM lines JOIN reporting.dim_account a USING (account)
        WHERE a.reporting_line NOT IN ('Internal allocation')
        GROUP BY ROLLUP (a.reporting_line)
        ORDER BY a.reporting_line IS NULL, MIN(CASE a.reporting_line WHEN 'Revenue' THEN 0 ELSE 1 END),
                 a.reporting_line""")
    d["pl"].iloc[:, 0] = d["pl"].iloc[:, 0].fillna("RESULT")

    d["companies"] = q(f"""
        SELECT company_code,
               ROUND(-SUM(amount_eur) FILTER (WHERE account LIKE '70%') / 1000) AS "revenue k EUR",
               ROUND(-SUM(amount_eur) / 1000) AS "profit k EUR",
               ROUND(100 * SUM(amount_eur) / SUM(amount_eur) FILTER (WHERE account LIKE '70%'), 1) AS "margin %"
        FROM budget.driver_budget GROUP BY 1 ORDER BY 1""")

    d["cost_centers"] = q(f"""
        WITH b AS (SELECT cost_center, SUM(amount_local) AS b27 FROM budget.driver_budget
                   WHERE cost_center IS NOT NULL AND account <> '943000' GROUP BY 1),
             a AS (SELECT cost_center, SUM(amount_local) AS a26 FROM reporting.fact_actuals
                   WHERE fiscal_year = {N1} AND dq_status = 'ok' AND cost_center IS NOT NULL
                     AND account NOT IN ('943000', '944000') GROUP BY 1)
        SELECT c.cost_center, c.cost_center_name AS name, co.currency,
               ROUND(b.b27 / 1000, 1) AS "budget {BUDGET_YEAR} k", ROUND(a.a26 / 1000, 1) AS "actual {N1} k",
               ROUND(100 * (b.b27 / a.a26 - 1), 1) AS "change %"
        FROM reporting.dim_cost_center c JOIN reporting.dim_company co USING (company_code)
        LEFT JOIN b USING (cost_center) LEFT JOIN a USING (cost_center)
        ORDER BY c.cost_center""")

    d["capacity"] = q("""
        SELECT work_center, cost_center, ROUND(SUM(hours_needed)) AS "hours 2027",
               ROUND(100 * AVG(load), 1) AS "average load %", ROUND(100 * MAX(load), 1) AS "peak load %",
               COUNT(*) FILTER (WHERE status <> 'ok') AS "months above 80%"
        FROM budget.capacity_check GROUP BY ALL ORDER BY work_center""")

    d["adjustments"] = q("""SELECT company_code, cost_center, account, period,
                                   ROUND(amount_2026) AS "2026", ROUND(amount_used) AS "used", reason
                            FROM budget.n1_adjustments ORDER BY ALL""")

    # ---- watch points
    vol = q(f"""
        WITH plan AS (SELECT material, SUM(quantity) AS p FROM drivers.sales_volume GROUP BY 1),
             act AS (SELECT material, -SUM(quantity) AS a FROM reporting.fact_actuals
                     WHERE account = '701000' AND fiscal_year = {N1} AND dq_status = 'ok' GROUP BY 1)
        SELECT material, p, a, p / a - 1 AS change FROM plan JOIN act USING (material)
        WHERE ABS(p / a - 1) > {VOLUME_ALERT} ORDER BY material""")
    price = q(f"""
        WITH bud AS (SELECT company_code, material, SUM(amount_local) / SUM(quantity) AS b
                     FROM budget.driver_budget WHERE account = '601000' GROUP BY ALL),
             q4 AS (SELECT company_code, material, SUM(amount_local) / SUM(quantity) AS a
                    FROM reporting.fact_actuals
                    WHERE account = '601000' AND fiscal_year = {N1} AND period >= 10 AND dq_status = 'ok'
                    GROUP BY ALL)
        SELECT company_code, material, b, a, b / a - 1 AS change FROM bud JOIN q4 USING (company_code, material)
        WHERE b < a ORDER BY company_code, material""")
    watch = []
    for r in vol.itertuples():
        watch.append(f"Volume {r.material}: plan {r.p:,.0f} units, {r.change:+.1%} vs {N1} actual ({r.a:,.0f}). "
                     "Is the customer's demand really back?")
    for r in price.itertuples():
        watch.append(f"Price {r.material} ({r.company_code}): budget {r.b:,.2f} per unit is {-r.change:.1%} "
                     f"below the price paid in Q4 {N1} ({r.a:,.2f}). Is a lower price negotiated?")
    for r in d["capacity"][d["capacity"]["months above 80%"] > 0].itertuples():
        watch.append(f"Capacity {r.work_center}: above the 80% target load in {r[-1]} months "
                     f"(peak {r[5]:.0f}%). Overtime, a second shift or subcontracting to budget?")
    d["watch"] = watch

    k = con.execute(f"""
        SELECT -SUM(amount_eur) FILTER (WHERE account LIKE '70%'), -SUM(amount_eur),
               (SELECT -SUM(amount_eur) FROM reporting.fact_actuals WHERE fiscal_year = {N1} AND dq_status = 'ok'),
               (SELECT SUM(fte) FROM drivers.headcount),
               (SELECT SUM(hours_needed) FROM budget.capacity_check)
        FROM budget.driver_budget""").fetchone()
    d["kpi"] = dict(revenue=k[0], profit=k[1], profit_n1=k[2], fte=k[3], hours=k[4])
    return d


def render(d):
    k = d["kpi"]
    kpis = [(f"{k['revenue'] / 1e6:,.2f} M EUR", f"revenue {BUDGET_YEAR}"),
            (f"{k['profit'] / 1e6:,.2f} M EUR", f"profit {BUDGET_YEAR} ({k['profit'] / k['revenue']:.1%})"),
            (f"{k['profit_n1'] / 1e6:,.2f} M EUR", f"profit {N1} actual"),
            (f"{k['fte']:,.0f}", "FTE"), (f"{k['hours']:,.0f}", "machine hours")]
    parts = [
        f"<h1>Helixa Aerospace: budget {BUDGET_YEAR}, driver-based proposal</h1>",
        f'<p class="sub">Version BUD{BUDGET_YEAR}_DRV, generated {datetime.now():%d.%m.%Y %H:%M}. '
        "US01 converted at the budget rate. Actuals exclude rows flagged by data quality.</p>",
        '<div class="kpis">' + "".join(f'<div class="kpi"><b>{v}</b><span>{t}</span></div>' for v, t in kpis) + "</div>",
        f"<h2>Points to challenge ({len(d['watch'])})</h2>",
        "".join(f'<div class="watch">{html.escape(w)}</div>' for w in d["watch"]) or "<p>None.</p>",
        "<h2>P&amp;L (revenue positive, costs negative)</h2>", table_html(d["pl"], total_label="RESULT"),
        "<h2>By company</h2>", table_html(d["companies"]),
        "<h2>Cost per cost center (local currency, without machine-hour allocation)</h2>",
        table_html(d["cost_centers"]),
        "<h2>Capacity (target max 80%)</h2>", table_html(d["capacity"]),
        f"<h2>{N1} actuals not copied as they are</h2>", table_html(d["adjustments"]),
    ]
    return f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Budget {BUDGET_YEAR}</title>" \
           f"<style>{CSS}</style></head><body>{''.join(parts)}</body></html>"


def build_summary(db_path=DEFAULT_DB_PATH, report_path=DEFAULT_REPORT_PATH):
    """Write the html summary. Returns (path, data)."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        d = collect(con)
    finally:
        con.close()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render(d), encoding="utf-8")
    return report_path, d


if __name__ == "__main__":
    # Run: python -m helixa_budget.budget_summary   (after driver_budget)
    path, d = build_summary()
    print(d["pl"].to_string(index=False))
    print("\nPoints to challenge:")
    for w in d["watch"]:
        print(" -", w)
    print(f"\nReport: {path}")
