"""Step 4: one Excel budget template per cost center (19 files).

Each cost center manager receives a workbook pre-filled with the driver budget
(step 3). The manager only fills what has no driver; the rest is locked.

Workbook layout (BUD2027_<cost center>_<name>.xlsx):
    Instructions  who, what, deadline, colour legend
    Budget        one row per account, Jan..Dec + total + 2026 actual + change % + comment
                    grey rows   = calculated from drivers (locked)
                    yellow rows = proposal from 2026, YOU can change the months
                    3 empty yellow rows = new costs (pick the account in the list)
                    blue rows   = internal allocation of machine hours (information)
    Drivers       the numbers behind the grey rows: FTE, machine hours, quantities
    Actual 2026   last year, month by month, for reference
    _meta         hidden: cost center, version, row positions, so Phase 4 can read the files back

Amounts are in the company currency (EUR for FR01, USD for US01): managers think in
their own currency. The sheets are protected WITHOUT password: protection prevents
accidents, it is not security.

Also writes templates/_distribution_list.csv (cost center, responsible, file) for
the Phase 4 automation that e-mails the templates.
"""
import re
from datetime import date

import duckdb
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from helixa_budget.driver_budget import VERSION
from helixa_budget.drivers import BUDGET_YEAR
from helixa_budget.paths import DEFAULT_DB_PATH, PHASE3_DIR

DEFAULT_OUT_DIR = PHASE3_DIR / "templates"
DEADLINE = date(BUDGET_YEAR - 1, 12, 18)   # (G) return date for managers
NEW_LINES = 3                              # empty rows for costs that are not in the proposal
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# accounts a manager may add on a new line (no revenue, no driver-calculated account)
INPUT_ACCOUNTS = ["602100", "606300", "611000", "613200", "615200", "622600", "625100", "626000"]

LOCKED_ACCOUNTS = {"681100"}              # n1 lines the manager may not change (depreciation)

# Budget sheet columns
COL_ACCOUNT, COL_NAME, COL_TYPE = 1, 2, 3
COL_M1 = 4                                  # Jan = column D ... Dec = column O
COL_TOTAL, COL_ACT, COL_CHANGE, COL_COMMENT = 16, 17, 18, 19
FIRST_ROW = 6                               # first account row

FILL = {"header": PatternFill("solid", fgColor="1F3864"), "driver": PatternFill("solid", fgColor="E7E6E6"),
        "n1": PatternFill("solid", fgColor="FFF2CC"), "allocation": PatternFill("solid", fgColor="DDEBF7"),
        "section": PatternFill("solid", fgColor="D9D9D9")}
WHITE_BOLD = Font(bold=True, color="FFFFFF")
BOLD = Font(bold=True)
THIN = Border(bottom=Side(style="thin", color="BFBFBF"))
MONEY = "#,##0;-#,##0;-"
SECTIONS = [("driver", "A. Calculated from drivers and fixed assets (locked: change the driver, not the amount)"),
            ("n1", "B. Your budget: proposal from 2026 actuals + inflation (yellow cells can be changed)"),
            ("allocation", "C. Internal allocation of machine hours (information, not a cost you manage)")]


def safe_name(text):
    """'Qualité et CND' -> 'Qualite_et_CND' (file names without accents or spaces)."""
    text = text.translate(str.maketrans("àâäéèêëîïôöùûüçÀÂÉÈÊÎÔÛÇ/", "aaaeeeeiioouuucAAEEEIOUC-"))
    return re.sub(r"[^A-Za-z0-9-]+", "_", text).strip("_")


def load_data(con):
    """Everything the templates need, as DataFrames."""
    q = lambda sql: con.execute(sql).df()      # noqa: E731
    return {
        "cost_centers": q("""SELECT c.cost_center, c.cost_center_name, c.company_code, c.category,
                                    c.responsible, co.currency
                             FROM reporting.dim_cost_center c JOIN reporting.dim_company co USING (company_code)
                             ORDER BY c.cost_center"""),
        "accounts": q("SELECT account, account_name FROM reporting.dim_account"),
        "budget": q(f"""SELECT cost_center, line_type, account, period, SUM(amount_local) AS amount
                        FROM budget.driver_budget WHERE cost_center IS NOT NULL
                        GROUP BY ALL"""),
        "actual": q(f"""SELECT cost_center, account, period, SUM(amount_local) AS amount
                        FROM reporting.fact_actuals
                        WHERE fiscal_year = {BUDGET_YEAR - 1} AND dq_status = 'ok' AND cost_center IS NOT NULL
                        GROUP BY ALL"""),
        "detail": q("""SELECT cost_center, account, material, unit, SUM(quantity) AS quantity,
                              SUM(amount_local) AS amount, FIRST(driver ORDER BY period) AS example_january
                       FROM budget.driver_budget WHERE cost_center IS NOT NULL AND line_type <> 'n1'
                       GROUP BY ALL ORDER BY account, material"""),
        "fte": q("SELECT cost_center, fte FROM drivers.headcount"),
        "hours": q("""SELECT cost_center, work_center, period_key % 100 AS period, SUM(hours) AS hours
                      FROM budget.machine_hours GROUP BY ALL"""),
    }


def header_row(ws, row, labels, widths=None):
    for col, label in enumerate(labels, start=1):
        cell = ws.cell(row, col, label)
        cell.fill, cell.font = FILL["header"], WHITE_BOLD
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    if widths:
        for col, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(col)].width = w


def budget_sheet(wb, cc, data, names):
    """The main sheet. Returns {account: row} of the editable rows (for _meta)."""
    ws = wb.create_sheet("Budget")
    ws["A1"] = f"Budget {BUDGET_YEAR}: {cc.cost_center} {cc.cost_center_name} ({cc.company_code})"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Amounts in {cc.currency}. Costs are positive. Version {VERSION}. Return by {DEADLINE:%d.%m.%Y}."
    ws["A3"] = "Only the yellow cells can be changed. Explain every change in the Comment column."
    header_row(ws, 5, ["Account", "Account name", "Type", *MONTHS, f"Total {BUDGET_YEAR}",
                       f"Actual {BUDGET_YEAR - 1}", "Change %", "Comment"],
               [10, 34, 10] + [10] * 12 + [12, 12, 9, 40])
    ws.row_dimensions[5].height = 30

    bud = data["budget"][data["budget"].cost_center == cc.cost_center].copy()
    # depreciation comes from the fixed asset register, not from the manager: show it as locked
    bud.loc[bud.account.isin(LOCKED_ACCOUNTS), "line_type"] = "driver"
    act = data["actual"][data["actual"].cost_center == cc.cost_center]
    act_by_account = act.groupby("account")["amount"].sum()
    row, editable, total_rows = FIRST_ROW, {}, []

    def money_row(r, account, line_type, months, open_):
        ws.cell(r, COL_ACCOUNT, account)
        ws.cell(r, COL_NAME, names.get(account, "") if account else "(new line: pick the account in column A)")
        ws.cell(r, COL_TYPE, line_type)
        for m in range(1, 13):
            c = ws.cell(r, COL_M1 + m - 1, round(float(months.get(m, 0.0)), 2) if months is not None else None)
            c.number_format = MONEY
        first, last = get_column_letter(COL_M1), get_column_letter(COL_M1 + 11)
        ws.cell(r, COL_TOTAL, f"=SUM({first}{r}:{last}{r})").number_format = MONEY
        ws.cell(r, COL_ACT, round(float(act_by_account.get(account, 0.0)), 2) if account else None).number_format = MONEY
        t, a = get_column_letter(COL_TOTAL), get_column_letter(COL_ACT)
        ws.cell(r, COL_CHANGE, f'=IF(N({a}{r})=0,"",{t}{r}/{a}{r}-1)').number_format = "0.0%"
        for col in range(1, COL_COMMENT + 1):
            cell = ws.cell(r, col)
            cell.fill, cell.border = FILL[line_type if line_type in FILL else "n1"], THIN
        for col in ([COL_ACCOUNT] if account is None else []) + list(range(COL_M1, COL_M1 + 12)) + [COL_COMMENT]:
            if open_ or col == COL_COMMENT:
                ws.cell(r, col).protection = Protection(locked=False)
        if not open_:   # locked rows: months are not yellow
            for col in range(COL_M1, COL_M1 + 12):
                ws.cell(r, col).protection = Protection(locked=True)

    for line_type, title in SECTIONS:
        lines = bud[bud.line_type == line_type]
        if lines.empty and line_type == "allocation":
            continue
        ws.cell(row, 1, title).font = BOLD
        for col in range(1, COL_COMMENT + 1):
            ws.cell(row, col).fill = FILL["section"]
        row += 1
        start = row
        for account, grp in lines.groupby("account"):
            money_row(row, account, line_type, grp.set_index("period")["amount"], open_=(line_type == "n1"))
            if line_type == "n1":
                editable[account] = row
            row += 1
        if line_type == "n1":
            for _ in range(NEW_LINES):
                money_row(row, None, "new", None, open_=True)
                editable[f"new_{row}"] = row
                row += 1
            dv = DataValidation(type="list", formula1='"' + ",".join(INPUT_ACCOUNTS) + '"', allow_blank=True)
            ws.add_data_validation(dv)
            dv.add(f"A{row - NEW_LINES}:A{row - 1}")
        if row > start:
            ws.cell(row, COL_NAME, "Subtotal").font = BOLD
            for col in list(range(COL_M1, COL_M1 + 14)):
                L = get_column_letter(col)
                ws.cell(row, col, f"=SUM({L}{start}:{L}{row - 1})").number_format = MONEY
                ws.cell(row, col).font = BOLD
            total_rows.append(row)
            row += 2

    ws.cell(row, COL_NAME, f"TOTAL COST CENTER {cc.cost_center}").font = Font(bold=True, size=12)
    for col in range(COL_M1, COL_M1 + 14):
        L = get_column_letter(col)
        ws.cell(row, col, "=" + "+".join(f"{L}{r}" for r in total_rows) if total_rows else 0).number_format = MONEY
        ws.cell(row, col).font = BOLD
    ws.freeze_panes = ws.cell(FIRST_ROW, COL_M1)
    ws.protection.sheet = True                 # no password: avoids accidents only
    ws.protection.formatColumns = False        # managers may still widen columns
    return editable, row


def drivers_sheet(wb, cc, data):
    ws = wb.create_sheet("Drivers")
    ws["A1"] = f"What the grey lines are based on: {cc.cost_center} {cc.cost_center_name}"
    ws["A1"].font = Font(bold=True, size=13)
    fte = data["fte"].loc[data["fte"].cost_center == cc.cost_center, "fte"]
    ws["A3"], ws["B3"] = "Headcount 2027 (FTE)", float(fte.iloc[0]) if len(fte) else 0.0
    ws["A3"].font = BOLD
    row = 5
    hours = data["hours"][data["hours"].cost_center == cc.cost_center]
    if not hours.empty:
        header_row(ws, row, ["Machine hours", *MONTHS, "Total"])
        row += 1
        for wc, grp in hours.groupby("work_center"):
            by_m = grp.set_index("period")["hours"]
            ws.cell(row, 1, wc)
            for m in range(1, 13):
                ws.cell(row, 1 + m, round(float(by_m.get(m, 0.0)), 1)).number_format = "#,##0"
            ws.cell(row, 14, f"=SUM(B{row}:M{row})").number_format = "#,##0"
            row += 1
        row += 1
    header_row(ws, row, ["Account", "Material", "Unit", "Quantity 2027", "Amount 2027", "How it is calculated (January)"])
    row += 1
    for r in data["detail"][data["detail"].cost_center == cc.cost_center].itertuples():
        ws.cell(row, 1, r.account)
        ws.cell(row, 2, r.material if isinstance(r.material, str) else "")
        ws.cell(row, 3, r.unit if isinstance(r.unit, str) else "")
        ws.cell(row, 4, round(float(r.quantity), 1) if pd.notna(r.quantity) else None).number_format = "#,##0.0"
        ws.cell(row, 5, round(float(r.amount), 2)).number_format = MONEY
        ws.cell(row, 6, r.example_january)
        row += 1
    for col, w in zip("ABCDEFGHIJKLMN", [16, 14, 8, 13, 13, 45] + [9] * 8):
        ws.column_dimensions[col].width = w
    ws.protection.sheet = True


def actual_sheet(wb, cc, data, names):
    ws = wb.create_sheet(f"Actual {BUDGET_YEAR - 1}")
    ws["A1"] = f"Actual {BUDGET_YEAR - 1} (SAP, rows flagged by data quality excluded), {cc.currency}"
    ws["A1"].font = Font(bold=True, size=13)
    header_row(ws, 3, ["Account", "Account name", *MONTHS, "Total"], [10, 34] + [10] * 13)
    row = 4
    act = data["actual"][data["actual"].cost_center == cc.cost_center]
    for account, grp in act.groupby("account"):
        by_m = grp.set_index("period")["amount"]
        ws.cell(row, 1, account)
        ws.cell(row, 2, names.get(account, ""))
        for m in range(1, 13):
            ws.cell(row, 2 + m, round(float(by_m.get(m, 0.0)), 2)).number_format = MONEY
        ws.cell(row, 15, f"=SUM(C{row}:N{row})").number_format = MONEY
        row += 1
    ws.protection.sheet = True


def instructions_sheet(wb, cc):
    ws = wb.active
    ws.title = "Instructions"
    lines = [
        (f"Helixa Aerospace: budget {BUDGET_YEAR}", Font(bold=True, size=16)),
        ("", None),
        (f"Cost center: {cc.cost_center} {cc.cost_center_name}", BOLD),
        (f"Company: {cc.company_code}   Currency: {cc.currency}   Responsible: {cc.responsible}", None),
        (f"Please return this file by {DEADLINE:%d.%m.%Y}.", BOLD),
        ("", None),
        ("How to fill in", BOLD),
        ("1. Go to the Budget sheet. Grey lines are calculated from drivers (volumes, headcount, machine hours).", None),
        ("   If a driver is wrong (e.g. headcount), tell finance in the Comment column; do not change the amount.", None),
        ("2. Yellow lines are a proposal: your 2026 actual, cleaned of one-offs, plus inflation. Change the months if needed.", None),
        ("3. A new cost? Use an empty yellow line: pick the account in column A, then type the months.", None),
        ("4. Explain every change of more than 5% in the Comment column. Unexplained increases will be challenged.", None),
        ("5. Do not add, delete or move rows or sheets: the file is read back automatically.", None),
        ("", None),
        ("Colours", BOLD),
        ("Grey = calculated, locked   Yellow = your input   Blue = internal allocation (information)", None),
    ]
    for i, (text, font) in enumerate(lines, start=1):
        ws.cell(i, 1, text)
        if font:
            ws.cell(i, 1).font = font
    ws.column_dimensions["A"].width = 110


def meta_sheet(wb, cc, editable, total_row):
    ws = wb.create_sheet("_meta")
    rows = [("cost_center", cc.cost_center), ("company_code", cc.company_code), ("currency", cc.currency),
            ("version", VERSION), ("fiscal_year", BUDGET_YEAR), ("generated_on", date.today().isoformat()),
            ("first_month_column", COL_M1), ("comment_column", COL_COMMENT), ("total_row", total_row)]
    rows += [(f"editable_row:{k}", v) for k, v in editable.items()]
    for i, (k, v) in enumerate(rows, start=1):
        ws.cell(i, 1, k)
        ws.cell(i, 2, v)
    ws.sheet_state = "hidden"


def build_templates(db_path=DEFAULT_DB_PATH, out_dir=DEFAULT_OUT_DIR):
    """Write one workbook per cost center + _distribution_list.csv. Returns the distribution list."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        data = load_data(con)
    finally:
        con.close()
    out_dir.mkdir(parents=True, exist_ok=True)
    names = dict(zip(data["accounts"].account, data["accounts"].account_name))
    dist = []
    for cc in data["cost_centers"].itertuples():
        wb = Workbook()
        instructions_sheet(wb, cc)
        editable, total_row = budget_sheet(wb, cc, data, names)
        drivers_sheet(wb, cc, data)
        actual_sheet(wb, cc, data, names)
        meta_sheet(wb, cc, editable, total_row)
        wb.active = 1                                  # open on the Budget sheet
        file = f"BUD{BUDGET_YEAR}_{cc.cost_center}_{safe_name(cc.cost_center_name)}.xlsx"
        wb.save(out_dir / file)
        dist.append(dict(cost_center=cc.cost_center, cost_center_name=cc.cost_center_name,
                         company_code=cc.company_code, responsible=cc.responsible, file=file,
                         deadline=DEADLINE.isoformat()))
    dist = pd.DataFrame(dist)
    dist.to_csv(out_dir / "_distribution_list.csv", index=False, encoding="utf-8-sig")  # utf-8-sig: Excel shows accents
    return dist


if __name__ == "__main__":
    # Run: python -m helixa_budget.excel_templates   (after driver_budget)
    dist = build_templates()
    print(f"{len(dist)} templates written to {DEFAULT_OUT_DIR}")
    print(dist[["cost_center", "responsible", "file"]].to_string(index=False))
