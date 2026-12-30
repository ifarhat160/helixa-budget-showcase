"""Step 6a: the budget campaign status page (one html file to open in your browser).

What a controller wants to see on return day:
1. Where are we?             sent / returned / accepted / rejected / missing, follow-ups sent
2. Who did what?             one line per cost center: e-mail sent, reply collected, file status,
                             errors and warnings, follow-up, budget change DRV -> V1
3. What did the managers change?   per account, and the lines changed by more than 5%
                             WITHOUT a comment (the template asked for one)
4. What does it cost?        result DRV vs V1 in k EUR

It only reads what the robots and Python wrote (logs/*.csv and the database).
It does NOT read the simulator's answer key: judging the biases is the job of the
Phase 5 AI challenger, not of this report.
"""
import html
from datetime import datetime

import duckdb
import pandas as pd

from helixa_returns.paths import DEFAULT_DB_PATH, PHASE4_DIR, TEMPLATE_DIR
from helixa_returns.send_log import read_send_log

from helixa_budget.budget_summary import CSS, table_html   # noqa: E402  (Phase 3 look and feel)
from helixa_budget.drivers import get_parameter            # noqa: E402

DEFAULT_REPORT_PATH = PHASE4_DIR / "reports" / "returns_status_2027.html"
COMMENT_THRESHOLD = 0.05      # the template asks for a comment above 5%
# costs only: no revenue (7...) and no internal allocation (9...), which nets machine cost centers below 0
COSTS = "AND account NOT LIKE '7%' AND account NOT LIKE '9%'"


def _last_status(log):
    """Last line per cost center of a robot log -> {cost_center: status}."""
    if log.empty:
        return {}
    last = log.sort_values("timestamp", kind="stable").groupby("cost_center").tail(1)
    return dict(zip(last.cost_center, last.status))


def gather(db_path=DEFAULT_DB_PATH, logs_dir=PHASE4_DIR / "logs", template_dir=TEMPLATE_DIR):
    dist = pd.read_csv(template_dir / "_distribution_list.csv", dtype=str, encoding="utf-8-sig")
    sent = _last_status(read_send_log(logs_dir / "send_log.csv"))
    collected = _last_status(read_send_log(logs_dir / "collect_log.csv"))
    followed = read_send_log(logs_dir / "followup_log.csv")
    followed = followed[followed.status == "sent"].groupby("cost_center").size().to_dict() if len(followed) else {}

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        q = lambda sql: con.sql(sql).df()      # noqa: E731
        fx = get_parameter(con.cursor(), "budget_rate_EURUSD_2027", "ALL")     # USD per EUR (1.15)
        to_eur = f"(CASE WHEN c.company_code = 'US01' THEN 1 / {fx} ELSE 1 END)"
        log = q("SELECT * FROM budget.return_log")
        by_cc = q(f"""SELECT d.cost_center, d.drv, v.v1, d.currency FROM
                       (SELECT cost_center, SUM(amount_local) AS drv, FIRST(local_currency) AS currency
                        FROM budget.driver_budget WHERE cost_center IS NOT NULL {COSTS} GROUP BY 1) d
                     JOIN (SELECT cost_center, SUM(amount_local) AS v1 FROM budget.budget_v1
                           WHERE cost_center IS NOT NULL {COSTS} GROUP BY 1) v USING (cost_center)""")
        result = q("""SELECT version, -SUM(amount_eur) FILTER (WHERE account LIKE '7%') AS revenue,
                             SUM(amount_eur) FILTER (WHERE account NOT LIKE '7%' AND account NOT LIKE '9%') AS costs
                      FROM (SELECT version, account, amount_eur FROM budget.driver_budget
                            UNION ALL SELECT version, account, amount_eur FROM budget.budget_v1) GROUP BY 1""")
        by_account = q(f"""SELECT a.account, a.account_name,
                                  SUM(m.amount_drv * {to_eur}) / 1000 AS drv_k_eur,
                                  SUM(m.change * {to_eur}) / 1000 AS change_k_eur
                          FROM budget.manager_input m
                          JOIN reporting.dim_account a USING (account)
                          JOIN reporting.dim_cost_center c USING (cost_center)
                          GROUP BY ALL HAVING ABS(SUM(m.change)) > 0.5 ORDER BY change_k_eur DESC""")
        no_comment = q(f"""SELECT cost_center, account, line_kind, SUM(amount_drv) AS drv, SUM(amount_local) AS returned,
                                  SUM(change) AS change
                           FROM budget.manager_input
                           GROUP BY cost_center, account, line_kind
                           HAVING ABS(SUM(change)) > {COMMENT_THRESHOLD} * GREATEST(ABS(SUM(amount_drv)), 1)
                              AND COUNT(comment) = 0
                           ORDER BY ABS(SUM(change)) DESC""")
        issues = q("SELECT cost_center, severity, COUNT(*) AS n FROM budget.return_issues GROUP BY ALL")
    finally:
        con.close()

    latest = (log[log.status != "superseded"].sort_values("received_at").groupby("cost_center").tail(1)
              .set_index("cost_center"))
    n_issue = lambda cc, sev: int(issues.loc[(issues.cost_center == cc) & (issues.severity == sev), "n"].sum())  # noqa: E731
    money = by_cc.set_index("cost_center")
    rows = []
    for r in dist.itertuples():
        cc = r.cost_center
        file_status = latest.loc[cc, "status"] if cc in latest.index else "missing"
        drv = float(money.loc[cc, "drv"]) if cc in money.index else 0.0
        v1 = float(money.loc[cc, "v1"]) if cc in money.index else 0.0
        rows.append({"Cost center": cc, "Name": r.cost_center_name, "Co.": r.company_code,
                     "E-mail sent": sent.get(cc, "-"), "Reply collected": collected.get(cc, "-"),
                     "File": file_status, "Errors": n_issue(cc, "error"), "Warnings": n_issue(cc, "warning"),
                     "Follow-ups": followed.get(cc, 0),
                     "Costs DRV": drv, "Costs V1": v1, "Change": v1 - drv,
                     "Change %": f"{(v1 / drv - 1):+.1%}" if drv else ""})
    status = pd.DataFrame(rows)
    counts = status.File.value_counts()
    res = result.set_index("version")
    return dict(status=status, by_account=by_account, no_comment=no_comment,
                kpis={"E-mails sent": sum(v == "sent" for v in sent.values()),
                      "Files received": int(len(latest)),
                      "Accepted": int(counts.get("accepted", 0)),
                      "Rejected": int(counts.get("rejected", 0)),
                      "Missing": int(counts.get("missing", 0)),
                      "Follow-ups sent": int(sum(followed.values()))},
                result={v: (res.loc[v, "revenue"] - res.loc[v, "costs"]) / 1000 for v in res.index})


def render(d):
    k, res = d["kpis"], d["result"]
    drv, v1 = res.get("BUD2027_DRV", 0.0), res.get("BUD2027_V1", 0.0)
    kpis = "".join(f'<div class="kpi"><b>{v}</b><span>{html.escape(n)}</span></div>' for n, v in k.items())
    kpis += (f'<div class="kpi"><b>{v1:,.0f} k</b><span>Result V1 (EUR), DRV {drv:,.0f} k</span></div>'
             f'<div class="kpi"><b>{v1 - drv:+,.0f} k</b><span>Managers\' effect on the result</span></div>')
    to_chase = d["status"][d["status"].File.isin(["missing", "rejected"])]
    chase = "".join(f'<div class="watch">{html.escape(r["Cost center"])} {html.escape(r["Name"])}: '
                    f'{"no file received" if r["File"] == "missing" else "file rejected, correction requested"}'
                    f' ({r["Follow-ups"]} follow-up e-mail(s) sent)</div>' for _, r in to_chase.iterrows())
    nc = d["no_comment"].rename(columns={"cost_center": "Cost center", "account": "Account", "line_kind": "Line",
                                         "drv": "DRV", "returned": "Returned", "change": "Change"})
    acc = d["by_account"].rename(columns={"account": "Account", "account_name": "Name",
                                          "drv_k_eur": "DRV k EUR", "change_k_eur": "Change k EUR"})
    parts = [
        "<h1>Budget 2027: returns from the cost center managers</h1>",
        f'<p class="sub">Version BUD2027_DRV sent, BUD2027_V1 built from the returns. '
        f'Generated {datetime.now():%d.%m.%Y %H:%M}. Costs per cost center in local currency (EUR for FR01, USD for US01), without internal allocations.</p>',
        f'<div class="kpis">{kpis}</div>',
        "<h2>To chase</h2>", chase or "<p>Nothing: every cost center sent a readable file.</p>",
        "<h2>Status per cost center</h2>", table_html(d["status"]),
        "<h2>What the managers changed, per account</h2>",
        table_html(acc) if len(acc) else "<p>No change.</p>",
        f"<h2>Changes of more than {COMMENT_THRESHOLD:.0%} without a comment</h2>",
        "<p>The template asks for a comment on every change above 5%. These lines will be challenged first.</p>",
        table_html(nc) if len(nc) else "<p>None.</p>",
    ]
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Budget 2027 returns</title>"
            f"<style>{CSS}</style></head><body>{''.join(parts)}</body></html>")


def build_status_report(db_path=DEFAULT_DB_PATH, logs_dir=PHASE4_DIR / "logs", template_dir=TEMPLATE_DIR,
                        report_path=DEFAULT_REPORT_PATH):
    d = gather(db_path, logs_dir, template_dir)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render(d), encoding="utf-8")
    return d


if __name__ == "__main__":
    # Run: python -m helixa_returns.status_report   (after collect)
    d = build_status_report()
    print(f"Report written to {DEFAULT_REPORT_PATH}")
    for name, value in d["kpis"].items():
        print(f"  {name:<16} {value}")
    print(f"  Result V1        {d['result'].get('BUD2027_V1', 0):,.0f} k EUR "
          f"(DRV {d['result'].get('BUD2027_DRV', 0):,.0f} k)")
