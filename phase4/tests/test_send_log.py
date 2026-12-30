"""Step 4 tests: reading the UiPath robot's send log."""
import pandas as pd

from helixa_returns.send_log import read_send_log, send_status


def send_list(tmp_path, ccs=("410100", "410200", "410300")):
    path = tmp_path / "send_list.csv"
    pd.DataFrame({"cost_center": ccs, "to": "me@example.com"}).to_csv(path, index=False, encoding="utf-8-sig")
    return path


def test_no_log_means_nothing_sent(tmp_path):
    status = send_status(send_list(tmp_path), tmp_path / "missing.csv")
    assert set(status.status) == {"not sent"} and status.attempts.sum() == 0


def test_sent_failed_and_not_sent(tmp_path):
    log = tmp_path / "send_log.csv"
    log.write_text("2026-12-15 11:02:13,410100,me@example.com,sent,\n"
                   "2026-12-15 11:02:16,410200,me@example.com,failed,Attachment not found\n", encoding="utf-8")
    status = send_status(send_list(tmp_path), log).set_index("cost_center")
    assert status.loc["410100", "status"] == "sent"
    assert status.loc["410200", "status"] == "failed"
    assert status.loc["410200", "message"] == "Attachment not found"
    assert status.loc["410300", "status"] == "not sent"


def test_second_run_wins(tmp_path):
    log = tmp_path / "send_log.csv"
    log.write_text("timestamp,cost_center,to,status,message\n"
                   "2026-12-15 11:02:16,410200,me@example.com,failed,timeout\n"
                   "2026-12-15 11:30:00,410200,me@example.com,Sent,\n", encoding="utf-8")
    assert len(read_send_log(log)) == 2                     # header line ignored
    status = send_status(send_list(tmp_path), log).set_index("cost_center")
    assert status.loc["410200", "status"] == "sent" and status.loc["410200", "attempts"] == 2
