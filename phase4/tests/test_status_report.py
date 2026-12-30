"""Step 6 tests: the campaign status page."""
from helixa_returns.manager_simulator import simulate
from helixa_returns.read_returns import load_returns
from helixa_returns.status_report import build_status_report


def test_status_report_after_simulated_campaign(workspace, tmp_path):
    db, templates, returns, _ = workspace
    simulate(template_dir=templates, out_dir=returns, key_path=tmp_path / "key.csv", db_path=db)
    load_returns(returns, db_path=db)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "send_log.csv").write_text("2026-12-15 11:00:00,410100,me@example.com,sent,\n"
                                       "2026-12-15 11:00:02,410200,me@example.com,failed,timeout\n", encoding="utf-8")
    (logs / "followup_log.csv").write_text("2026-12-16 09:00:00,420200,me@example.com,sent,\n", encoding="utf-8")
    report = tmp_path / "report.html"
    d = build_status_report(db_path=db, logs_dir=logs, template_dir=templates, report_path=report)

    assert d["kpis"] == {"E-mails sent": 1, "Files received": 18, "Accepted": 17, "Rejected": 1, "Missing": 1,
                         "Follow-ups sent": 1}
    status = d["status"].set_index("Cost center")
    assert status.loc["420200", "File"] == "missing" and status.loc["420200", "Follow-ups"] == 1
    assert status.loc["490300", "Errors"] == 1
    assert status.loc["410200", "E-mail sent"] == "failed"
    assert round(d["result"]["BUD2027_DRV"] - d["result"]["BUD2027_V1"]) > 300      # managers cost ~318 k
    # changes > 5% without comment: unexplained fees line, rounding up, padding (not the honest changes)
    flagged = set(d["no_comment"].cost_center)
    assert {"410100", "520100", "490400"} <= flagged and not {"490200", "410300", "520200"} & flagged
    page = report.read_text(encoding="utf-8")
    assert "To chase" in page and "420200" in page
