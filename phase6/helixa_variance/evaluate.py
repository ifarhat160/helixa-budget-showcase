"""Step 4b: grade the variance engine against the hidden answer key.

    python -m helixa_variance.evaluate

This is the ONLY engine-side module allowed to open sap_exports_2027/_manifest/answer_key_2027.csv
(a test checks it). The engine (variance.py, bridge.py) computed its tables without it.

For each of the 9 planted events we look where the engine SHOULD have put it, in the
event's months, and compare:

    event type        what we read in the engine's tables
    revenue_volume    volume + mix of the product (read together, see bridge.py)
    sales_price       sales_price of the product
    material_price    material_price of the material (both companies)
    material_yield    material_yield of the product's raw material(s), from its bill of materials
    efficiency        machine_efficiency of the work center, value at the activity rate
    labour_rate       labour_rate of the company
    headcount         headcount of the cost center
    spending          spending of the cost center
    fx                fx on the company's revenue (the answer key measures FX on revenue)

An event is FOUND when the engine's amount has the same sign as the key and is
within 15 % of it, AND the event's object is the biggest one of that cause in its
company (the controller would have spotted it first). Why 15 % and not 10 %: the engine
measures the WHOLE variance, the key only the event; the normal noise of the simulation
(+/- 5 % on volumes and machine hours) adds up to about 10 % over 3 to 6 months.

Then the other side: is there any material variance (|amount| >= 30,000 EUR, about 3 %
of the half-year budget result) that NO event explains? Direct consequences of an event
count as explained: the volume effect on costs of a volume event, the FX on costs.
Target: 9/9 found, 0 unexplained material variances.

Writes (no database tables, like the Phase 5 scorecard):
    reports/variance_scorecard.csv      one line per event
    reports/variance_unexplained.csv    material variances without an event
"""
import sys

import duckdb
import pandas as pd

from helixa_variance.paths import DEFAULT_DB_PATH, REPORTS_DIR
from helixa_variance.simulate_2027 import ANSWER_KEY_PATH

TOLERANCE = 0.15
MATERIALITY_EUR = 30000.0
QUANTITY_TYPES = ["revenue_volume", "revenue_mix"]


def _months(row):
    return list(range(int(row.start[5:]), int(row.end[5:]) + 1))


def measure(event, detail, efficiency, bom):
    """Where the engine should show this event: returns (amount in the event's months, rank of the object)."""
    months = _months(event)
    d = detail[detail.period.isin(months)]
    vt, scope, company = event.variance_type, event.scope, event.company_code

    def ranked(rows, by):
        """Amount of the scope + its rank among the objects of the same cause (1 = biggest)."""
        per = rows.groupby(by).amount_eur.sum()
        per = per.reindex(per.abs().sort_values(ascending=False).index)
        if scope not in per.index:
            return 0.0, None
        return float(per[scope]), int(list(per.index).index(scope)) + 1

    if vt == "revenue_volume":
        return ranked(d[d.variance_type.isin(QUANTITY_TYPES) & (d.company_code == company)], "object")
    if vt == "sales_price":
        return ranked(d[(d.variance_type == vt) & (d.company_code == company)], "object")
    if vt == "material_price":
        rows = d[d.variance_type == vt]
        if company != "ALL":
            rows = rows[rows.company_code == company]
        return ranked(rows, "object")
    if vt == "material_yield":
        parts = set(bom[bom.parent_material == scope].component)
        rows = d[(d.variance_type == vt) & (d.company_code == company)].copy()
        rows["owner"] = rows.object.map(lambda o: scope if o in parts else o)
        per = rows.groupby("owner").amount_eur.sum()
        per = per.reindex(per.abs().sort_values(ascending=False).index)
        return (float(per.get(scope, 0.0)), int(list(per.index).index(scope)) + 1 if scope in per.index else None)
    if vt == "efficiency":
        e = efficiency[efficiency.period.isin(months) & (efficiency.company_code == company)]
        per = e.groupby("work_center").efficiency_value_eur.sum()
        per = per.reindex(per.abs().sort_values(ascending=False).index)
        return (float(per.get(scope, 0.0)), int(list(per.index).index(scope)) + 1 if scope in per.index else None)
    if vt == "labour_rate":
        per = d[d.variance_type == vt].groupby("company_code").amount_eur.sum()
        per = per.reindex(per.abs().sort_values(ascending=False).index)
        return float(per.get(scope, 0.0)), int(list(per.index).index(scope)) + 1 if scope in per.index else None
    if vt in ("headcount", "spending"):
        return ranked(d[(d.variance_type == vt) & (d.company_code == company)], "cost_center")
    if vt == "fx":
        rows = d[(d.variance_type == "fx") & (d.company_code == scope)]
        return float(rows[rows.account.str.startswith("7")].amount_eur.sum()), 1
    raise ValueError(f"unknown variance type {vt}")


def scorecard(key, detail, efficiency, bom):
    rows = []
    for e in key.itertuples():
        amount, rank = measure(e, detail, efficiency, bom)
        expected = float(e.impact_eur)
        error = abs(amount / expected - 1) if expected else float("inf")
        same_sign = (amount < 0) == (expected < 0) and amount != 0
        found = bool(same_sign and error <= TOLERANCE and rank == 1)
        rows.append(dict(event_id=e.event_id, variance_type=e.variance_type, scope=e.scope,
                         expected_eur=round(expected), engine_eur=round(amount),
                         error_pct=round(100 * error, 1), rank_in_cause=rank, found=found, effect=e.effect))
    return pd.DataFrame(rows)


def unexplained(key, detail):
    """Material variances (year to date) that no planted event explains."""
    d = detail.copy()
    d["cause"] = d.variance_type.where(~d.variance_type.isin(QUANTITY_TYPES), "revenue_volume")
    for col in ("cost_center", "object"):
        d[col] = d[col].fillna("")
    big = d.groupby(["company_code", "cause", "account", "cost_center", "object"], as_index=False).amount_eur.sum()
    big = big[big.amount_eur.abs() >= MATERIALITY_EUR]
    volume_companies = set(key[key.variance_type == "revenue_volume"].company_code)

    def explained_by(r):
        for e in key.itertuples():
            same_company = e.company_code in ("ALL", r.company_code)
            if r.cause == e.variance_type and same_company and e.scope in (r.object, r.cost_center, r.company_code):
                return e.event_id
            if r.cause == "fx" and e.variance_type == "fx" and e.scope == r.company_code:
                return e.event_id + " (FX on costs)"
        if r.cause == "cost_volume" and r.company_code in volume_companies:
            ev = key[(key.variance_type == "revenue_volume") & (key.company_code == r.company_code)].event_id.iloc[0]
            return ev + " (fewer parts made)"
        return ""

    big["explained_by"] = [explained_by(r) for r in big.itertuples()]
    big["amount_eur"] = big.amount_eur.round(0)
    return big.sort_values("amount_eur").reset_index(drop=True)


def evaluate(db_path=DEFAULT_DB_PATH, key_path=ANSWER_KEY_PATH, reports_dir=REPORTS_DIR):
    """Grade the engine. Returns (scorecard, material variances with their explanation)."""
    key = pd.read_csv(key_path, dtype={"impact_eur": float})
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        detail = con.execute("SELECT * FROM variance.variance_detail").df()
        efficiency = con.execute("SELECT * FROM variance.machine_efficiency").df()
        bom = con.execute("SELECT parent_material, component FROM reporting.bridge_bom").df()
    except duckdb.CatalogException:
        raise RuntimeError("variance tables not found: run step 3 (python -m helixa_variance.variance) first.")
    finally:
        con.close()
    card = scorecard(key, detail, efficiency, bom)
    big = unexplained(key, detail)
    reports_dir.mkdir(parents=True, exist_ok=True)
    card.to_csv(reports_dir / "variance_scorecard.csv", index=False)
    big[big.explained_by == ""].to_csv(reports_dir / "variance_unexplained.csv", index=False)
    return card, big


if __name__ == "__main__":
    if not ANSWER_KEY_PATH.exists():
        print(f"{ANSWER_KEY_PATH} not found: run python -m helixa_variance.simulate_2027 first.")
        sys.exit(1)
    try:
        card, big = evaluate()
    except RuntimeError as problem:
        print(problem)
        sys.exit(1)
    pd.set_option("display.width", 160)
    print("Planted events vs what the engine found (EUR, event months only):")
    print(card.drop(columns="effect").to_string(index=False))
    found = int(card.found.sum())
    loose = big[big.explained_by == ""]
    print(f"\nMaterial variances (>= {MATERIALITY_EUR:,.0f} EUR) and the event behind them:")
    print(big.to_string(index=False))
    print(f"\nScore: {found}/{len(card)} events found (sign + within {TOLERANCE:.0%} + biggest of its cause), "
          f"{len(loose)} material variance(s) without an event -> target "
          f"{'MET' if found == len(card) and loose.empty else 'not met'}")
    print(f"Written: {REPORTS_DIR / 'variance_scorecard.csv'}, {REPORTS_DIR / 'variance_unexplained.csv'}")
