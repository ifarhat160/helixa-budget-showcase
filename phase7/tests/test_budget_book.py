"""Step 5: the Excel budget book."""
import duckdb
import pytest
from openpyxl import load_workbook

from helixa_cockpit.budget_book import BOOK_NAME, build_book


@pytest.fixture(scope="module")
def book(cockpit_db_master, tmp_path_factory):
    out = tmp_path_factory.mktemp("book")
    path, sheets = build_book(db_path=cockpit_db_master, reports_dir=out)
    return path, sheets, load_workbook(path)


def test_sheets(book, cockpit_db_master):
    path, sheets, _ = book
    assert path.name == BOOK_NAME
    with duckdb.connect(str(cockpit_db_master), read_only=True) as con:
        ccs = [r[0] for r in con.execute("SELECT cost_center FROM reporting.dim_cost_center ORDER BY 1").fetchall()]
    assert sheets == ["Cover", "Summary", "P&L FR01", "P&L US01", "Drivers", *[f"CC {c}" for c in ccs],
                      "Challenge", "Reforecast"]


def test_cover_links_to_every_sheet(book):
    _, sheets, wb = book
    links = {c.hyperlink.location for row in wb["Cover"].iter_rows() for c in row if c.hyperlink}
    assert {f"'{s}'!A1" for s in sheets[1:]} <= links


def month_values(ws, first_col, last_col, label_col=1, stop="Result"):
    """Sum of the typed numbers (not the formulas) of the detail rows."""
    total = 0.0
    for row in ws.iter_rows(min_row=5):
        if row[label_col - 1].value == stop:
            break
        if row[0].fill.fgColor.rgb.endswith("E8F0FB"):        # line subtotal rows hold formulas
            continue
        total += sum(c.value for c in row[first_col - 1:last_col] if isinstance(c.value, (int, float)))
    return total


def test_company_pnl_months_add_up_to_the_budget(book, cockpit_db_master):
    _, _, wb = book
    with duckdb.connect(str(cockpit_db_master), read_only=True) as con:
        for company in ("FR01", "US01"):
            expected = -con.execute("SELECT SUM(amount_local) FROM budget.budget_final WHERE company_code = ?",
                                    [company]).fetchone()[0]
            assert month_values(wb[f"P&L {company}"], 3, 14) == pytest.approx(expected, abs=5)


def test_cost_center_sheets_add_up_to_the_budget(book, cockpit_db_master):
    _, sheets, wb = book
    with duckdb.connect(str(cockpit_db_master), read_only=True) as con:
        expected = dict(con.execute("SELECT cost_center, SUM(amount_local) FROM budget.budget_final "
                                    "WHERE cost_center IS NOT NULL GROUP BY 1").fetchall())
        removed = con.execute("SELECT COUNT(*) FROM budget.challenge_findings WHERE accepted_amount = 0").fetchone()[0]
    for cc, amount in expected.items():
        ws = wb[f"CC {cc}"]
        assert month_values(ws, 5, 16, stop="Total cost center") == pytest.approx(amount, abs=5), cc
    # a line removed by the challenge still shows (0 in FINAL, its V1 amount next to it)
    texts = [c.value for s in sheets if s.startswith("CC ") for row in wb[s].iter_rows() for c in row
             if c.value == "not in the final budget"]
    assert removed == 0 or texts


def test_totals_are_formulas_and_challenge_is_complete(book, cockpit_db_master):
    _, _, wb = book
    ws = wb["P&L FR01"]
    assert str(ws.cell(row=6, column=15).value).startswith("=SUM(C6:N6)")
    with duckdb.connect(str(cockpit_db_master), read_only=True) as con:
        n = con.execute("SELECT COUNT(*) FROM budget.challenge_findings").fetchone()[0]
    rows = [r for r in wb["Challenge"].iter_rows(min_row=5, values_only=True) if r[0]]
    assert len(rows) == n
    assert all(v != "nan" for r in rows for v in r)


def test_reforecast_and_summary(book, cockpit_db_master):
    _, _, wb = book
    with duckdb.connect(str(cockpit_db_master), read_only=True) as con:
        casc = dict(con.execute("SELECT version, result_k_eur FROM budget.budget_cascade").fetchall())
    ws = wb["Summary"]
    assert ws["A8"].value.startswith("4 Approved budget")
    assert (ws["B8"].value + ws["C8"].value) / 1000 == pytest.approx(casc["BUD2027_FINAL"], abs=0.01)
    companies = [r[0] for r in wb["Reforecast"].iter_rows(min_row=5, max_row=7, values_only=True)]
    assert companies == ["FR01", "US01", "GROUP"]


def test_missing_database_is_explained(tmp_path):
    with pytest.raises(FileNotFoundError, match="Run Phases 2 to 6"):
        build_book(db_path=tmp_path / "none.duckdb", reports_dir=tmp_path)
