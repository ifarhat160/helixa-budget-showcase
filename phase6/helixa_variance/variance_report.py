"""Step 6a: the controller's pack: an html report and an Excel workbook.

    python -m helixa_variance.variance_report

Reads the tables of steps 1 to 5 (and the step 4 scorecard if it exists) and writes:

    reports/variance_report_2027_06.html   one page to read in a browser:
        key figures, budget -> actual bridge (waterfall), top causes, monthly result
        budget vs actual + forecast, variances by cause, machine efficiency,
        reforecast assumptions and their effect, score vs the planted events
    reports/variance_pack_2027_06.xlsx     the same tables, one sheet each, for the controller
        (filters, frozen headers, number formats; Detail = every variance line)
"""
import html
import numbers
import sys
from datetime import datetime

import duckdb
import numpy as np
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from helixa_variance.bridge import STEPS
from helixa_variance.paths import DEFAULT_DB_PATH, REPORTS_DIR
from helixa_variance.reforecast import VERSION
from helixa_variance.variance import VARIANCE_ORDER

from helixa_budget.drivers import BUDGET_YEAR  # noqa: E402  (Phase 3)

# Colors (dataviz reference palette): diverging blue / red for favourable / unfavourable,
# neutral gray for the totals; categorical slots 1 and 2 for the two lines.
FAVOURABLE, UNFAVOURABLE, TOTAL = "#257de0", "#ec4647", "#8a8a8a"
SERIES_BUDGET, SERIES_LANDING = "#257de0", "#f47230"

CSS = """
body { font-family: Segoe UI, Arial, sans-serif; margin: 32px; color: #191919; max-width: 1150px; }
h1 { margin-bottom: 4px; } .sub { color: #666; margin-top: 0; }
.kpis { display: flex; gap: 16px; margin: 24px 0; flex-wrap: wrap; }
.kpi { border: 1px solid #ddd; border-radius: 8px; padding: 12px 20px; min-width: 150px; }
.kpi b { display: block; font-size: 24px; } .kpi span { color: #666; font-size: 13px; }
table { border-collapse: collapse; margin: 8px 0 24px; font-size: 13px; }
th, td { border-bottom: 1px solid #e5e5e5; padding: 5px 10px; text-align: left; }
th { background: #f4f4f4; } td.num { text-align: right; font-variant-numeric: tabular-nums; }
tr.total td { font-weight: 700; border-top: 2px solid #999; }
.note { background: #f4f8fd; border-left: 4px solid #257de0; padding: 8px 14px; margin: 8px 0 16px; }
svg text { font-family: Segoe UI, Arial, sans-serif; fill: #191919; }
svg .muted { fill: #666; }
.legend { font-size: 13px; color: #444; margin: 4px 0 4px; }
.legend i { display: inline-block; width: 18px; height: 3px; vertical-align: middle; margin: 0 6px 0 14px; }
"""


def _num(value, decimals=0):
    return f"{value:,.{decimals}f}"


def table_html(df, total_first_cell=None, decimals=1):
    out = ["<table><tr>" + "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns) + "</tr>"]
    for row in df.itertuples(index=False):
        cells = []
        for value in row:
            if value is None or (isinstance(value, float) and pd.isna(value)):
                cells.append("<td></td>")
            elif isinstance(value, (bool, np.bool_)):
                cells.append(f"<td>{'yes' if value else 'no'}</td>")
            elif isinstance(value, numbers.Integral):
                cells.append(f'<td class="num">{_num(value)}</td>')
            elif isinstance(value, numbers.Real):          # EUR without cents, k EUR with 1 decimal
                cells.append(f'<td class="num">{_num(value, 0 if abs(value) >= 1000 else decimals)}</td>')
            else:
                cells.append(f"<td>{html.escape(str(value))}</td>")
        cls = ' class="total"' if total_first_cell and str(row[0]) == total_first_cell else ""
        out.append(f"<tr{cls}>" + "".join(cells) + "</tr>")
    return "".join(out) + "</table>"


# --------------------------------------------------------------------------- charts (inline SVG)
def waterfall_svg(bridge, company, width=1080, height=330):
    """Budget result -> steps -> actual result. Blue = favourable, red = unfavourable, gray = totals."""
    b = bridge[bridge.company_code == company].sort_values("step_order")
    b = b[(b.amount_eur.abs() >= 500) | b.step.isin(["Budget result", "Actual result"])]
    left, right, top, bottom = 60, 10, 24, 70
    n = len(b)
    slot = (width - left - right) / n
    bar = slot * 0.62
    levels = [0.0]
    for r in b.itertuples():
        levels += [r.cumulative_eur, r.cumulative_eur - (0 if r.step in ("Budget result", "Actual result")
                                                          else r.amount_eur)]
    lo, hi = min(levels), max(levels)
    span = (hi - lo) or 1.0
    y = lambda v: top + (hi - v) / span * (height - top - bottom)          # noqa: E731
    parts = [f'<svg width="{width}" height="{height}" role="img" aria-label="Bridge {company}">']
    parts.append(f'<line x1="{left}" x2="{width - right}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#bbb"/>')
    for i, r in enumerate(b.itertuples()):
        x = left + i * slot + (slot - bar) / 2
        is_total = r.step in ("Budget result", "Actual result")
        if is_total:
            y0, y1, color = 0.0, r.amount_eur, TOTAL
        else:
            y0, y1 = r.cumulative_eur - r.amount_eur, r.cumulative_eur
            color = FAVOURABLE if r.amount_eur >= 0 else UNFAVOURABLE
        top_y, bot_y = y(max(y0, y1)), y(min(y0, y1))
        h = max(bot_y - top_y, 1.0)
        tip = f"{r.step}: {r.amount_eur / 1000:+,.1f} k EUR (running total {r.cumulative_eur / 1000:,.1f})"
        parts.append(f'<rect x="{x:.1f}" y="{top_y:.1f}" width="{bar:.1f}" height="{h:.1f}" rx="3" fill="{color}">'
                     f"<title>{html.escape(tip)}</title></rect>")
        label = f"{r.amount_eur / 1000:,.0f}" if is_total else f"{r.amount_eur / 1000:+,.0f}"
        parts.append(f'<text x="{x + bar / 2:.1f}" y="{top_y - 6:.1f}" font-size="12" text-anchor="middle">'
                     f"{label}</text>")
        words = r.step.split(" ")
        half = (len(words) + 1) // 2
        lines = [" ".join(words[:half]), " ".join(words[half:])] if len(words) > 1 else [r.step]
        for k, line in enumerate(lines):
            parts.append(f'<text class="muted" x="{x + bar / 2:.1f}" y="{height - bottom + 18 + 14 * k}" '
                         f'font-size="11" text-anchor="middle">{html.escape(line)}</text>')
        if i < n - 1:                                                         # connector to the next bar
            parts.append(f'<line x1="{x + bar:.1f}" x2="{x + slot:.1f}" y1="{y(r.cumulative_eur):.1f}" '
                         f'y2="{y(r.cumulative_eur):.1f}" stroke="#999" stroke-dasharray="2,2"/>')
    parts.append(f'<text class="muted" x="0" y="{top - 8}" font-size="11">k EUR</text></svg>')
    return "".join(parts)


def monthly_svg(monthly, width=1080, height=280):
    """Group result per month: budget vs actual (Jan-Jun, solid) + forecast (Jul-Dec, dashed)."""
    left, right, top, bottom = 60, 140, 16, 34
    vals = list(monthly.budget) + list(monthly.landing)
    lo, hi = min(0.0, min(vals)), max(vals)
    span = (hi - lo) or 1.0
    x = lambda m: left + (m - 1) / 11 * (width - left - right)            # noqa: E731
    y = lambda v: top + (hi - v) / span * (height - top - bottom)          # noqa: E731
    parts = [f'<svg width="{width}" height="{height}" role="img" aria-label="Monthly result">']
    for t in sorted({round(lo, -2), 0.0, round(hi / 2, -2), round(hi, -2)}):
        parts.append(f'<line x1="{left}" x2="{width - right}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="#eee"/>'
                     f'<text class="muted" x="{left - 6}" y="{y(t) + 4:.1f}" font-size="11" text-anchor="end">'
                     f"{t:,.0f}</text>")
    for m in range(1, 13):
        parts.append(f'<text class="muted" x="{x(m):.1f}" y="{height - 12}" font-size="11" text-anchor="middle">'
                     f"{m:02d}</text>")

    def path(points):
        return "M" + " L".join(f"{x(m):.1f},{y(v):.1f}" for m, v in points)

    budget = list(zip(monthly.period, monthly.budget))
    actual = [(m, v) for m, v in zip(monthly.period, monthly.landing) if m <= monthly.cutoff.iloc[0]]
    forecast = [(m, v) for m, v in zip(monthly.period, monthly.landing) if m >= monthly.cutoff.iloc[0]]
    parts.append(f'<path d="{path(budget)}" fill="none" stroke="{SERIES_BUDGET}" stroke-width="2"/>')
    parts.append(f'<path d="{path(actual)}" fill="none" stroke="{SERIES_LANDING}" stroke-width="2"/>')
    parts.append(f'<path d="{path(forecast)}" fill="none" stroke="{SERIES_LANDING}" stroke-width="2" '
                 f'stroke-dasharray="6,4"/>')
    for r in monthly.itertuples():                                         # hover targets
        tip = f"{r.period:02d}.{BUDGET_YEAR}: budget {r.budget:,.0f} k, {r.kind} {r.landing:,.0f} k EUR"
        parts.append(f'<rect x="{x(r.period) - 20:.1f}" y="{top}" width="40" height="{height - top - bottom}" '
                     f'fill="transparent"><title>{html.escape(tip)}</title></rect>')
        parts.append(f'<circle cx="{x(r.period):.1f}" cy="{y(r.landing):.1f}" r="4" fill="{SERIES_LANDING}" '
                     f'stroke="#fff" stroke-width="2"/>')
    last = monthly.iloc[-1]
    parts.append(f'<text x="{x(12) + 8:.1f}" y="{y(last.budget) + 4:.1f}" font-size="12">Budget</text>')
    parts.append(f'<text x="{x(12) + 8:.1f}" y="{y(last.landing) + 4:.1f}" font-size="12">Actual + forecast</text>')
    parts.append(f'<line x1="{x(monthly.cutoff.iloc[0] + 0.5):.1f}" x2="{x(monthly.cutoff.iloc[0] + 0.5):.1f}" '
                 f'y1="{top}" y2="{height - bottom}" stroke="#bbb" stroke-dasharray="3,3"/></svg>')
    return "".join(parts)


# --------------------------------------------------------------------------- data
def collect(con):
    q = lambda sql: con.execute(sql).df()                                  # noqa: E731
    d = {
        "bridge": q("SELECT * FROM variance.bridge"),
        "top": q("SELECT * FROM variance.top_causes ORDER BY rank"),
        "detail": q("SELECT * FROM variance.variance_detail"),
        "recon": q("SELECT * FROM variance.reconciliation"),
        "efficiency": q("SELECT * FROM variance.machine_efficiency"),
        "assumptions": q("SELECT * FROM variance.reforecast_assumptions"),
        "effects": q("SELECT * FROM variance.reforecast_effects"),
        "summary": q("SELECT * FROM variance.reforecast_summary"),
        "cascade": q("SELECT * FROM budget.budget_cascade"),
    }
    cutoff = int(d["detail"].period.max())
    d["cutoff"] = cutoff
    d["monthly"] = q(f"""
        WITH b AS (SELECT period, -SUM(amount_eur) v FROM budget.budget_final WHERE account NOT LIKE '9%' GROUP BY 1),
             l AS (SELECT period, -SUM(amount_eur) v, ANY_VALUE(line_type) kind FROM budget.reforecast
                   WHERE account NOT LIKE '9%' GROUP BY 1)
        SELECT period, b.v / 1000 AS budget, l.v / 1000 AS landing, l.kind, {cutoff} AS cutoff
        FROM b JOIN l USING (period) ORDER BY period""")
    d["monthly_company"] = q(f"""
        WITH b AS (SELECT company_code, period, -SUM(amount_eur) v FROM budget.budget_final
                   WHERE account NOT LIKE '9%' GROUP BY ALL),
             l AS (SELECT company_code, period, -SUM(amount_eur) v, ANY_VALUE(line_type) kind
                   FROM budget.reforecast WHERE account NOT LIKE '9%' GROUP BY ALL)
        SELECT company_code, period, l.kind AS actual_or_forecast, ROUND(b.v) AS budget_result_eur,
               ROUND(l.v) AS result_eur, ROUND(l.v - b.v) AS gap_eur
        FROM b JOIN l USING (company_code, period) ORDER BY ALL""")
    return d


def by_cause(detail):
    t = detail.pivot_table(index="variance_type", columns="company_code", values="amount_eur", aggfunc="sum",
                           fill_value=0.0)
    t = t.reindex([v for v in VARIANCE_ORDER if v in t.index])
    t["GROUP"] = t.sum(axis=1)
    t = (t / 1000).round(1).reset_index().rename(columns={"variance_type": "cause (k EUR)"})
    total = {"cause (k EUR)": "TOTAL", **{c: round(t[c].sum(), 1) for c in t.columns[1:]}}
    return pd.concat([t, pd.DataFrame([total])], ignore_index=True)


def load_scorecard(reports_dir=REPORTS_DIR):
    """The step 4 scorecard, if evaluate.py has run (it is not in the database on purpose)."""
    path = reports_dir / "variance_scorecard.csv"
    return pd.read_csv(path) if path.exists() else None


# --------------------------------------------------------------------------- html
def render(d, score=None):
    s = d["summary"].set_index("company_code")
    g = s.loc["GROUP"]
    recon = d["recon"]
    h1_budget, h1_actual = recon.budget_result_eur.sum(), recon.actual_result_eur.sum()
    cutoff = d["cutoff"]
    kpis = {
        f"Budget {BUDGET_YEAR} result (k EUR)": _num(g.budget_result / 1000),
        f"Budget Jan-{cutoff:02d} (k EUR)": _num(h1_budget / 1000),
        f"Actual Jan-{cutoff:02d} (k EUR)": _num(h1_actual / 1000),
        f"Gap Jan-{cutoff:02d} (k EUR)": f"{(h1_actual - h1_budget) / 1000:+,.0f}",
        f"Landing {VERSION} (k EUR)": _num(g.landing_result / 1000),
        "Landing vs budget (k EUR)": f"{g.gap / 1000:+,.0f}",
    }
    if score is not None:
        kpis["Planted events found"] = f"{int(score.found.sum())}/{len(score)}"
    kpi_html = "".join(f'<div class="kpi"><b>{v}</b><span>{html.escape(k)}</span></div>' for k, v in kpis.items())

    bridge_table = d["bridge"].pivot(index=["step_order", "step"], columns="company_code", values="amount_eur")
    bridge_table = (bridge_table / 1000).round(1).droplevel(0)
    bridge_table = bridge_table[[c for c in ("FR01", "US01", "GROUP") if c in bridge_table]]
    bridge_table = bridge_table.reset_index().rename(columns={"step": "k EUR"})
    eff = d["efficiency"].groupby(["company_code", "work_center"], as_index=False)[
        ["actual_hours", "std_hours", "efficiency_hours", "efficiency_value_eur"]].sum()
    eff["efficiency_pct"] = (100 * eff.efficiency_hours / eff.std_hours).round(1)
    eff = eff.round(0)
    effects = d["effects"].pivot_table(index="driver", columns="company_code", values="effect_eur",
                                       aggfunc="sum", fill_value=0.0)
    effects["GROUP"] = effects.sum(axis=1)
    effects = (effects / 1000).round(1).sort_values("GROUP").reset_index().rename(columns={"driver": "H2 effect (k EUR)"})
    summ = (d["summary"].set_index("company_code") / 1000).round(1).reset_index().rename(
        columns={"company_code": "k EUR"})
    legend = (f'<div class="legend"><i style="background:{FAVOURABLE}"></i>favourable'
              f'<i style="background:{UNFAVOURABLE}"></i>unfavourable'
              f'<i style="background:{TOTAL}"></i>result</div>')

    parts = [
        f"<h1>Helixa Aerospace: budget vs actual, January-{cutoff:02d} {BUDGET_YEAR}, and reforecast</h1>",
        f'<p class="sub">FINAL budget ({html.escape(" -> ".join(d["cascade"].version))}) vs SAP actuals, '
        f"variance engine (Phase 6). All amounts in EUR, effect on the result: + favourable, - unfavourable. "
        f"US01 at the budget rate 1.15, the rate effect shown on its own (FX). Generated {datetime.now():%d.%m.%Y %H:%M}.</p>",
        f'<div class="kpis">{kpi_html}</div>',
        "<h2>Budget -> actual result, year to date (GROUP)</h2>", legend, waterfall_svg(d["bridge"], "GROUP"),
        table_html(bridge_table, total_first_cell="Actual result"),
        '<div class="note">Volume and mix are read together for a product: the mix is counted in units, so a product '
        "that sells less also changes the mix of the others.</div>",
        "<h2>Top causes</h2>",
        table_html(d["top"][["rank", "company_code", "cause", "amount_eur", "explanation"]].rename(
            columns={"amount_eur": "EUR"})),
        f"<h2>Result per month: budget vs actual (01-{cutoff:02d}) and forecast ({cutoff + 1:02d}-12), GROUP</h2>",
        f'<div class="legend"><i style="background:{SERIES_BUDGET}"></i>Budget (FINAL)'
        f'<i style="background:{SERIES_LANDING}"></i>Actual, then forecast (dashed)</div>',
        monthly_svg(d["monthly"]),
        table_html(d["monthly_company"]),
        "<h2>Variances by cause, year to date</h2>", table_html(by_cause(d["detail"]), total_first_cell="TOTAL"),
        "<h2>Machine efficiency (operational view)</h2>",
        '<p>Hours vs standard per work center, valued at the 2027 activity rate. Not in the result: the activity '
        "charge (943000) nets to zero; the cash effect is in energy and tools.</p>",
        table_html(eff),
        f"<h2>Reforecast {VERSION}: what H1 taught us</h2>",
        table_html(d["assumptions"][["driver", "company_code", "scope", "budget_value", "latest_value", "basis"]],
                   decimals=3),
        "<h2>Effect of the assumptions on the H2 result vs budget</h2>", table_html(effects),
        "<h2>Full year</h2>", table_html(summ, total_first_cell="GROUP"),
    ]
    if score is not None:
        parts += ["<h2>Score vs the planted business events (step 4)</h2>",
                  "<p>The simulator planted 9 events in the 2027 actuals. The engine never saw the answer key; "
                  "it was only used afterwards to grade it.</p>",
                  table_html(score[["event_id", "variance_type", "scope", "expected_eur", "engine_eur", "error_pct",
                                    "rank_in_cause", "found"]])]
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Variance report {BUDGET_YEAR}</title>"
            f"<style>{CSS}</style></head><body>{''.join(parts)}</body></html>")


# --------------------------------------------------------------------------- excel
def write_excel(d, path, score=None):
    sheets = {
        "Full year": d["summary"],
        "Bridge": d["bridge"],
        "Top causes": d["top"],
        "By cause": by_cause(d["detail"]),
        "Monthly": d["monthly_company"],
        "Detail": d["detail"].drop(columns=["fiscal_year"], errors="ignore"),
        "Reconciliation": d["recon"],
        "Machine efficiency": d["efficiency"],
        "RF assumptions": d["assumptions"],
        "RF effects": d["effects"],
    }
    if score is not None:
        sheets["Score"] = score
    header = PatternFill("solid", fgColor="DDE7F3")
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for cell in ws[1]:
                cell.font, cell.fill = Font(bold=True), header
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            for i, col in enumerate(df.columns, start=1):
                width = min(max(len(str(col)), *(len(str(v)) for v in df[col].head(200))) + 2, 70)
                ws.column_dimensions[get_column_letter(i)].width = width
                if pd.api.types.is_float_dtype(df[col]):
                    for cell in ws[get_column_letter(i)][1:]:
                        cell.number_format = "#,##0;-#,##0" if df[col].abs().max() >= 100 else "#,##0.00"
    return path


def build_report(db_path=DEFAULT_DB_PATH, reports_dir=REPORTS_DIR):
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        try:
            d = collect(con)
        except duckdb.CatalogException:
            raise RuntimeError("Phase 6 tables missing: run steps 3 to 5 first (or python -m helixa_variance.run_phase6).")
    finally:
        con.close()
    score = load_scorecard(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{BUDGET_YEAR}_{d['cutoff']:02d}"
    html_path = reports_dir / f"variance_report_{tag}.html"
    html_path.write_text(render(d, score), encoding="utf-8")
    xlsx_path = write_excel(d, reports_dir / f"variance_pack_{tag}.xlsx", score)
    return html_path, xlsx_path, d


if __name__ == "__main__":
    try:
        html_path, xlsx_path, d = build_report()
    except RuntimeError as problem:
        print(problem)
        sys.exit(1)
    print(f"Report: {html_path}")
    print(f"Excel:  {xlsx_path}")
    print(f"Steps in the bridge: {', '.join(step for step, _ in STEPS)}")
