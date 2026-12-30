"""Step 5: what the challenger found, for people. One html report + one e-mail per manager.

1. reports/challenge_report_2027.html  (open it in your browser)
       KPIs: lines changed, challenged, accepted, money the controller asks back,
             result DRV -> V1 -> V1 after the challenge (k EUR)
       the score of step 4, if reports/challenger_summary.csv exists
       where the AI and the rule checks disagree
       one block per cost center: each line, verdict, budget game, reason, question, amounts
2. outbox/challenge_list.csv  for the Phase 4 UiPath Send robot (same columns as send_list.csv):
       one e-mail per cost center with at least one challenged line,
       the questions in the body, and an Excel sheet attached:
3. outbox/challenges/CHAL2027_<cc>_<name>.xlsx  the questions, with a yellow "Your answer" column

The subject tag is [CHAL2027][410100], NOT [BUD2027]: the Collect robot only picks up
[BUD2027] replies, so a manager's answer to a question never gets mixed with budget files.
Test mode (phase4/config.json) is respected: every e-mail goes to you.

It reads budget.challenge_findings only (and the step 4 summary CSV); never the answer key.

Run:  python -m helixa_challenger.challenge_report
      python -m helixa_challenger.challenge_report --deadline 2027-01-08
      python -m helixa_challenger.challenge_report --no-mails      (only the html report)
"""
import argparse
import html
import re
import sys
from datetime import date, datetime, timedelta

import duckdb
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from helixa_challenger.paths import DEFAULT_DB_PATH, PHASE5_DIR, REPORTS_DIR
from helixa_budget.budget_summary import CSS, table_html                       # noqa: E402  (Phase 3)
from helixa_budget.drivers import get_parameter                                # noqa: E402
from helixa_returns.robot_setup import (SEND_COLUMNS, ConfigError, load_config,  # noqa: E402  (Phase 4)
                                        manager_address)

DEFAULT_REPORT_PATH = REPORTS_DIR / "challenge_report_2027.html"
SUMMARY_PATH = REPORTS_DIR / "challenger_summary.csv"
OUTBOX_DIR = PHASE5_DIR / "outbox"
LOGS_DIR = PHASE5_DIR / "logs"
TAG = "[CHAL2027]"

EXTRA_CSS = """
.cc { border: 1px solid #ddd; border-radius: 8px; padding: 4px 18px 10px; margin: 16px 0; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px; color: #fff; }
.challenge { background: #b3261e; } .accept { background: #2e7d32; }
.q { color: #333; font-style: italic; } .small { color: #666; font-size: 12px; }
"""


def _safe(text):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(text))[:20].strip("_")


def gather(db_path=DEFAULT_DB_PATH, summary_path=SUMMARY_PATH):
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        findings = con.execute("SELECT * FROM budget.challenge_findings ORDER BY line_id").df()
        fx = float(get_parameter(con, "budget_rate_EURUSD_2027", "ALL"))
        res = con.execute("""
            SELECT version, -SUM(amount_eur) FILTER (WHERE account LIKE '7%') AS revenue,
                   SUM(amount_eur) FILTER (WHERE account NOT LIKE '7%' AND account NOT LIKE '9%') AS costs
            FROM (SELECT version, account, amount_eur FROM budget.driver_budget
                  UNION ALL SELECT version, account, amount_eur FROM budget.budget_v1) GROUP BY 1""").df()
    finally:
        con.close()
    findings["saving_eur"] = findings.proposed_saving / findings.currency.map({"EUR": 1.0, "USD": fx}).fillna(1.0)
    result = {r.version: (r.revenue - r.costs) / 1000 for r in res.itertuples()}
    challenged = findings[findings.verdict == "challenge"]
    result["after challenge"] = result.get("BUD2027_V1", 0.0) + challenged.saving_eur.sum() / 1000
    summary = pd.read_csv(summary_path) if summary_path.exists() else None
    return {"findings": findings, "result": result, "summary": summary}


def _line_rows(group):
    rows = []
    for f in group.itertuples():
        badge = f'<span class="badge {f.verdict}">{f.verdict}</span>'
        label = "" if f.bias_type == "none" else html.escape(f.bias_type.replace("_", " "))
        question = f'<div class="q">{html.escape(f.question_to_manager)}</div>' if f.question_to_manager else ""
        comment = html.escape(f.comment) if isinstance(f.comment, str) else "<span class='small'>none</span>"
        rows.append(
            f"<tr><td>{f.account} {html.escape(f.account_name)}<div class='small'>{'new line' if f.line_kind == 'new' else 'existing line'}</div></td>"
            f"<td>{badge}<div class='small'>{label} {'(' + f.severity + ')' if f.verdict == 'challenge' else ''}</div></td>"
            f"<td class='num'>{f.total_drv:,.0f}</td><td class='num'>{f.total_v1:,.0f}</td>"
            f"<td class='num'>{f.accepted_amount:,.0f}</td><td>{comment}</td>"
            f"<td>{html.escape(f.reason)}{question}</td></tr>")
    head = ("<tr><th>Line</th><th>Verdict</th><th>DRV</th><th>V1 (manager)</th><th>Accepted</th>"
            "<th>Manager's comment</th><th>Reason and question</th></tr>")
    return f"<table>{head}{''.join(rows)}</table>"


def render(d):
    f, res = d["findings"], d["result"]
    ch = f[f.verdict == "challenge"]
    kpis = {
        "Lines changed": len(f), "Challenged": len(ch), "Accepted": int((f.verdict == "accept").sum()),
        "Asked back (k EUR)": f"{ch.saving_eur.sum() / 1000:,.0f}",
        "Result DRV (k EUR)": f"{res.get('BUD2027_DRV', 0):,.0f}",
        "Result V1 (k EUR)": f"{res.get('BUD2027_V1', 0):,.0f}",
        "Result after challenge": f"{res['after challenge']:,.0f}",
    }
    kpi_html = "".join(f'<div class="kpi"><b>{v}</b><span>{html.escape(k)}</span></div>' for k, v in kpis.items())
    source = ", ".join(f"{n} {s}" for s, n in f.source.value_counts().items())
    model = ", ".join(sorted(set(f.model.dropna()))) or "none (rule checks only)"
    parts = [
        "<h1>Budget 2027: the controller's challenge</h1>",
        f'<p class="sub">Every line the managers changed (BUD2027_V1 vs driver proposal BUD2027_DRV), '
        f"judged by a local AI model ({html.escape(model)}) with rule checks as hints. Decisions: {source}. "
        f"Generated {datetime.now():%d.%m.%Y %H:%M}. Amounts per line in local currency.</p>",
        f'<div class="kpis">{kpi_html}</div>',
    ]
    if d["summary"] is not None:
        s = d["summary"].rename(columns={
            "method": "Method", "games_found": "Games found", "games": "Games", "lines_found": "Lines found",
            "biased_lines": "Biased lines", "false_alarms": "False alarms", "right_label": "Right label",
            "target_met": "Target met"})
        parts += ["<h2>Score against the simulated managers (step 4)</h2>",
                  "<p>The manager simulator of Phase 4 hid budget games in the returns. The challenger never saw "
                  "the answers; they were only used afterwards to grade it.</p>",
                  table_html(s[[c for c in ["Method", "Games found", "Games", "Lines found", "Biased lines",
                                            "False alarms", "Right label", "Target met"] if c in s]])]
    disagree = f[~f.agree_with_rules]
    parts.append("<h2>Where the AI and the rule checks disagree</h2>")
    parts.append("".join(f'<div class="watch">{html.escape(r.line_id)}: AI {r.verdict}, rules {r.rules_verdict}. '
                         f"{html.escape(r.reason)}</div>" for r in disagree.itertuples())
                 or "<p>Nowhere: both reach the same verdict on every line.</p>")
    parts.append("<h2>Per cost center</h2>")
    for cc, g in f.groupby("cost_center", sort=True):
        n = int((g.verdict == "challenge").sum())
        parts.append(f'<div class="cc"><h3>{cc} {html.escape(g.cost_center_name.iloc[0])} '
                     f'<span class="small">{g.company_code.iloc[0]}, {g.currency.iloc[0]}, '
                     f'{n} of {len(g)} lines challenged</span></h3>{_line_rows(g)}</div>')
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Budget 2027 challenge</title>"
            f"<style>{CSS}{EXTRA_CSS}</style></head><body>{''.join(parts)}</body></html>")


def build_report(db_path=DEFAULT_DB_PATH, report_path=DEFAULT_REPORT_PATH, summary_path=SUMMARY_PATH):
    d = gather(db_path, summary_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render(d), encoding="utf-8")
    return d


# ---------------------------------------------------------------- e-mails for the Send robot
def write_question_sheet(path, cc, name, group, deadline):
    wb = Workbook()
    ws = wb.active
    ws.title = "Questions"
    ws["A1"] = f"Budget 2027 - questions from Finance and controlling - {cc} {name}"
    ws["A1"].font = Font(bold=True, size=13)
    ws["A2"] = f"Please type your answer in the yellow column and reply by {deadline}."
    head = ["Account", "Name", "Driver proposal", "Your budget", "Accepted today", "Your comment",
            "Our question", "Your answer"]
    ws.append([])
    ws.append(head)
    for c in ws[4]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDDDDD")
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for r in group.itertuples():
        ws.append([r.account, r.account_name, round(r.total_drv, 2), round(r.total_v1, 2), round(r.accepted_amount, 2),
                   r.comment if isinstance(r.comment, str) else "", r.question_to_manager, ""])
        ws.cell(ws.max_row, 8).fill = yellow
    for col, width in zip("ABCDEFGH", (10, 26, 15, 15, 15, 30, 60, 45)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=5):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
            if c.column in (3, 4, 5):
                c.number_format = "#,##0"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def mail_body(cc, name, group, deadline):
    cur = group.currency.iloc[0]
    items = "".join(
        f"<li><b>{r.account} {html.escape(r.account_name)}</b>: your budget {r.total_v1:,.0f} {cur}, "
        f"driver proposal {r.total_drv:,.0f}. {html.escape(r.question_to_manager)}</li>" for r in group.itertuples())
    lines = [
        "Hello,", "",
        f"Thank you for the 2027 budget of cost center <b>{cc} {html.escape(name)}</b>.",
        f"Before we consolidate it, we have {len(group)} question(s):",
        f"<ul>{items}</ul>",
        f"<b>Please answer by {deadline}</b>, in the attached sheet (yellow column) or directly in your reply. "
        "Until then we keep the amount shown as 'Accepted today' in the attached sheet.", "",
        "Thank you,", "Finance and controlling, Helixa Aerospace",
    ]
    return "<br>".join(lines)


def build_challenge_mails(cfg, findings, deadline, outbox=OUTBOX_DIR):
    """outbox/challenge_list.csv (+ the attached sheets). Returns the list as a DataFrame."""
    sheets = outbox / "challenges"
    sheets.mkdir(parents=True, exist_ok=True)
    for old in sheets.glob("CHAL2027_*.xlsx"):
        old.unlink()
    rows = []
    ch = findings[findings.verdict == "challenge"]
    for cc, g in ch.groupby("cost_center", sort=True):
        name = g.cost_center_name.iloc[0]
        path = sheets / f"CHAL2027_{cc}_{_safe(name)}.xlsx"
        write_question_sheet(path, cc, name, g, deadline)
        test = "[TEST] " if cfg["test_mode"] else ""
        rows.append(dict(cost_center=cc, to=cfg["test_recipient"] if cfg["test_mode"] else manager_address(cc),
                         subject=f"{test}{TAG}[{cc}] Budget 2027 - controller questions - {name}",
                         body_html=mail_body(cc, name, g, deadline), attachment=str(path.resolve()),
                         deadline=deadline))
    mails = pd.DataFrame(rows, columns=SEND_COLUMNS)
    mails.to_csv(outbox / "challenge_list.csv", index=False, encoding="utf-8-sig")
    return mails


def run(db_path=DEFAULT_DB_PATH, deadline=None, mails=True, cfg=None, outbox=OUTBOX_DIR,
        report_path=DEFAULT_REPORT_PATH, summary_path=SUMMARY_PATH):
    """Report + e-mails. Returns (data, mails DataFrame or None, a message about the e-mails)."""
    d = build_report(db_path, report_path, summary_path)
    if not mails:
        return d, None, "e-mails skipped (--no-mails)"
    try:
        cfg = cfg or load_config()
    except ConfigError as exc:
        return d, None, f"no e-mails: phase4 config problem ({exc})"
    deadline = (deadline or date.today() + timedelta(days=7)).strftime("%d.%m.%Y")
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    m = build_challenge_mails(cfg, d["findings"], deadline, outbox)
    mode = "TEST MODE, every e-mail goes to you" if cfg["test_mode"] else "REAL MODE, fictional manager addresses"
    return d, m, f"{len(m)} e-mails in {outbox / 'challenge_list.csv'} ({mode})"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 5 step 5: html report + e-mails with the controller's questions.")
    parser.add_argument("--deadline", type=date.fromisoformat, help="answer deadline YYYY-MM-DD (default: in 7 days)")
    parser.add_argument("--no-mails", action="store_true", help="only the html report")
    args = parser.parse_args()
    try:
        d, m, note = run(deadline=args.deadline, mails=not args.no_mails)
    except duckdb.CatalogException:
        print("budget.challenge_findings not found: run step 3 first (python -m helixa_challenger.challenger).")
        sys.exit(1)
    r = d["result"]
    print(f"Report: {DEFAULT_REPORT_PATH}")
    print(f"Result k EUR: DRV {r.get('BUD2027_DRV', 0):,.0f} -> V1 {r.get('BUD2027_V1', 0):,.0f} "
          f"-> after challenge {r['after challenge']:,.0f}")
    print(note)
    if m is not None and len(m):
        print(f"First subject: {m.subject.iloc[0]}")
        print("\nNext (UiPath): Send robot with")
        print(f"   in_ListFile = {OUTBOX_DIR / 'challenge_list.csv'}")
        print(f"   in_LogFile  = {LOGS_DIR / 'challenge_log.csv'}")
