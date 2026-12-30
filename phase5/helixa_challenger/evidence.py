"""Step 2a: the evidence pack. Everything a controller looks at before challenging a line.

For every budget line a manager CHANGED in the returned template (BUD2027_V1 vs
the driver proposal BUD2027_DRV), it collects from the database only:

    what            where it comes from
    DRV vs V1       budget.manager_input (12 months each) + how DRV was computed (driver_budget.driver)
    the comment     budget.manager_input.comment
    history         reporting.fact_actuals 2025 and 2026 (same cost center + account, clean rows only)
    one-offs        budget.n1_adjustments: 2026 spikes the driver budget removed on purpose
    parameters      drivers.parameters: fixed cost inflation 2027 (2.5%), EUR/USD budget rate
    the other lines of the cost center (to find a line typed twice, or many small raises)

then runs the rule checks of rules.py and writes two tables:

    budget.challenge_evidence    one row per changed line: amounts, comment, history, flags,
                                 rule score, and evidence_text = the same facts as plain
                                 English sentences, ready for the AI (step 3)
    budget.challenge_rule_flags  one row per flag (cost center, account, rule, level, detail)

Lines the manager did not touch are not in the pack: there is nothing to ask.
The pack never reads the manager simulator's answers (a guard test in tests/ checks it).

Run:  python -m helixa_challenger.evidence
"""
import argparse
import re

import duckdb
import pandas as pd

from helixa_challenger import rules
from helixa_challenger.paths import DEFAULT_DB_PATH
from helixa_budget.drivers import BUDGET_YEAR, get_parameter          # noqa: E402  (Phase 3)
from helixa_returns.read_returns import VERSION_IN, VERSION_OUT        # noqa: E402  (Phase 4)

KIND_LABEL = {"n1": "existing line", "new": "new line added by the manager"}


def _months(df, value):
    """DataFrame with period 1..12 -> list of 12 floats (missing months = 0)."""
    s = df.groupby("period")[value].sum()
    return [float(s.get(p, 0.0)) for p in range(1, 13)]


def _k(x):
    return f"{x:,.0f}"


def yearly_driver_text(monthly_text, total_drv):
    """driver_budget.driver is written per MONTH ('2026 normalised 19,429 x 1.025' = January only).
    For the AI we describe the whole year: total / factor = the normalised 2026 year."""
    found = re.search(r"x\s*([\d.]+)\s*$", monthly_text or "")
    if not found or not monthly_text.startswith("2026 normalised"):
        return monthly_text or "no driver proposal"
    factor = float(found.group(1))
    why = "fixed cost inflation" if factor != 1 else "no inflation on this account"
    return f"2026 actual normalised, {total_drv / factor:,.0f} for the year, x {factor:g} ({why})"


def load_inputs(con):
    """Read everything the pack needs. Returns a dict of DataFrames and values."""
    q = lambda sql: con.execute(sql).df()                                       # noqa: E731
    return {
        "inp": q("SELECT * FROM budget.manager_input"),
        "drv": q(f"""SELECT cost_center, account, period, line_type, driver, amount_local, local_currency
                     FROM budget.driver_budget WHERE version = '{VERSION_IN}'"""),
        "act": q(f"""SELECT cost_center, account, fiscal_year, SUM(amount_local) AS amount
                     FROM reporting.fact_actuals
                     WHERE version = 'ACT' AND dq_status = 'ok'          -- same clean rows as Phase 3
                       AND fiscal_year IN ({BUDGET_YEAR - 2}, {BUDGET_YEAR - 1})
                     GROUP BY ALL"""),
        "one_offs": q("""SELECT cost_center, account, period, amount_2026 FROM budget.n1_adjustments
                         WHERE reason LIKE 'one-off%'"""),
        "acc": q("SELECT account, account_name FROM reporting.dim_account"),
        "cc": q("SELECT cost_center, cost_center_name, company_code FROM reporting.dim_cost_center"),
        "inflation": float(get_parameter(con, "fixed_cost_inflation_2027", "ALL")),
        "fx": float(get_parameter(con, "budget_rate_EURUSD_2027", "ALL")),
    }


def changed_lines(inp):
    """budget.manager_input -> one dict per changed line (12 months V1 and DRV)."""
    lines = []
    for (cc, account, kind), g in inp.groupby(["cost_center", "account", "line_kind"], sort=True):
        v1 = _months(g, "amount_local")
        # manager_input puts the existing DRV line next to a NEW line of the same account:
        # a new line had no driver proposal, so its DRV is zero.
        drv = [0.0] * 12 if kind == "new" else _months(g, "amount_drv")
        comments = [c for c in g.comment.dropna().astype(str) if c.strip()]
        if kind == "new" and not any(v1):
            continue
        if kind != "new" and all(abs(a - b) < 0.5 for a, b in zip(v1, drv)):
            continue                                       # returned unchanged: nothing to ask
        lines.append({"cost_center": cc, "account": account, "line_kind": kind,
                      "months_v1": v1, "months_drv": drv, "comment": comments[0] if comments else None})
    return lines


def _other_lines(line, data, lines):
    """Every other line of the same cost center, as (label, 12 months): DRV lines and the manager's lines."""
    names = dict(zip(data["acc"].account, data["acc"].account_name))
    others = []
    drv_cc = data["drv"][data["drv"].cost_center == line["cost_center"]]
    for account, g in drv_cc.groupby("account"):
        others.append((f"{account} {names.get(account, '')} (driver proposal)", _months(g, "amount_local")))
    for o in lines:
        if o is not line and o["cost_center"] == line["cost_center"]:
            others.append((f"{o['account']} {names.get(o['account'], '')} ({KIND_LABEL[o['line_kind']]})",
                           o["months_v1"]))
    return others


def cost_center_context(row, rows):
    """The other lines the same manager changed: one line alone hides patterns like salami slicing."""
    others = [o for o in rows if o["cost_center"] == row["cost_center"] and o is not row]
    if not others:
        return "No other line changed in this cost center."
    def one(o):
        pct = f"{o['change_pct']:+.1%}" if o["change_pct"] is not None else "new line"
        return f"{o['account']} {o['account_name']} {pct} ({'comment' if o['comment'] else 'no comment'})"
    return "Other lines changed by the same manager: " + "; ".join(one(o) for o in others) + "."


def evidence_text(row, flags, context=""):
    """The facts of one line as short English sentences: what the AI reads in step 3."""
    cur = row["currency"]
    parts = [
        f"Cost center {row['cost_center']} {row['cost_center_name']} (company {row['company_code']}, "
        f"amounts in {cur}). Account {row['account']} {row['account_name']}, {KIND_LABEL[row['line_kind']]}.",
    ]
    if row["line_kind"] == "new":
        parts.append(f"Manager's budget 2027 (V1): {_k(row['total_v1'])} {cur} on this new line.")
    else:
        parts.append(f"Driver proposal 2027 (DRV): {_k(row['total_drv'])} {cur}, computed as: {row['drv_driver']}.")
        parts.append(f"Manager's budget 2027 (V1): {_k(row['total_v1'])} {cur} "
                     f"({row['change']:+,.0f}, {row['change_pct']:+.1%} vs DRV).")
    parts.append(f"Actuals same cost center and account (rows that passed the data checks): 2025 {_k(row['actual_2025'])}, "
                 f"2026 {_k(row['actual_2026'])} {cur}.")
    if row["one_offs_2026"]:
        parts.append(f"One-offs in 2026 that the driver proposal removed on purpose: {row['one_offs_2026']}.")
    parts.append("Months V1 (Jan-Dec): " + ", ".join(_k(m) for m in row["months_v1"]) + ".")
    if row["line_kind"] != "new":
        parts.append("Months DRV (Jan-Dec): " + ", ".join(_k(m) for m in row["months_drv"]) + ".")
    parts.append(f"Manager's comment: '{row['comment']}'." if row["comment"] else "Manager's comment: none.")
    parts.append(f"Company parameter: fixed cost inflation 2027 = {row['inflation']:.1%}, already included "
                 "in the driver proposal, so any amount above DRV comes on top of inflation.")
    if context:
        parts.append(context)
    if flags:
        parts.append("Rule checks: " + " | ".join(f"{f['rule']} ({f['level']}): {f['detail']}" for f in flags) + ".")
    else:
        parts.append("Rule checks: nothing found.")
    return " ".join(parts)


def build_evidence_frames(data):
    """Pure part (no database writes): returns (evidence, flags) DataFrames."""
    lines = changed_lines(data["inp"])
    names = dict(zip(data["acc"].account, data["acc"].account_name))
    cc = data["cc"].set_index("cost_center")
    currency = data["drv"].groupby("cost_center").local_currency.first().to_dict()
    act = data["act"].set_index(["cost_center", "account", "fiscal_year"]).amount.to_dict()
    drv_text = (data["drv"][data["drv"].line_type == "n1"].groupby(["cost_center", "account"])
                .driver.first().to_dict())

    # salami needs all the changed existing lines of one cost center at once
    salami = {}
    for c in {l["cost_center"] for l in lines}:
        peers = {}
        for l in lines:
            if l["cost_center"] == c and l["line_kind"] != "new" and sum(l["months_drv"]):
                peers[(l["account"], l["line_kind"])] = (sum(l["months_v1"]) / sum(l["months_drv"]) - 1, l["comment"])
        for key, flag in rules.salami_flags(peers).items():
            salami[(c,) + key] = flag

    rows, all_flags = [], []
    for l in lines:
        c, a, kind = l["cost_center"], l["account"], l["line_kind"]
        oo = data["one_offs"][(data["one_offs"].cost_center == c) & (data["one_offs"].account == a)]
        one_offs = [(int(r.period), float(r.amount_2026)) for r in oo.itertuples()]
        flags = rules.check_line(l, inflation=data["inflation"], one_offs=one_offs,
                                 other_lines=_other_lines(l, data, lines) if kind == "new" else ())
        if (c, a, kind) in salami:
            flags.append(salami[(c, a, kind)])
        total_v1, total_drv = sum(l["months_v1"]), sum(l["months_drv"])
        cur = currency.get(c, "EUR")
        row = {
            "cost_center": c, "cost_center_name": cc.cost_center_name.get(c, ""),
            "company_code": cc.company_code.get(c, ""), "currency": cur,
            "account": a, "account_name": names.get(a, ""), "line_kind": kind,
            "total_drv": round(total_drv, 2), "total_v1": round(total_v1, 2),
            "change": round(total_v1 - total_drv, 2),
            "change_pct": round(total_v1 / total_drv - 1, 4) if total_drv else None,
            "change_eur": round((total_v1 - total_drv) / (data["fx"] if cur == "USD" else 1.0), 2),
            "comment": l["comment"],
            "drv_driver": yearly_driver_text(drv_text.get((c, a)), total_drv) if kind != "new" else "no driver proposal",
            "actual_2025": round(act.get((c, a, BUDGET_YEAR - 2), 0.0), 2),
            "actual_2026": round(act.get((c, a, BUDGET_YEAR - 1), 0.0), 2),
            "one_offs_2026": ", ".join(f"month {p}: {_k(v)}" for p, v in one_offs),
            "inflation": data["inflation"],
            "months_v1": [round(m, 2) for m in l["months_v1"]],
            "months_drv": [round(m, 2) for m in l["months_drv"]],
            "rules": ",".join(f["rule"] for f in flags),
            "rule_score": rules.score(flags),
        }
        row["suspicious_by_rules"] = row["rule_score"] >= rules.SUSPICIOUS_SCORE
        row["_flags"] = flags
        rows.append(row)
        all_flags += [dict(cost_center=c, account=a, line_kind=kind, **f) for f in flags]

    for row in rows:                       # second pass: every line also sees its neighbours
        row["evidence_text"] = evidence_text(row, row.pop("_flags"), cost_center_context(row, rows))
    evidence = pd.DataFrame(rows)
    evidence.insert(0, "line_id", [f"{r['cost_center']}-{r['account']}-{r['line_kind']}" for r in rows])
    flags = pd.DataFrame(all_flags, columns=["cost_center", "account", "line_kind", "rule", "level", "detail"])
    return evidence, flags


def build_evidence(db_path=DEFAULT_DB_PATH):
    """Read the database, build the pack, write budget.challenge_evidence and budget.challenge_rule_flags."""
    con = duckdb.connect(str(db_path))
    try:
        has_v1 = con.execute("""SELECT COUNT(*) FROM information_schema.tables
                                WHERE table_schema = 'budget' AND table_name = 'manager_input'""").fetchone()[0]
        if not has_v1:
            raise SystemExit("budget.manager_input not found: run Phase 4 first "
                             "(python -m helixa_returns.run_phase4 demo, in the phase4 folder).")
        evidence, flags = build_evidence_frames(load_inputs(con))
        ev = evidence.drop(columns=["months_v1", "months_drv"]).assign(
            months_v1=evidence.months_v1.map(lambda m: ";".join(f"{x:.2f}" for x in m)),
            months_drv=evidence.months_drv.map(lambda m: ";".join(f"{x:.2f}" for x in m)),
            version=VERSION_OUT)
        con.execute("CREATE SCHEMA IF NOT EXISTS budget")
        con.execute("CREATE OR REPLACE TABLE budget.challenge_evidence AS SELECT * FROM ev")
        con.execute("CREATE OR REPLACE TABLE budget.challenge_rule_flags AS SELECT * FROM flags")
    finally:
        con.close()
    return evidence, flags


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 5 step 2: evidence pack + rule checks per changed line.")
    parser.add_argument("--show", help="print the full evidence text of one line, e.g. 420300-625100-n1")
    args = parser.parse_args()
    evidence, flags = build_evidence()
    pd.set_option("display.width", 200)
    print(f"{len(evidence)} changed lines in {evidence.cost_center.nunique()} cost centers, "
          f"{int(evidence.suspicious_by_rules.sum())} suspicious by the rules (score >= {rules.SUSPICIOUS_SCORE})\n")
    view = evidence.assign(change_pct=evidence.change_pct.map(lambda p: "" if pd.isna(p) else f"{p:+.1%}"),
                           change=evidence.change.map(_k))
    print(view[["line_id", "account_name", "change", "change_pct", "rule_score", "rules"]].to_string(index=False))
    print("\nTables written: budget.challenge_evidence, budget.challenge_rule_flags")
    if args.show:
        hit = evidence[evidence.line_id == args.show]
        print("\n" + (hit.evidence_text.iloc[0] if len(hit) else f"no line {args.show}"))
