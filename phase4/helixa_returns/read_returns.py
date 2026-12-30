"""Step 1: read the managers' returned workbooks back into DuckDB (version BUD2027_V1).

A manager receives BUD2027_<cost center>_<name>.xlsx (Phase 3), changes the yellow
cells and e-mails it back. The robot (steps 4-5) saves the attachment in
phase4/returns/. This module reads every file in that folder:

1. Find the hidden _meta sheet: which cost center, which version, and the row of
   every editable line (editable_row:<account> and editable_row:new_<row>).
2. Check the file. Two levels:
     error   -> the whole file is REJECTED, the cost center keeps the DRV budget
                (wrong version, rows moved, text in an amount, new line without account...)
     warning -> the file is accepted, the point is logged
                (a locked line was changed and is ignored, a negative amount...)
3. Build BUD2027_V1 = the driver budget (BUD2027_DRV) in which, for every accepted
   cost center, the yellow lines are replaced by what the manager typed, plus
   the new lines the manager added.

Tables written (schema budget):
    return_log      one row per file: cost center, status, number of errors / warnings
    return_issues   one row per problem found (file, row, account, severity, message)
    manager_input   what the managers typed, month by month, with the DRV amount next to it
    budget_v1       the full budget, version BUD2027_V1, same columns as driver_budget
                    + column 'source' ('drv' = unchanged proposal, 'manager' = returned)

If a cost center sent two files, the most recent one (file date) wins; the older
one is logged as 'superseded'. A cost center that did not answer keeps BUD2027_DRV.
"""
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd
from openpyxl import load_workbook

from helixa_returns.paths import DEFAULT_DB_PATH, RETURNS_DIR

from helixa_budget.drivers import BUDGET_YEAR, get_parameter          # noqa: E402  (Phase 3)
from helixa_budget.excel_templates import COL_ACCOUNT, INPUT_ACCOUNTS  # noqa: E402

VERSION_IN = "BUD2027_DRV"
VERSION_OUT = "BUD2027_V1"
TOLERANCE = 0.01                         # a locked amount may differ by 1 cent (rounding)


def _issue(issues, row, account, severity, message):
    issues.append(dict(row=row, account=account, severity=severity, message=message))


def _cell_value(ws_f, ws_v, row, col):
    """What the manager typed. A formula (=1000*12) is read from the value Excel saved with it."""
    v = ws_f.cell(row, col).value
    if isinstance(v, str) and v.startswith("="):
        v = ws_v.cell(row, col).value
        if v is None:
            return "formula without value"
    return v


def read_workbook(path, drv=None):
    """Read one returned workbook.

    drv: the driver budget per cost center (DataFrame cost_center, line_type, account, period,
         amount), used to check that locked lines were not changed. Optional.
    Returns (meta dict, lines DataFrame, issues list). lines has one row per account and month.
    """
    path = Path(path)
    issues, lines = [], []
    try:
        wb_f = load_workbook(path)                       # formulas as typed
        wb_v = load_workbook(path, data_only=True)       # values Excel calculated
    except Exception as exc:                             # not an Excel file, corrupt...
        _issue(issues, None, None, "error", f"cannot open the file: {exc}")
        return {}, pd.DataFrame(), issues
    if "_meta" not in wb_f.sheetnames or "Budget" not in wb_f.sheetnames:
        _issue(issues, None, None, "error", "not a Helixa budget template (no _meta or Budget sheet)")
        return {}, pd.DataFrame(), issues

    meta = {str(k): v for k, v in wb_f["_meta"].iter_rows(min_col=1, max_col=2, values_only=True) if k}
    meta["cost_center"] = str(meta.get("cost_center", ""))
    if meta.get("version") != VERSION_IN:
        _issue(issues, None, None, "error", f"version is {meta.get('version')}, expected {VERSION_IN}")
    ws_f, ws_v = wb_f["Budget"], wb_v["Budget"]
    first_col = int(meta.get("first_month_column", 4))
    comment_col = int(meta.get("comment_column", 19))
    editable = {k.split(":", 1)[1]: int(v) for k, v in meta.items() if k.startswith("editable_row:")}
    if not editable:
        _issue(issues, None, None, "error", "_meta lists no editable rows")

    for key, row in editable.items():
        is_new = key.startswith("new_")
        account = ws_f.cell(row, COL_ACCOUNT).value
        account = None if account in (None, "") else str(account).strip()
        if not is_new and account != key:
            _issue(issues, row, key, "error",
                   f"row {row} should hold account {key} but holds {account}: rows were added, deleted or moved")
            continue
        months = {}
        for m in range(1, 13):
            v = _cell_value(ws_f, ws_v, row, first_col + m - 1)
            if v is None or v == "":
                v = 0.0
            if isinstance(v, str):
                try:                                     # "1 200,50" typed as text
                    v = float(v.replace(" ", "").replace(" ", "").replace(",", "."))
                except ValueError:
                    _issue(issues, row, account or key, "error", f"month {m}: '{v}' is not a number")
                    continue
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                _issue(issues, row, account or key, "error", f"month {m}: '{v}' is not a number")
                continue
            if v < 0:
                _issue(issues, row, account or key, "warning", f"month {m}: negative amount {v}")
            months[m] = round(float(v), 2)
        if is_new:
            if not any(months.values()):
                continue                                 # empty new line: nothing to read
            if account is None:
                _issue(issues, row, None, "error", "new line has amounts but no account in column A")
                continue
            if account not in INPUT_ACCOUNTS:
                _issue(issues, row, account, "error", f"account {account} is not allowed on a new line")
                continue
        comment = ws_f.cell(row, comment_col).value
        comment = str(comment).strip() if comment not in (None, "") else None
        for m, amount in months.items():
            lines.append(dict(account=account, period=m, amount_local=amount,
                              line_kind="new" if is_new else "n1", comment=comment, row=row))

    if drv is not None:
        _check_locked_rows(ws_f, ws_v, drv[drv.cost_center == meta["cost_center"]], editable, first_col, issues)
    return meta, pd.DataFrame(lines), issues


def _check_locked_rows(ws_f, ws_v, drv, editable, first_col, issues):
    """Locked lines (grey/blue) must still show the driver amounts. A change is ignored, with a warning."""
    editable_rows = set(editable.values())
    editable_n1 = [k for k in editable if not k.startswith("new_")]
    locked = drv[~((drv.line_type == "n1") & drv.account.isin(editable_n1))]
    expected = locked.groupby("account")["amount"].sum()
    found, first_row = {}, {}
    for row in range(1, ws_f.max_row + 1):
        account = ws_f.cell(row, COL_ACCOUNT).value
        if row in editable_rows or account is None or str(account) not in expected.index:
            continue
        account = str(account)
        for m in range(12):
            v = _cell_value(ws_f, ws_v, row, first_col + m)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                found[account] = found.get(account, 0.0) + v
        first_row.setdefault(account, row)
    for account, amount in expected.items():
        total = found.get(account, 0.0)
        if abs(total - amount) > max(TOLERANCE, 0.0001 * abs(amount)):
            _issue(issues, first_row.get(account), account, "warning",
                   f"locked line changed ({total:,.2f} instead of {amount:,.2f}): "
                   "change ignored, the driver amount is kept")


def _received_at(path):
    return datetime.fromtimestamp(Path(path).stat().st_mtime)


def load_returns(returns_dir=RETURNS_DIR, db_path=DEFAULT_DB_PATH, expected_cost_centers=None):
    """Read every *.xlsx in returns_dir and write the budget.return_* tables and budget.budget_v1.

    Returns the return_log DataFrame (one row per file).
    """
    returns_dir = Path(returns_dir)
    files = sorted(p for p in returns_dir.glob("*.xlsx") if not p.name.startswith("~$")) \
        if returns_dir.exists() else []
    con = duckdb.connect(str(db_path))
    try:
        drv_all = con.execute(f"""SELECT * FROM budget.driver_budget WHERE version = '{VERSION_IN}'""").df()
        by_cc = (drv_all[drv_all.cost_center.notna()]
                 .groupby(["cost_center", "line_type", "account", "period"], as_index=False)["amount_local"].sum()
                 .rename(columns={"amount_local": "amount"}))
        known_cc = set(by_cc.cost_center) if expected_cost_centers is None else set(expected_cost_centers)

        log, all_issues, inputs = [], [], []
        for path in files:
            meta, lines, issues = read_workbook(path, drv=by_cc)
            cc = meta.get("cost_center")
            if cc and cc not in known_cc:
                _issue(issues, None, None, "error", f"cost center {cc} is not in the budget")
            n_err = sum(i["severity"] == "error" for i in issues)
            log.append(dict(file=path.name, cost_center=cc or None, received_at=_received_at(path),
                            status="rejected" if n_err else "accepted", errors=n_err,
                            warnings=sum(i["severity"] == "warning" for i in issues),
                            lines_read=len(lines) // 12 if len(lines) else 0))
            for i in issues:
                all_issues.append(dict(file=path.name, cost_center=cc or None, **i))
            if not n_err and len(lines):
                lines = lines.assign(file=path.name, cost_center=cc)
                inputs.append(lines)

        log = pd.DataFrame(log, columns=["file", "cost_center", "received_at", "status", "errors",
                                         "warnings", "lines_read"])
        # two accepted files for one cost center: the newest wins
        acc = log[log.status == "accepted"].sort_values("received_at")
        latest = acc.groupby("cost_center")["file"].last()
        log.loc[(log.status == "accepted") & ~log.file.isin(latest.values), "status"] = "superseded"
        used = set(latest.values)

        issues_df = pd.DataFrame(all_issues, columns=["file", "cost_center", "row", "account", "severity", "message"])
        issues_df["row"] = issues_df["row"].astype("Int64")
        inp = (pd.concat(inputs, ignore_index=True) if inputs else
               pd.DataFrame(columns=["account", "period", "amount_local", "line_kind", "comment", "row",
                                     "file", "cost_center"]))
        inp = inp[inp.file.isin(used)]
        inp = (inp.groupby(["cost_center", "account", "period", "line_kind", "file"], as_index=False, dropna=False)
               .agg(amount_local=("amount_local", "sum"), comment=("comment", "first")))
        drv_n1 = by_cc[by_cc.line_type == "n1"].rename(columns={"amount": "amount_drv"})
        inp = inp.merge(drv_n1[["cost_center", "account", "period", "amount_drv"]],
                        on=["cost_center", "account", "period"], how="left")
        inp["amount_drv"] = inp["amount_drv"].fillna(0.0)

        v1 = build_v1(con, drv_all, inp)
        con.execute("CREATE SCHEMA IF NOT EXISTS budget")
        con.execute("CREATE OR REPLACE TABLE budget.return_log AS SELECT * FROM log")
        con.execute("""CREATE OR REPLACE TABLE budget.return_issues AS
                       SELECT file, cost_center, CAST(row AS INTEGER) AS row, account, severity, message
                       FROM issues_df""")
        con.execute("""CREATE OR REPLACE TABLE budget.manager_input AS
                       SELECT cost_center, account, period, line_kind, amount_local, amount_drv,
                              amount_local - amount_drv AS change, comment, file FROM inp
                       ORDER BY cost_center, account, period""")
        con.execute("CREATE OR REPLACE TABLE budget.budget_v1 AS SELECT * FROM v1")
        con.execute(f"""INSERT INTO reporting.dim_version
                        SELECT '{VERSION_OUT}', 'Budget {BUDGET_YEAR}, after managers'' returns', 'budget'
                        WHERE '{VERSION_OUT}' NOT IN (SELECT version FROM reporting.dim_version)""")
    finally:
        con.close()
    return log


def build_v1(con, drv_all, inp):
    """BUD2027_V1 = DRV lines, with the editable lines of accepted cost centers replaced by the manager input."""
    replaced = inp[inp.line_kind == "n1"][["cost_center", "account"]].drop_duplicates()
    keep = drv_all.merge(replaced.assign(_r=1), on=["cost_center", "account"], how="left")
    keep = keep[~((keep._r == 1) & (keep.line_type == "n1"))].drop(columns="_r")
    keep = keep.assign(version=VERSION_OUT, source="drv")

    cc_info = (drv_all[drv_all.cost_center.notna()]
               .groupby("cost_center", as_index=False)[["company_code", "plant", "local_currency"]].first())
    new = inp.merge(cc_info, on="cost_center", how="left")
    fx = {cc: (1.0 if cur == "EUR" else get_parameter(con, f"budget_rate_EURUSD_{BUDGET_YEAR}", "ALL"))
          for cc, cur in zip(cc_info.cost_center, cc_info.local_currency)}
    new = pd.DataFrame(dict(
        version=VERSION_OUT, company_code=new.company_code, period_key=BUDGET_YEAR * 100 + new.period,
        fiscal_year=BUDGET_YEAR, period=new.period, account=new.account, cost_center=new.cost_center,
        material=None, plant=new.plant, amount_local=new.amount_local.round(2),
        local_currency=new.local_currency,
        amount_eur=(new.amount_local / new.cost_center.map(fx)).round(2),
        quantity=None, unit=None, line_type=new.line_kind,
        driver="manager input" + new.comment.fillna("").map(lambda c: f": {c}" if c else ""),
        source="manager"))
    new = new[new.amount_local != 0]
    out = pd.concat([keep, new.astype({"material": "object", "quantity": "float64", "unit": "object"})],
                    ignore_index=True)
    return out.sort_values(["company_code", "cost_center", "account", "period"], na_position="last")


if __name__ == "__main__":
    # Run: python -m helixa_returns.read_returns [folder]   (default: phase4/returns)
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else RETURNS_DIR
    log = load_returns(folder)
    if log.empty:
        print(f"No .xlsx file in {folder}")
    else:
        print(log.drop(columns="received_at").to_string(index=False))
    con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
    issues = con.sql("SELECT file, row, account, severity, message FROM budget.return_issues").df()
    if len(issues):
        print("\nIssues found")
        print(issues.to_string(index=False))
    print("\nBudget 2027 in k EUR: driver proposal vs after the returns")
    print(con.sql("""
        SELECT version, ROUND(revenue / 1000)::INTEGER AS revenue_k, ROUND(costs / 1000)::INTEGER AS costs_k,
               ROUND((revenue - costs) / 1000)::INTEGER AS result_k
        FROM (SELECT version,
                     -SUM(amount_eur) FILTER (WHERE account LIKE '7%') AS revenue,   -- SAP: revenue is negative
                     SUM(amount_eur) FILTER (WHERE account NOT LIKE '7%' AND account NOT LIKE '9%') AS costs
              FROM (SELECT version, account, amount_eur FROM budget.driver_budget
                    UNION ALL SELECT version, account, amount_eur FROM budget.budget_v1)
              GROUP BY version)
        ORDER BY version DESC""").df().to_string(index=False))
    con.close()
