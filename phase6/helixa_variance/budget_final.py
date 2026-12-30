"""Step 1: the final 2027 budget, the reference that 2027 actuals are compared to.

    python -m helixa_variance.budget_final

Starts from BUD2027_V1 (the managers' returns, Phase 4) and applies the outcome
of the AI challenge (Phase 5, budget.challenge_findings):

    verdict 'accept'     the manager's line stays as it is
    verdict 'challenge'  the line is set to the challenger's accepted_amount:
                         - accepted = driver proposal (DRV)  -> the DRV months come back
                         - accepted = 0                      -> the line is removed
                         - any other amount                  -> the manager's months are scaled down

We assume every manager accepts the controller's proposal (in real life there would be
one more round of answers). The result is version BUD2027_V2 ("after challenge").
BUD2027_FINAL is the same budget, approved by the plant manager: it is the version that
the variance engine (step 3) and the reforecast (step 5) use.

Writes to ../phase2/helixa.duckdb:
    budget.budget_v2            BUD2027_V2, same columns as budget.budget_v1 + challenge_line_id
    budget.budget_final         BUD2027_FINAL, same columns
    budget.budget_cascade       result per version DRV -> V1 -> V2 -> FINAL (k EUR)
    budget.final_standards      the standards behind the final budget, per month:
                                quantity x unit price (sales units, kg of material,
                                machine hours per work center, FTE, kWh ...)
    reporting.fact_budget       + the four 2027 versions, so Power BI sees them (Phase 7)
"""
import re

import duckdb
import pandas as pd

from helixa_variance.paths import DEFAULT_DB_PATH

from helixa_budget.drivers import BUDGET_YEAR  # noqa: E402  (Phase 3)

V1 = f"BUD{BUDGET_YEAR}_V1"
V2 = f"BUD{BUDGET_YEAR}_V2"
FINAL = f"BUD{BUDGET_YEAR}_FINAL"
DRV = f"BUD{BUDGET_YEAR}_DRV"
TOLERANCE = 0.5          # local currency: "accepted = DRV" if closer than this

FACT_BUDGET_COLUMNS = ["version", "company_code", "period_key", "fiscal_year", "period", "account",
                       "cost_center", "material", "plant", "amount_local", "local_currency",
                       "amount_eur", "quantity", "unit"]

# What each quantity-based account measures (for budget.final_standards).
STANDARD_KIND = {
    "701000": "sales units",
    "601000": "raw material",
    "602100": "consumables",
    "606100": "energy",
    "611000": "subcontracting",
    "641000": "headcount",
    "943000": "machine hours",
}
WORK_CENTER_IN_TEXT = re.compile(r"h (\S+) x")      # driver text "869.3 h FR-5AX x 148.62 (credit)"


def _key(df):
    return df.cost_center.astype(str) + "-" + df.account.astype(str)


def apply_challenge(v1, drv, findings):
    """Pure function: BUD2027_V1 rows + findings -> BUD2027_V2 rows (DataFrame).

    Also returns a log with one line per challenged line: what was done and the new total.
    """
    v1 = v1.copy()
    v1["challenge_line_id"] = None
    is_manager = v1.source == "manager"
    drop = pd.Series(False, index=v1.index)
    added = []
    log = []
    for f in findings[findings.verdict == "challenge"].itertuples():
        line = (is_manager & (v1.cost_center == f.cost_center) & (v1.account == f.account)
                & (v1.line_type == f.line_kind))
        rows = v1[line]
        accepted = float(f.accepted_amount)
        if abs(accepted - float(f.total_drv)) < TOLERANCE and f.line_kind == "n1":
            new = drv[(drv.cost_center == f.cost_center) & (drv.account == f.account) & (drv.line_type == "n1")]
            new = new.assign(source="challenge", driver="DRV restored after challenge: " + new.driver.astype(str))
            action = "DRV restored"
        elif abs(accepted) < TOLERANCE:
            new = rows.iloc[0:0]
            action = "line removed"
        else:
            ratio = accepted / float(f.total_v1) if f.total_v1 else 0.0
            new = rows.assign(amount_local=(rows.amount_local * ratio).round(2),
                              amount_eur=(rows.amount_eur * ratio).round(2),
                              source="challenge",
                              driver=f"manager input x {ratio:.3f} after challenge")
            action = f"scaled x {ratio:.3f}"
        drop |= line
        added.append(new.assign(challenge_line_id=f.line_id))
        log.append(dict(line_id=f.line_id, action=action, total_v1=float(rows.amount_local.sum()),
                        total_v2=float(new.amount_local.sum()), currency=f.currency))
    parts = [v1[~drop]] + [a[v1.columns] for a in added if len(a)]
    v2 = pd.concat(parts, ignore_index=True).assign(version=V2)
    v2 = v2.sort_values(["company_code", "cost_center", "account", "period"], na_position="last")
    return v2.reset_index(drop=True), pd.DataFrame(log, columns=["line_id", "action", "total_v1", "total_v2",
                                                                 "currency"])


def build_standards(final):
    """Quantity x unit price behind every quantity-based line of the final budget."""
    q = final[final.quantity.notna() & (final.quantity != 0) & final.account.isin(STANDARD_KIND)].copy()
    # 943000 is booked twice: a credit on the work center's cost center and a debit on the product.
    # The standard (hours x rate per work center) is read from the cost center side.
    q = q[(q.account != "943000") | q.cost_center.notna()]
    q["kind"] = q.account.map(STANDARD_KIND)
    q["work_center"] = q.driver.astype(str).str.extract(WORK_CENTER_IN_TEXT, expand=False)
    q.loc[q.account != "943000", "work_center"] = None
    # 943000 (credit on the cost center) and 701000 (revenue) are negative in the books:
    # the standard is stated as a positive quantity x positive price.
    sign = q.account.isin(["943000", "701000"]).map({True: -1.0, False: 1.0})
    q["quantity"] = q.quantity * sign
    q["amount_local"] = q.amount_local * sign
    q["amount_eur"] = q.amount_eur * sign
    keys = ["company_code", "period_key", "period", "kind", "account", "cost_center", "work_center", "material",
            "unit", "local_currency"]
    g = (q.groupby(keys, dropna=False, as_index=False)[["quantity", "amount_local", "amount_eur"]].sum())
    g["unit_price_local"] = (g.amount_local / g.quantity).round(4)
    return g.sort_values(["company_code", "kind", "period", "cost_center", "work_center", "material"],
                         na_position="first").reset_index(drop=True)


def cascade(con):
    """Result (revenue - costs, k EUR) per 2027 version. Same formula as the Phase 5 report."""
    return con.execute("""
        SELECT version,
               ROUND(-SUM(amount_eur) FILTER (WHERE account LIKE '7%') / 1000, 1) AS revenue_k_eur,
               ROUND(SUM(amount_eur) FILTER (WHERE account NOT LIKE '7%' AND account NOT LIKE '9%') / 1000, 1)
                   AS costs_k_eur,
               ROUND((-SUM(amount_eur) FILTER (WHERE account LIKE '7%')
                      - SUM(amount_eur) FILTER (WHERE account NOT LIKE '7%' AND account NOT LIKE '9%')) / 1000, 1)
                   AS result_k_eur
        FROM (SELECT version, account, amount_eur FROM budget.driver_budget
              UNION ALL SELECT version, account, amount_eur FROM budget.budget_v1
              UNION ALL SELECT version, account, amount_eur FROM budget.budget_v2
              UNION ALL SELECT version, account, amount_eur FROM budget.budget_final)
        GROUP BY version
        ORDER BY CASE version WHEN ? THEN 1 WHEN ? THEN 2 WHEN ? THEN 3 ELSE 4 END""",
                       [DRV, V1, V2]).df()


def build_final_budget(db_path=DEFAULT_DB_PATH):
    """Write BUD2027_V2, BUD2027_FINAL, the cascade and the standards. Returns (cascade, log)."""
    con = duckdb.connect(str(db_path))
    try:
        tables = {f"{schema}.{name}" for schema, name in
                  con.execute("SELECT table_schema, table_name FROM information_schema.tables").fetchall()}
        for needed, phase in (("budget.budget_v1", "Phase 4"), ("budget.challenge_findings", "Phase 5")):
            if needed not in tables:
                raise RuntimeError(f"{needed} not found: run {phase} first.")
        v1 = con.execute("SELECT * FROM budget.budget_v1").df()
        drv = con.execute("SELECT * FROM budget.driver_budget").df()
        findings = con.execute("SELECT * FROM budget.challenge_findings").df()

        v2, log = apply_challenge(v1, drv, findings)
        final = v2.assign(version=FINAL)
        standards = build_standards(final)

        con.execute("CREATE OR REPLACE TABLE budget.budget_v2 AS SELECT * FROM v2")
        con.execute("CREATE OR REPLACE TABLE budget.budget_final AS SELECT * FROM final")
        con.execute("CREATE OR REPLACE TABLE budget.final_standards AS SELECT * FROM standards")
        casc = cascade(con)
        con.execute("CREATE OR REPLACE TABLE budget.budget_cascade AS SELECT * FROM casc")

        # Power BI (Phase 7) reads every version from one table: add the 2027 versions to fact_budget.
        cols = ", ".join(FACT_BUDGET_COLUMNS)
        con.execute("DELETE FROM reporting.fact_budget WHERE fiscal_year = ?", [BUDGET_YEAR])
        for table in ("budget.driver_budget", "budget.budget_v1", "budget.budget_v2", "budget.budget_final"):
            con.execute(f"INSERT INTO reporting.fact_budget ({cols}) SELECT {cols} FROM {table}")
    finally:
        con.close()
    return casc, log


if __name__ == "__main__":
    import sys

    if not DEFAULT_DB_PATH.exists():
        print(f"Database not found: {DEFAULT_DB_PATH}. Run Phases 2 to 5 first.")
        sys.exit(1)
    try:
        casc, log = build_final_budget()
    except RuntimeError as problem:
        print(problem)
        sys.exit(1)
    pd.set_option("display.width", 140)
    print(f"Challenged lines applied ({len(log)}):")
    print(log.round(0).to_string(index=False))
    print("\nResult per version (k EUR):")
    print(casc.to_string(index=False))
    print(f"\n{FINAL} written to budget.budget_final, standards to budget.final_standards,"
          " 2027 versions added to reporting.fact_budget.")
