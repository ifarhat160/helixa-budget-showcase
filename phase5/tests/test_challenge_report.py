"""Step 5-6: the html report, the e-mails for the Send robot, and the one command."""
from datetime import date

import pandas as pd
import pytest
from openpyxl import load_workbook

from helixa_challenger import challenger
from helixa_challenger.challenge_report import run as report_run
from helixa_challenger.challenger import run_challenger
from helixa_challenger.evidence import build_evidence
from helixa_challenger.run_phase5 import run as run_phase5
from helixa_returns.robot_setup import SEND_COLUMNS

TEST_CFG = {"test_mode": True, "test_recipient": "me@example.com"}
REAL_CFG = {"test_mode": False}


@pytest.fixture
def findings_db(v1_db, tmp_path, monkeypatch):
    monkeypatch.setattr(challenger, "CACHE_DIR", tmp_path / "llm_cache")
    build_evidence(db_path=v1_db)
    run_challenger(db_path=v1_db, rules_only=True, progress=lambda *_: None)
    return v1_db


def test_report_and_test_mode_mails(findings_db, tmp_path):
    d, mails, note = report_run(db_path=findings_db, deadline=date(2027, 1, 8), cfg=TEST_CFG,
                                outbox=tmp_path / "outbox", report_path=tmp_path / "r.html",
                                summary_path=tmp_path / "none.csv")
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "the controller's challenge" in page and "420100" in page and "one off repeated" in page
    ch = d["findings"][d["findings"].verdict == "challenge"]
    assert list(mails.columns) == SEND_COLUMNS
    assert sorted(mails.cost_center) == sorted(ch.cost_center.unique())          # one e-mail per cost center
    assert set(mails.to) == {"me@example.com"} and "TEST MODE" in note
    assert mails.subject.str.contains(r"\[CHAL2027\]\[\d{6}\]").all()
    assert not mails.subject.str.contains("BUD2027]").any()                      # Collect robot ignores them
    assert not mails.body_html.str.contains("\n").any() and mails.body_html.str.contains("08.01.2027").all()
    saved = pd.read_csv(tmp_path / "outbox" / "challenge_list.csv", dtype=str, encoding="utf-8-sig")
    assert len(saved) == len(mails)
    # the 590100 sheet has its 4 challenged lines and a yellow answer column
    sheet = mails[mails.cost_center == "590100"].attachment.iloc[0]
    ws = load_workbook(sheet)["Questions"]
    assert ws.cell(4, 8).value == "Your answer" and ws.max_row == 4 + 4
    # result after the challenge is better than V1
    assert d["result"]["after challenge"] > d["result"]["BUD2027_V1"]


def test_real_mode_uses_fictional_addresses(findings_db, tmp_path):
    _, mails, _ = report_run(db_path=findings_db, cfg=REAL_CFG, outbox=tmp_path / "o",
                             report_path=tmp_path / "r.html", summary_path=tmp_path / "none.csv")
    assert mails.to.str.endswith("@helixa.example").all()
    assert not mails.subject.str.startswith("[TEST]").any()


def test_no_mails_option(findings_db, tmp_path):
    _, mails, note = report_run(db_path=findings_db, mails=False, report_path=tmp_path / "r.html",
                                summary_path=tmp_path / "none.csv")
    assert mails is None and "skipped" in note


def test_one_command_runs_all_steps(v1_db, answer_key, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(challenger, "CACHE_DIR", tmp_path / "llm_cache")
    findings, d, mails = run_phase5(db_path=v1_db, rules_only=True, key_path=answer_key, cfg=TEST_CFG,
                                    reports_dir=tmp_path / "reports", outbox=tmp_path / "outbox")
    out = capsys.readouterr().out
    assert "1/4" in out and "4/4" in out and "target MET" in out
    assert (tmp_path / "reports" / "challenge_report_2027.html").exists()
    assert (tmp_path / "reports" / "challenger_summary.csv").exists()
    page = (tmp_path / "reports" / "challenge_report_2027.html").read_text(encoding="utf-8")
    assert "Score against the simulated managers" in page
    assert len(mails) == findings[findings.verdict == "challenge"].cost_center.nunique()


def test_one_command_without_answer_key(v1_db, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(challenger, "CACHE_DIR", tmp_path / "llm_cache")
    run_phase5(db_path=v1_db, rules_only=True, key_path=tmp_path / "missing.csv", mails=False,
               reports_dir=tmp_path / "reports")
    assert "skipped" in capsys.readouterr().out
