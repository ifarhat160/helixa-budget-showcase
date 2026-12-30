"""Step 1 tests: reading the managers' returned workbooks into BUD2027_V1."""
import os
import shutil
import time

import duckdb
import pytest
from openpyxl import load_workbook

from helixa_returns.read_returns import load_returns, read_workbook

FIRST_MONTH = 4      # column D = January
COMMENT = 19


def send_back(workspace, cc, edit=None, name=None):
    """Copy the template of a cost center into the returns folder, after an optional edit(ws, meta)."""
    _, templates, returns, dist = workspace
    file = dist.loc[dist.cost_center == cc, "file"].iloc[0]
    target = returns / (name or file)
    shutil.copy(templates / file, target)
    if edit:
        wb = load_workbook(target)
        meta = {r[0]: r[1] for r in wb["_meta"].iter_rows(values_only=True)}
        edit(wb["Budget"], meta)
        wb.save(target)
    return target


def total(db, table, cc=None):
    con = duckdb.connect(str(db), read_only=True)
    sql = f"SELECT SUM(amount_local) FROM budget.{table}" + (" WHERE cost_center = ?" if cc else "")
    value = con.execute(sql, [cc] if cc else []).fetchone()[0]
    con.close()
    return value


def issues(db):
    con = duckdb.connect(str(db), read_only=True)
    df = con.sql("SELECT * FROM budget.return_issues").df()
    con.close()
    return df


def test_no_returns_v1_equals_drv(workspace):
    db = workspace[0]
    log = load_returns(workspace[2], db_path=db)
    assert log.empty
    assert total(db, "budget_v1") == pytest.approx(total(db, "driver_budget"), abs=0.01)


def test_untouched_template_is_accepted_and_changes_nothing(workspace):
    db = workspace[0]
    send_back(workspace, "490100")
    log = load_returns(workspace[2], db_path=db)
    assert log.status.tolist() == ["accepted"] and log.errors.iloc[0] == 0 and log.warnings.iloc[0] == 0
    assert total(db, "budget_v1", "490100") == pytest.approx(total(db, "driver_budget", "490100"), abs=0.05)


def test_manager_change_flows_into_v1(workspace):
    db = workspace[0]

    def raise_rent(ws, meta):
        row = meta["editable_row:613200"]
        ws.cell(row, FIRST_MONTH).value = ws.cell(row, FIRST_MONTH).value + 1000   # January +1,000
        ws.cell(row, COMMENT).value = "new storage room"

    send_back(workspace, "490100", raise_rent)
    load_returns(workspace[2], db_path=db)
    diff = total(db, "budget_v1", "490100") - total(db, "driver_budget", "490100")
    assert diff == pytest.approx(1000, abs=0.05)
    con = duckdb.connect(str(db), read_only=True)
    row = con.execute("""SELECT change, comment FROM budget.manager_input
                         WHERE cost_center = '490100' AND account = '613200' AND period = 1""").fetchone()
    assert row[0] == pytest.approx(1000, abs=0.01) and row[1] == "new storage room"
    assert con.execute("SELECT COUNT(*) FROM reporting.dim_version WHERE version = 'BUD2027_V1'").fetchone()[0] == 1
    con.close()


def test_new_line_is_added(workspace):
    db = workspace[0]

    def add_training(ws, meta):
        row = next(v for k, v in meta.items() if k.startswith("editable_row:new_"))
        ws.cell(row, 1).value = "622600"
        for m in range(12):
            ws.cell(row, FIRST_MONTH + m).value = 500
        ws.cell(row, COMMENT).value = "ISO 9100 training"

    send_back(workspace, "420200", add_training)
    load_returns(workspace[2], db_path=db)
    diff = total(db, "budget_v1", "420200") - total(db, "driver_budget", "420200")
    assert diff == pytest.approx(6000, abs=0.05)


def test_text_in_amount_rejects_the_file(workspace):
    db = workspace[0]

    def type_text(ws, meta):
        ws.cell(meta["editable_row:613200"], FIRST_MONTH).value = "about 5k"

    send_back(workspace, "490100", type_text)
    log = load_returns(workspace[2], db_path=db)
    assert log.status.tolist() == ["rejected"]
    assert "not a number" in issues(db).message.iloc[0]
    # rejected -> the cost center keeps the driver proposal
    assert total(db, "budget_v1", "490100") == pytest.approx(total(db, "driver_budget", "490100"), abs=0.05)


def test_new_line_without_account_is_an_error(workspace):
    def no_account(ws, meta):
        row = next(v for k, v in meta.items() if k.startswith("editable_row:new_"))
        ws.cell(row, FIRST_MONTH).value = 800

    path = send_back(workspace, "420200", no_account)
    _, _, found = read_workbook(path)
    assert [i["severity"] for i in found] == ["error"] and "no account" in found[0]["message"]


def test_inserted_row_is_detected(workspace):
    def insert_row(ws, meta):
        ws.insert_rows(8)

    path = send_back(workspace, "490100", insert_row)
    _, _, found = read_workbook(path)
    assert any(i["severity"] == "error" and "moved" in i["message"] for i in found)


def test_changed_locked_line_is_ignored_with_warning(workspace):
    db = workspace[0]

    def change_salaries(ws, meta):
        row = next(r for r in range(6, ws.max_row + 1) if ws.cell(r, 1).value == "641000")
        ws.cell(row, FIRST_MONTH).value = ws.cell(row, FIRST_MONTH).value * 2

    send_back(workspace, "490100", change_salaries)
    log = load_returns(workspace[2], db_path=db)
    assert log.status.tolist() == ["accepted"] and log.warnings.iloc[0] == 1
    assert "locked line changed" in issues(db).message.iloc[0]
    assert total(db, "budget_v1", "490100") == pytest.approx(total(db, "driver_budget", "490100"), abs=0.05)


def test_newest_file_wins(workspace):
    db = workspace[0]

    def plus(amount):
        def edit(ws, meta):
            row = meta["editable_row:613200"]
            ws.cell(row, FIRST_MONTH).value = ws.cell(row, FIRST_MONTH).value + amount
        return edit

    old = send_back(workspace, "490100", plus(100), name="old_490100.xlsx")
    new = send_back(workspace, "490100", plus(300), name="new_490100.xlsx")
    now = time.time()
    os.utime(old, (now - 3600, now - 3600))
    os.utime(new, (now, now))
    log = load_returns(workspace[2], db_path=db).set_index("file")
    assert log.loc["old_490100.xlsx", "status"] == "superseded"
    assert log.loc["new_490100.xlsx", "status"] == "accepted"
    diff = total(db, "budget_v1", "490100") - total(db, "driver_budget", "490100")
    assert diff == pytest.approx(300, abs=0.05)


def test_running_twice_gives_the_same_result(workspace):
    db = workspace[0]
    send_back(workspace, "410100")
    load_returns(workspace[2], db_path=db)
    first = total(db, "budget_v1")
    load_returns(workspace[2], db_path=db)
    assert total(db, "budget_v1") == pytest.approx(first, abs=0.01)
