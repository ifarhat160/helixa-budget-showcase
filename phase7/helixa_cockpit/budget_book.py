"""Step 5: the Excel budget book 2027 (the controller's working document).

    python -m helixa_cockpit.budget_book

Reads ../phase2/helixa.duckdb (read-only) and writes reports/budget_book_2027.xlsx:

    Cover          title, versions, as-of month, contents with links, how to read the signs
    Summary        budget cascade DRV -> V1 -> V2 -> FINAL, and the P&L per company:
                   actual 2026, budget 2027, change, landing (RF 6+6), in k EUR
    Commentary     the management comment of the month (step 6), if commentary.py has run
    P&L FR01/US01  every account by month (local currency), FY, budget and actual 2026, change %
    Drivers        sales volumes and prices, FTE, machine hours, parameters, FX rate
    CC <number>    one sheet per cost center: each budget line by month with HOW it was built
                   (driver text), 2026 budget and actual, driver proposal vs manager draft vs final,
                   and what the AI challenger said about it
    Challenge      every line the AI challenger reviewed (Phase 5)
    Reforecast     6+6 landing per company, the effects and the assumptions (Phase 6)

Totals are real Excel formulas (SUM), so the book stays a working document: change a month,
the totals follow. Cost center sheets use the SAP sign (costs +, credits -); the company P&L
and the summary use the result sign (revenue +, costs -).
"""
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink

from helixa_cockpit.export_parquet import BUDGET_VERSION, FISCAL_YEAR, FORECAST_VERSION
from helixa_cockpit.commentary import latest_commentary, source_line
from helixa_cockpit.paths import DEFAULT_DB_PATH, REPORTS_DIR

BOOK_NAME = f"budget_book_{FISCAL_YEAR}.xlsx"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LINE_ORDER = ["Revenue", "Material", "Subcontracting", "Labour", "Overheads", "Depreciation", "FX result",
              "Internal allocation"]

BLUE, RED, INK, MUTED = "257DE0", "EC4647", "191919", "666666"
HEAD_FILL = PatternFill("solid", fgColor="0B1F3A")
SUB_FILL = PatternFill("solid", fgColor="E8F0FB")
TOTAL_FILL = PatternFill("solid", fgColor="F2F2F2")
INPUT_FILL = PatternFill("solid", fgColor="FFF8E1")
THIN = Side(style="thin", color="D9D9D9")
NUM, PCT, K = "#,##0;-#,##0;-", "0.0%;-0.0%;-", '#,##0.0,"k";-#,##0.0,"k";-'


# ------------------------------------------------------------------ data
def load(db_path):
    """Everything the book needs, as DataFrames (read-only connection)."""
    q = {
        "budget": f"""SELECT f.*, a.account_name, a.reporting_line FROM budget.budget_final f
                      JOIN reporting.dim_account a USING (account)""",
        "fact_budget": f"""SELECT version, company_code, fiscal_year, period, account, cost_center,
                                  amount_local, amount_eur FROM reporting.fact_budget
                           WHERE version IN ('BUD2026', 'BUD2027_DRV', 'BUD2027_V1', 'BUD2027_V2',
                                             '{BUDGET_VERSION}', '{FORECAST_VERSION}')""",
        "actual_2026": f"""SELECT company_code, period, account, cost_center, amount_local, amount_eur
                           FROM reporting.fact_actuals WHERE fiscal_year = {FISCAL_YEAR - 1} AND dq_status = 'ok'""",
        "accounts": "SELECT * FROM reporting.dim_account",
        "cost_centers": "SELECT * FROM reporting.dim_cost_center ORDER BY cost_center",
        "companies": "SELECT * FROM reporting.dim_company ORDER BY company_code",
        "materials": "SELECT * FROM reporting.dim_material",
        "work_centers": "SELECT * FROM reporting.dim_work_center",
        "standards": "SELECT * FROM budget.final_standards",
        "parameters": "SELECT * FROM drivers.parameters",
        "cascade": "SELECT * FROM budget.budget_cascade",
        "challenge": "SELECT * FROM budget.challenge_findings ORDER BY cost_center, account",
        "rf_summary": "SELECT * FROM variance.reforecast_summary",
        "rf_effects": "SELECT * FROM variance.reforecast_effects ORDER BY company_code, effect_eur",
        "rf_assumptions": "SELECT * FROM variance.reforecast_assumptions ORDER BY company_code, driver",
        "fx": "SELECT * FROM reporting.fact_fx_rate",
        "as_of": f"SELECT MAX(period_key) AS p FROM reporting.fact_actuals WHERE fiscal_year = {FISCAL_YEAR}",
    }
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}. Run Phases 2 to 6 first.")
    with duckdb.connect(str(db_path), read_only=True) as con:
        return {name: con.execute(sql).df() for name, sql in q.items()}


# ------------------------------------------------------------------ formatting helpers
def clean(value):
    """Excel-safe value: NaN / None -> empty cell."""
    try:
        return None if pd.isna(value) else value
    except (TypeError, ValueError):
        return value


def header(ws, row, values, col=1, fill=HEAD_FILL):
    for i, v in enumerate(values):
        c = ws.cell(row=row, column=col + i, value=v)
        c.font = Font(bold=True, color="FFFFFF" if fill is HEAD_FILL else INK)
        c.fill = fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def title(ws, text, subtitle=None):
    ws["A1"] = text
    ws["A1"].font = Font(bold=True, size=16, color="0B1F3A")
    if subtitle:
        ws["A2"] = subtitle
        ws["A2"].font = Font(italic=True, color=MUTED)
    ws.sheet_view.showGridLines = False


def widths(ws, values):
    for i, w in enumerate(values, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def style_row(ws, row, first, last, fill=None, bold=False, fmt=None):
    for col in range(first, last + 1):
        c = ws.cell(row=row, column=col)
        if fill:
            c.fill = fill
        if bold:
            c.font = Font(bold=True)
        if fmt and col > first:
            c.number_format = fmt
        c.border = Border(bottom=THIN)


def link(ws, cell, sheet):
    ws[cell].hyperlink = Hyperlink(ref=cell, location=f"'{sheet}'!A1")        # internal link
    ws[cell].font = Font(color=BLUE, underline="single")


def pivot_months(df, index, value="amount_local"):
    """Rows = index, columns = periods 1..12 (missing months = 0)."""
    p = df.pivot_table(index=index, columns="period", values=value, aggfunc="sum", fill_value=0.0)
    return p.reindex(columns=range(1, 13), fill_value=0.0)


def with_all_accounts(months, accounts, extra_accounts, by_line=False):
    """Add a zero row for accounts that have no 2027 budget but appear elsewhere (2026, driver proposal, V1)."""
    names = accounts.set_index("account")
    have = set(months.index.get_level_values("account"))
    rows = []
    for account in sorted(set(extra_accounts) - have):
        key = (names.reporting_line[account], account, names.account_name[account]) if by_line else \
            (account, names.account_name[account])
        rows.append(pd.Series(0.0, index=months.columns, name=key))
    if rows:
        months = pd.concat([months, pd.DataFrame(rows)])
        months.index = pd.MultiIndex.from_tuples(months.index, names=["reporting_line", "account", "account_name"]
                                                 if by_line else ["account", "account_name"])
    return months.sort_index()


def cc_sheet_name(cc):
    return f"CC {cc}"


# ------------------------------------------------------------------ sheets
def cover(wb, d, as_of, generated, comment=None):
    ws = wb.active
    ws.title = "Cover"
    title(ws, f"Helixa Aerospace - Budget book {FISCAL_YEAR}",
          f"Approved budget {BUDGET_VERSION}. Actuals to {as_of % 100:02d}.{as_of // 100}, "
          f"reforecast {FORECAST_VERSION}. Generated {generated:%d.%m.%Y %H:%M}.")
    rows = [("Summary", "Budget cascade and P&L per company (k EUR)"),
            *([("Commentary", f"Management comment {comment['month']}")] if comment else []),
            ("P&L FR01", "Every account by month, Helixa Aerospace France (EUR)"),
            ("P&L US01", "Every account by month, Helixa Aerospace USA (USD)"),
            ("Drivers", "Volumes, prices, FTE, machine hours, parameters, FX"),
            *[(cc_sheet_name(r.cost_center), f"{r.cost_center_name} ({r.company_code})")
              for r in d["cost_centers"].itertuples()],
            ("Challenge", "What the AI challenger reviewed and decided"),
            ("Reforecast", f"6+6 landing ({FORECAST_VERSION}) and why")]
    header(ws, 4, ["Sheet", "Content"])
    for i, (sheet, text) in enumerate(rows, start=5):
        ws.cell(row=i, column=1, value=sheet)
        link(ws, f"A{i}", sheet)
        ws.cell(row=i, column=2, value=text)
    r = len(rows) + 7
    notes = [
        "How to read the signs",
        "Summary and P&L sheets: result sign, revenue +, costs -. The bottom line is the result.",
        "Cost center sheets: SAP sign, costs +, credits - (machine hours charged out to the products are negative).",
        "Variances and changes: + is favourable for the result.",
        "Totals are Excel formulas: change a month and the totals follow.",
        "Yellow cells on cost center sheets = the 12 months you can change when reworking a budget line.",
    ]
    for i, text in enumerate(notes):
        c = ws.cell(row=r + i, column=1, value=text)
        c.font = Font(bold=(i == 0), color=INK if i == 0 else MUTED)
    widths(ws, [24, 90])


def summary(wb, d):
    ws = wb.create_sheet("Summary")
    title(ws, "Summary", "k EUR. Result sign: revenue +, costs -.")
    header(ws, 4, ["Budget cascade", "Revenue", "Costs", "Result", "Change vs previous"])
    names = {"BUD2027_DRV": "1 Driver-based proposal (Phase 3)", "BUD2027_V1": "2 Managers' draft V1 (Phase 4)",
             "BUD2027_V2": "3 After the AI challenge V2 (Phase 5)", BUDGET_VERSION: "4 Approved budget (FINAL)"}
    casc = d["cascade"].set_index("version").reindex(list(names))
    for i, (v, row) in enumerate(casc.iterrows(), start=5):
        ws.cell(row=i, column=1, value=names[v])
        ws.cell(row=i, column=2, value=round(row.revenue_k_eur * 1000))
        ws.cell(row=i, column=3, value=round((row.result_k_eur - row.revenue_k_eur) * 1000))   # costs, - sign
        ws.cell(row=i, column=4, value=f"=B{i}+C{i}")
        if i > 5:
            ws.cell(row=i, column=5, value=f"=D{i}-D{i - 1}")
        style_row(ws, i, 1, 5, fmt=K)

    start = 11
    cols = ["P&L line", "Actual 2026", "Budget 2027", "Change", "Change %", "Landing 2027 (RF)", "Landing vs budget"]
    pnl = pnl_lines(d)
    r = start
    for company in [*d["companies"].company_code, "GROUP"]:
        name = "Group (FR01 + US01)" if company == "GROUP" else \
            d["companies"].set_index("company_code").company_name[company]
        ws.cell(row=r, column=1, value=name).font = Font(bold=True, size=12, color="0B1F3A")
        header(ws, r + 1, cols)
        first = r + 2
        sub = pnl if company == "GROUP" else pnl[pnl.company_code == company]
        lines = sub.groupby("reporting_line")[["act26", "bud27", "rf27"]].sum().reindex(LINE_ORDER).fillna(0)
        for j, (line, v) in enumerate(lines.iterrows()):
            row = first + j
            ws.cell(row=row, column=1, value=line)
            ws.cell(row=row, column=2, value=round(v.act26))
            ws.cell(row=row, column=3, value=round(v.bud27))
            ws.cell(row=row, column=4, value=f"=C{row}-B{row}")
            ws.cell(row=row, column=5, value=f'=IF(B{row}=0,"",D{row}/ABS(B{row}))')
            ws.cell(row=row, column=6, value=round(v.rf27))
            ws.cell(row=row, column=7, value=f"=F{row}-C{row}")
            style_row(ws, row, 1, 7, fmt=K)
            ws.cell(row=row, column=5).number_format = PCT
        last = first + len(LINE_ORDER) - 1
        tot = last + 1
        ws.cell(row=tot, column=1, value="Result")
        for col in (2, 3, 4, 6, 7):
            letter = get_column_letter(col)
            ws.cell(row=tot, column=col, value=f"=SUM({letter}{first}:{letter}{last})")
        ws.cell(row=tot, column=5, value=f'=IF(B{tot}=0,"",D{tot}/ABS(B{tot}))')
        style_row(ws, tot, 1, 7, fill=TOTAL_FILL, bold=True, fmt=K)
        ws.cell(row=tot, column=5).number_format = PCT
        r = tot + 3
    widths(ws, [38, 16, 16, 16, 12, 18, 18])
    ws.freeze_panes = "B5"


def pnl_lines(d):
    """One row per company x account: actual 2026, budget 2027, landing 2027, in EUR result sign."""
    fb = d["fact_budget"]
    bud = fb[fb.version == BUDGET_VERSION].groupby(["company_code", "account"]).amount_eur.sum().rename("bud27")
    rf = fb[fb.version == FORECAST_VERSION].groupby(["company_code", "account"]).amount_eur.sum().rename("rf27")
    act = d["actual_2026"].groupby(["company_code", "account"]).amount_eur.sum().rename("act26")
    out = pd.concat([act, bud, rf], axis=1).fillna(0.0).reset_index()
    out[["act26", "bud27", "rf27"]] = -out[["act26", "bud27", "rf27"]]
    return out.merge(d["accounts"][["account", "account_name", "reporting_line"]], on="account")


def company_pnl(wb, d, company):
    comp = d["companies"].set_index("company_code").loc[company]
    ws = wb.create_sheet(f"P&L {company}")
    title(ws, f"P&L {company} - {comp.company_name}",
          f"{comp.currency}. Result sign: revenue +, costs -. Budget {BUDGET_VERSION} by month.")
    budget = d["budget"][d["budget"].company_code == company].copy()
    budget["amount"] = -budget.amount_local
    months = pivot_months(budget.assign(amount_local=budget.amount), ["reporting_line", "account", "account_name"])
    fb = d["fact_budget"]
    b26 = -fb[(fb.version == "BUD2026") & (fb.company_code == company)].groupby("account").amount_local.sum()
    a26 = d["actual_2026"]
    a26 = -a26[a26.company_code == company].groupby("account").amount_local.sum()
    months = with_all_accounts(months, d["accounts"], [*b26.index, *a26.index], by_line=True)
    cols = ["Account", "Name", *MONTHS, f"FY {FISCAL_YEAR}", "Budget 2026", "Actual 2026", "vs actual 2026 %"]
    header(ws, 4, cols)
    fy, b26c, a26c, chg = 15, 16, 17, 18
    row, line_totals = 5, []
    for line in LINE_ORDER:
        if line not in months.index.get_level_values(0):
            continue
        ws.cell(row=row, column=1, value=line)
        sub_row = row
        row += 1
        first = row
        for (_, account, name), values in months.loc[[line]].iterrows():
            ws.cell(row=row, column=1, value=account)
            ws.cell(row=row, column=2, value=name)
            for m in range(12):
                ws.cell(row=row, column=3 + m, value=round(float(values.iloc[m]), 2))
            ws.cell(row=row, column=fy, value=f"=SUM(C{row}:N{row})")
            ws.cell(row=row, column=b26c, value=round(float(b26.get(account, 0.0)), 2))
            ws.cell(row=row, column=a26c, value=round(float(a26.get(account, 0.0)), 2))
            ws.cell(row=row, column=chg, value=f'=IF(ABS(Q{row})<1,"",(O{row}-Q{row})/ABS(Q{row}))')
            style_row(ws, row, 1, chg, fmt=NUM)
            ws.cell(row=row, column=chg).number_format = PCT
            ws.row_dimensions[row].outlineLevel = 1
            row += 1
        last = row - 1
        for col in range(3, a26c + 1):
            letter = get_column_letter(col)
            ws.cell(row=sub_row, column=col, value=f"=SUM({letter}{first}:{letter}{last})")
        ws.cell(row=sub_row, column=chg, value=f'=IF(ABS(Q{sub_row})<1,"",(O{sub_row}-Q{sub_row})/ABS(Q{sub_row}))')
        style_row(ws, sub_row, 1, chg, fill=SUB_FILL, bold=True, fmt=NUM)
        ws.cell(row=sub_row, column=chg).number_format = PCT
        line_totals.append(sub_row)
    ws.cell(row=row, column=1, value="Result")
    for col in range(3, a26c + 1):
        letter = get_column_letter(col)
        ws.cell(row=row, column=col, value="=" + "+".join(f"{letter}{r}" for r in line_totals))
    ws.cell(row=row, column=chg, value=f'=IF(ABS(Q{row})<1,"",(O{row}-Q{row})/ABS(Q{row}))')
    style_row(ws, row, 1, chg, fill=TOTAL_FILL, bold=True, fmt=NUM)
    ws.cell(row=row, column=chg).number_format = PCT
    widths(ws, [12, 34, *[11] * 12, 13, 13, 13, 11])
    ws.freeze_panes = "C5"
    ws.sheet_properties.outlinePr.summaryBelow = False


def drivers(wb, d):
    ws = wb.create_sheet("Drivers")
    title(ws, f"Drivers of the budget {FISCAL_YEAR}", f"From the approved budget {BUDGET_VERSION} (final standards).")
    st = d["standards"]
    row = 4
    mat = d["materials"].drop_duplicates("material").set_index("material").material_name
    blocks = [
        ("Sales volumes (units) and budget price (local currency)", st[st.kind == "sales units"], "material", True),
        ("Headcount (FTE)", st[st.kind == "headcount"], "cost_center", False),
        ("Machine hours", st[st.kind == "machine hours"], "work_center", False),
    ]
    for label, df, key, with_price in blocks:
        ws.cell(row=row, column=1, value=label).font = Font(bold=True, size=12, color="0B1F3A")
        header(ws, row + 1, ["Company", key.replace("_", " ").title(), "Name", *MONTHS, "FY",
                             "Unit price" if with_price else ""])
        row += 2
        grouped = df.groupby(["company_code", key, "period"]).agg(q=("quantity", "sum"),
                                                                   amount=("amount_local", "sum")).reset_index()
        for (company, obj), g in grouped.groupby(["company_code", key]):
            ws.cell(row=row, column=1, value=company)
            ws.cell(row=row, column=2, value=obj)
            if key == "material":
                ws.cell(row=row, column=3, value=mat.get(obj, ""))
            elif key == "cost_center":
                ws.cell(row=row, column=3, value=d["cost_centers"].set_index("cost_center").cost_center_name.get(obj, ""))
            else:
                ws.cell(row=row, column=3, value=d["work_centers"].set_index("work_center").work_center_name.get(obj, ""))
            q = g.set_index("period").q.reindex(range(1, 13), fill_value=0.0)
            for m in range(12):
                ws.cell(row=row, column=4 + m, value=round(float(q.iloc[m]), 1))
            ws.cell(row=row, column=16, value=f"=SUM(D{row}:O{row})" if key != "cost_center"
                    else f"=AVERAGE(D{row}:O{row})")
            if with_price and g.q.sum():
                ws.cell(row=row, column=17, value=round(float(g.amount.sum() / g.q.sum()), 2))
            style_row(ws, row, 1, 17, fmt="#,##0.0;-#,##0.0;-")
            row += 1
        row += 2
    ws.cell(row=row, column=1, value="Parameters").font = Font(bold=True, size=12, color="0B1F3A")
    header(ws, row + 1, ["Scope", "Driver", "Value", "Unit", "Feeds"])
    row += 2
    for p in d["parameters"].itertuples():
        for col, v in enumerate([p.scope, p.driver, p.value, p.unit, p.feeds], start=1):
            ws.cell(row=row, column=col, value=v)
        row += 1
    fx = d["fx"]
    budget_rate = fx[fx.rate_type == "budget"]
    if len(budget_rate):
        row += 1
        ws.cell(row=row, column=1, value="Budget FX rate")
        ws.cell(row=row, column=2, value="1 EUR = USD")
        ws.cell(row=row, column=3, value=float(budget_rate.rate.iloc[-1]))
    widths(ws, [10, 16, 30, *[10] * 12, 12, 12])
    ws.freeze_panes = "D4"


def cost_center(wb, d, cc):
    info = d["cost_centers"].set_index("cost_center").loc[cc]
    currency = d["companies"].set_index("company_code").currency[info.company_code]
    ws = wb.create_sheet(cc_sheet_name(cc))
    title(ws, f"{cc} {info.cost_center_name}",
          f"{info.company_code} | {currency} | category {info.category} | responsible: {info.responsible}. "
          "SAP sign: costs +, credits -.")
    ws["A3"] = "<- Cover"
    link(ws, "A3", "Cover")
    b = d["budget"][d["budget"].cost_center == cc]
    fb = d["fact_budget"]
    fb = fb[fb.cost_center == cc]
    a26 = d["actual_2026"]
    a26 = a26[a26.cost_center == cc].groupby("account").amount_local.sum()
    totals = {v: fb[fb.version == v].groupby("account").amount_local.sum()
              for v in ("BUD2026", "BUD2027_DRV", "BUD2027_V1")}
    months = pivot_months(b, ["account", "account_name"])
    months = with_all_accounts(months, d["accounts"],
                               [*a26.index, *[a for t in totals.values() for a in t.index]])
    how = (b.sort_values("period").groupby("account")
           .agg(driver=("driver", "first"), n=("driver", "nunique"), source=("source", "first")))
    cols = ["Account", "Name", "How it was built (January)", "Source", *MONTHS, f"FY {FISCAL_YEAR}",
            "Budget 2026", "Actual 2026", "Driver proposal", "Manager V1", "Final vs proposal"]
    header(ws, 5, cols)
    row = 6
    for (account, name), values in months.iterrows():
        if account in how.index:
            h = how.loc[account]
            text = h.driver + (f" (+{h.n - 1} other lines)" if h.n > 1 else "")
            source = h.source
        else:
            text, source = "not in the final budget", ""
        ws.cell(row=row, column=1, value=account)
        ws.cell(row=row, column=2, value=name)
        ws.cell(row=row, column=3, value=text)
        ws.cell(row=row, column=4, value=source)
        for m in range(12):
            c = ws.cell(row=row, column=5 + m, value=round(float(values.iloc[m]), 2))
            c.fill = INPUT_FILL
        ws.cell(row=row, column=17, value=f"=SUM(E{row}:P{row})")
        ws.cell(row=row, column=18, value=round(float(totals["BUD2026"].get(account, 0.0)), 2))
        ws.cell(row=row, column=19, value=round(float(a26.get(account, 0.0)), 2))
        ws.cell(row=row, column=20, value=round(float(totals["BUD2027_DRV"].get(account, 0.0)), 2))
        ws.cell(row=row, column=21, value=round(float(totals["BUD2027_V1"].get(account, 0.0)), 2))
        ws.cell(row=row, column=22, value=f"=Q{row}-T{row}")
        style_row(ws, row, 1, 22, fmt=NUM)
        for m in range(12):
            ws.cell(row=row, column=5 + m).fill = INPUT_FILL
        ws.cell(row=row, column=3).alignment = Alignment(wrap_text=True, vertical="top")
        row += 1
    last = row - 1
    ws.cell(row=row, column=1, value="Total cost center")
    for col in range(5, 23):
        letter = get_column_letter(col)
        ws.cell(row=row, column=col, value=f"=SUM({letter}6:{letter}{last})")
    style_row(ws, row, 1, 22, fill=TOTAL_FILL, bold=True, fmt=NUM)

    ch = d["challenge"][d["challenge"].cost_center == cc]
    row += 3
    ws.cell(row=row, column=1, value="AI challenger (Phase 5)").font = Font(bold=True, size=12, color="0B1F3A")
    row += 1
    if ch.empty:
        ws.cell(row=row, column=1, value="No line of this cost center was changed by the manager: nothing to challenge.")
        ws.cell(row=row, column=1).font = Font(italic=True, color=MUTED)
    else:
        header(ws, row, ["Account", "Line", "Verdict", "Bias found", "Manager's comment", "Reason", "Question to manager",
                         "Driver proposal", "Manager V1", "Accepted"])
        for f in ch.itertuples():
            row += 1
            values = [f.account, f.line_kind, f.verdict, f.bias_type, f.comment, f.reason,
                      f.question_to_manager, f.total_drv, f.total_v1, f.accepted_amount]
            for col, v in enumerate(values, start=1):
                c = ws.cell(row=row, column=col, value=clean(v))
                c.alignment = Alignment(wrap_text=True, vertical="top")
                if col >= 8:
                    c.number_format = NUM
            ws.cell(row=row, column=3).font = Font(bold=True, color=RED if f.verdict == "challenge" else BLUE)
            ws.row_dimensions[row].height = 60

    st = d["standards"]
    st = st[(st.cost_center == cc) & st.kind.isin(["headcount", "machine hours"])]
    if len(st):
        row += 3
        ws.cell(row=row, column=1, value="Drivers").font = Font(bold=True, size=12, color="0B1F3A")
        header(ws, row + 1, ["Driver", "Work center", "Unit", "", *MONTHS, "FY / average"])
        row += 2
        for (kind, wc, unit), g in st.groupby(["kind", st.work_center.fillna(""), "unit"]):
            q = g.groupby("period").quantity.sum().reindex(range(1, 13), fill_value=0.0)
            ws.cell(row=row, column=1, value=kind)
            ws.cell(row=row, column=2, value=wc)
            ws.cell(row=row, column=3, value=unit)
            for m in range(12):
                ws.cell(row=row, column=5 + m, value=round(float(q.iloc[m]), 1))
            ws.cell(row=row, column=17, value=f"=AVERAGE(E{row}:P{row})" if kind == "headcount"
                    else f"=SUM(E{row}:P{row})")
            style_row(ws, row, 1, 17, fmt="#,##0.0;-#,##0.0;-")
            row += 1
    widths(ws, [10, 28, 40, 10, *[10] * 12, 12, 12, 12, 13, 12, 13])
    ws.freeze_panes = "E6"


def challenge(wb, d):
    ws = wb.create_sheet("Challenge")
    title(ws, "AI budget challenger (Phase 5)",
          "Every budget line a manager changed vs the driver proposal, and the challenger's decision. Local currency.")
    cols = ["Cost center", "Name", "Company", "Account", "Line", "Driver proposal", "Manager V1", "Change",
            "Verdict", "Bias found", "Severity", "Reason", "Question to manager", "Accepted", "Saving"]
    header(ws, 4, cols)
    for i, f in enumerate(d["challenge"].itertuples(), start=5):
        values = [f.cost_center, f.cost_center_name, f.company_code, f.account, f.line_kind, f.total_drv, f.total_v1,
                  f"=G{i}-F{i}", f.verdict, f.bias_type, f.severity, f.reason,
                  f.question_to_manager, f.accepted_amount, f"=G{i}-N{i}"]
        for col, v in enumerate(values, start=1):
            c = ws.cell(row=i, column=col, value=clean(v))
            c.alignment = Alignment(wrap_text=True, vertical="top")
            if col in (6, 7, 8, 14, 15):
                c.number_format = NUM
        ws.cell(row=i, column=9).font = Font(bold=True, color=RED if f.verdict == "challenge" else BLUE)
    widths(ws, [11, 22, 9, 9, 7, 13, 13, 12, 11, 18, 9, 50, 50, 13, 12])
    ws.freeze_panes = "C5"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(cols))}{4 + len(d['challenge'])}"


def commentary(wb, c):
    """The management comment of step 6 (commentary.py), as it was published."""
    ws = wb.create_sheet("Commentary")
    title(ws, f"Management comment - {c['month']}", source_line(c["source"], c["model"], c["figures_checked"]))
    row = 4
    labels = [("headline", "Headline"), ("result", "Result"), ("drivers", "What drove it"),
              ("outlook", "Outlook"), ("actions", "Actions")]
    for key, label in labels:
        items = c["comment"][key] if isinstance(c["comment"][key], list) else [c["comment"][key]]
        header(ws, row, [label])
        ws.cell(row=row, column=1).alignment = Alignment(horizontal="left", vertical="center")
        row += 1
        for text in items:
            cell = ws.cell(row=row, column=1, value=text)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.font = Font(bold=key == "headline", color=INK)
            ws.row_dimensions[row].height = 15 * max(1, len(text) // 110 + 1)
            row += 1
        row += 1
    widths(ws, [120])


def reforecast(wb, d):
    ws = wb.create_sheet("Reforecast")
    title(ws, f"Reforecast 6+6 ({FORECAST_VERSION})",
          "Actual January-June + forecast July-December re-driven by what H1 showed. EUR, result sign.")
    header(ws, 4, ["Company", "Budget revenue", "Landing revenue", "Budget result", "Actual H1", "Forecast H2",
                   "Landing result", "Gap vs budget"])
    s = d["rf_summary"]
    s = pd.concat([s[s.company_code != "GROUP"], s[s.company_code == "GROUP"]])
    for i, r in enumerate(s.itertuples(), start=5):
        values = [r.company_code, r.budget_revenue, r.landing_revenue, r.budget_result, r.actual_h1, r.forecast_h2,
                  f"=E{i}+F{i}", f"=G{i}-D{i}"]
        for col, v in enumerate(values, start=1):
            ws.cell(row=i, column=col, value=v)
        style_row(ws, i, 1, 8, fill=TOTAL_FILL if r.company_code == "GROUP" else None,
                  bold=r.company_code == "GROUP", fmt=K)
    row = 5 + len(s) + 2
    ws.cell(row=row, column=1, value="Effects on the H2 result vs budget").font = Font(bold=True, size=12,
                                                                                       color="0B1F3A")
    header(ws, row + 1, ["Company", "Driver", "Effect"])
    row += 2
    for e in d["rf_effects"].itertuples():
        ws.cell(row=row, column=1, value=e.company_code)
        ws.cell(row=row, column=2, value=e.driver)
        c = ws.cell(row=row, column=3, value=e.effect_eur)
        c.number_format = K
        c.font = Font(color=BLUE if e.effect_eur >= 0 else RED)
        row += 1
    row += 2
    ws.cell(row=row, column=1, value="Assumptions (what H1 taught us)").font = Font(bold=True, size=12,
                                                                                    color="0B1F3A")
    header(ws, row + 1, ["Company", "Driver", "Scope", "Budget value", "Latest value", "Factor", "Why"])
    row += 2
    for a in d["rf_assumptions"].itertuples():
        values = [a.company_code, a.driver, a.scope, a.budget_value, a.latest_value, a.factor, a.basis]
        for col, v in enumerate(values, start=1):
            c = ws.cell(row=row, column=col, value=clean(v))
            if col in (4, 5):
                c.number_format = "#,##0.00"
            if col == 6:
                c.number_format = "0.000"
            c.alignment = Alignment(wrap_text=col == 7, vertical="top")
        row += 1
    widths(ws, [10, 24, 22, 15, 15, 15, 15, 60])


def build_book(db_path=DEFAULT_DB_PATH, reports_dir=REPORTS_DIR, generated=None):
    """Write the budget book. Returns its path and the list of sheet names."""
    d = load(db_path)
    as_of = int(d["as_of"].p.iloc[0]) if pd.notna(d["as_of"].p.iloc[0]) else FISCAL_YEAR * 100
    comment = latest_commentary(reports_dir, as_of)          # written by step 6, if it has run
    wb = Workbook()
    cover(wb, d, as_of, generated or datetime.now(), comment)
    summary(wb, d)
    if comment:
        commentary(wb, comment)
    for company in d["companies"].company_code:
        company_pnl(wb, d, company)
    drivers(wb, d)
    for cc in d["cost_centers"].cost_center:
        cost_center(wb, d, cc)
    challenge(wb, d)
    reforecast(wb, d)
    for ws in wb.worksheets:
        ws.page_setup.orientation = "landscape"           # printable: one page wide
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.tabColor = {"Cover": "0B1F3A", "Summary": "257DE0", "Challenge": "EC4647",
                                        "Reforecast": "F47230"}.get(ws.title, "8A8A8A" if ws.title.startswith("CC")
                                                                    else "257DE0")
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / BOOK_NAME
    wb.save(path)
    return path, wb.sheetnames


if __name__ == "__main__":
    try:
        path, sheets = build_book()
    except (FileNotFoundError, duckdb.IOException) as problem:
        print(problem)
        sys.exit(1)
    except PermissionError:
        print(f"Cannot write {REPORTS_DIR / BOOK_NAME}: close it in Excel and run again.")
        sys.exit(1)
    print(f"{len(sheets)} sheets -> {path}")
    print("Open it in Excel: totals are formulas, Excel computes them on opening.")
