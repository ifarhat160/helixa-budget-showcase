"""Step 4 tests: the Excel templates per cost center."""
import duckdb
import pytest
from openpyxl import load_workbook

from helixa_budget.driver_budget import build_driver_budget
from helixa_budget.drivers import load_drivers
from helixa_budget.excel_templates import COL_COMMENT, COL_M1, build_templates, safe_name
from helixa_budget.production_plan import build_production_plan


@pytest.fixture(scope="module")
def built(phase2_db, tmp_path_factory):
    load_drivers(db_path=phase2_db)
    build_production_plan(db_path=phase2_db)
    build_driver_budget(db_path=phase2_db)
    out = tmp_path_factory.mktemp("templates")
    dist = build_templates(db_path=phase2_db, out_dir=out)
    return phase2_db, out, dist


def open_cc(built, cc):
    _, out, dist = built
    file = dist.loc[dist.cost_center == cc, "file"].iloc[0]
    return load_workbook(out / file)


def meta(wb):
    return {r[0]: r[1] for r in wb["_meta"].iter_rows(values_only=True)}


def month_values(ws):
    """All numbers typed in the month columns of the Budget sheet (formulas excluded)."""
    total = 0.0
    for row in ws.iter_rows(min_row=6, min_col=COL_M1, max_col=COL_M1 + 11, values_only=True):
        total += sum(v for v in row if isinstance(v, (int, float)))
    return total


def test_one_file_per_cost_center(built):
    _, out, dist = built
    assert len(dist) == 19
    assert len(list(out.glob("BUD2027_*.xlsx"))) == 19
    assert (out / "_distribution_list.csv").exists()


def test_file_names_have_no_accents_or_spaces():
    assert safe_name("Qualité et CND") == "Qualite_et_CND"
    assert safe_name("Finance et contrôle") == "Finance_et_controle"


def test_sheets_and_hidden_meta(built):
    wb = open_cc(built, "410100")
    assert wb.sheetnames == ["Instructions", "Budget", "Drivers", "Actual 2026", "_meta"]
    assert wb["_meta"].sheet_state == "hidden"
    m = meta(wb)
    assert m["cost_center"] == "410100" and m["version"] == "BUD2027_DRV" and m["currency"] == "EUR"


def test_template_amounts_match_database(built):
    """What the manager sees = the driver budget of that cost center, to the cent."""
    db = built[0]
    con = duckdb.connect(str(db), read_only=True)
    for cc in ("410100", "430100", "510100"):
        expected = con.execute("SELECT SUM(amount_local) FROM budget.driver_budget WHERE cost_center = ?",
                               [cc]).fetchone()[0]
        assert month_values(open_cc(built, cc)["Budget"]) == pytest.approx(expected, abs=1)
    con.close()


def test_us_template_in_dollars(built):
    assert meta(open_cc(built, "510100"))["currency"] == "USD"


def test_driver_rows_locked_n1_rows_open(built):
    ws = open_cc(built, "490100")["Budget"]
    m = meta(open_cc(built, "490100"))
    assert ws.protection.sheet
    rent_row = m["editable_row:613200"]
    assert ws.cell(rent_row, COL_M1).protection.locked is False     # rent can be changed
    salary_row = next(r for r in range(6, ws.max_row + 1) if ws.cell(r, 1).value == "641000")
    assert ws.cell(salary_row, COL_M1).protection.locked is True    # salaries cannot
    assert ws.cell(salary_row, COL_COMMENT).protection.locked is False  # but can be commented


def test_depreciation_is_locked(built):
    m = meta(open_cc(built, "410100"))
    assert "editable_row:681100" not in m


def test_every_template_has_three_new_lines(built):
    for cc in ("410100", "490300", "590100"):
        m = meta(open_cc(built, cc))
        assert sum(k.startswith("editable_row:new_") for k in m) == 3
