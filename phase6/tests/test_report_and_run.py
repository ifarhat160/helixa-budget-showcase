"""Step 6: the html + Excel pack and the one-command run."""
import shutil

import duckdb
from openpyxl import load_workbook

from helixa_variance.run_phase6 import run
from helixa_variance.variance_report import build_report


def test_run_phase6_end_to_end(budget_db_master, tmp_path):
    db = tmp_path / "test.duckdb"
    shutil.copy(budget_db_master, db)
    exports = tmp_path / "sap_exports_2027"
    reports = tmp_path / "reports"
    summ = run(db_path=db, export_dir=exports, key_path=exports / "_manifest" / "key.csv", reports_dir=reports)
    assert "GROUP" in set(summ.company_code)
    html = (reports / "variance_report_2027_06.html").read_text(encoding="utf-8")
    for text in ("Budget -> actual result", "<svg", "Top causes", "RF2027_6P6", "9/9", "HX-1101"):
        assert text in html, text
    wb = load_workbook(reports / "variance_pack_2027_06.xlsx", read_only=True)
    assert {"Full year", "Bridge", "Top causes", "Detail", "RF assumptions", "Score"} <= set(wb.sheetnames)
    con = duckdb.connect(str(db), read_only=True)
    n = con.execute("SELECT COUNT(*) FROM reporting.fact_budget WHERE version = 'RF2027_6P6'").fetchone()[0]
    con.close()
    assert n > 0


def test_report_without_scorecard(actuals_db, tmp_path):
    from helixa_variance.bridge import run_bridge
    from helixa_variance.reforecast import run_reforecast
    from helixa_variance.variance import run_variance
    run_variance(db_path=actuals_db)
    run_bridge(db_path=actuals_db)
    run_reforecast(db_path=actuals_db)
    html_path, xlsx_path, _ = build_report(db_path=actuals_db, reports_dir=tmp_path)
    html = html_path.read_text(encoding="utf-8")
    assert "Planted events found" not in html and "Score vs the planted" not in html
    assert "Score" not in load_workbook(xlsx_path, read_only=True).sheetnames
