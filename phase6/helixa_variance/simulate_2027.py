"""Step 2a: simulate the 2027 actuals, January to June, as SAP exports.

    python -m helixa_variance.simulate_2027

We pretend today is early July 2027: the books of January to June are closed.
This module re-uses the Phase 1 simulator (same posting logic, same SE16N file
quirks), but every "normal" value comes from the FINAL 2027 budget:

    volumes        drivers 2027 (drv_sales_volume_2027.csv) +/- 5 % noise
    selling prices budget price per product (budget.final_standards)
    material       BOM x (production + scrap), purchase price = standard x 1.03 (budget increase)
    hours          routing x (production + scrap), +/- 5 % noise, at the 2027 activity rate
    payroll        2027 headcount driver x budget salary
    fixed costs    the FINAL budget months (n1 and manager lines) +/- 8 % noise
    FX             a 2027 EUR/USD path (new TCURR rows)

On top of that, 9 BUSINESS EVENTS are planted: the real stories that the variance
engine (step 3) must find. They are written, with their simulated impact, to
    sap_exports_2027/_manifest/answer_key_2027.csv
The variance engine NEVER reads that file (a test checks it). Only evaluate.py (step 4) does.

Writes sap_exports_2027/ACDOCA.txt, AFKO_AFRU.txt, MATDOC.txt (2027 rows only) and
TCURR_2027.txt (2027 rates only). Step 2b (load_2027.py) puts them in the database.
Seeded: same inputs, same files.
"""
import sys
from collections import defaultdict
from contextlib import contextmanager
from datetime import date

import duckdb
import numpy as np
import pandas as pd

from helixa_variance.paths import DEFAULT_DB_PATH, EXPORT_2027_DIR, PHASE0_REF_DIR, PHASE1_DIR

if str(PHASE1_DIR) not in sys.path:
    sys.path.insert(0, str(PHASE1_DIR))

from sap_simulator import config as C  # noqa: E402  (Phase 1)
from sap_simulator import generate as G  # noqa: E402
from sap_simulator.sap_format import write_se16n  # noqa: E402

YEAR = 2027
LAST_MONTH = 6                      # actuals January to June 2027 (as of 30.06.2027)
SEED = 2027
FINAL = f"BUD{YEAR}_FINAL"
VOLUME_NOISE = 0.05                 # (G) a bit calmer than 2025-26: the budget is recent
FIXED_NOISE = 0.08                  # (G)
SALARY_NOISE = 0.005                # (G)
MATERIAL_INCREASE = 0.03            # = drv_parameters material_price_increase_2027
RATE_INCREASE = 0.025               # = drv_parameters hourly_rate_increase_2027
BUDGET_FX = 1.15                    # = drv_parameters budget_rate_EURUSD_2027
# The hidden answers. Only this module (writes it) and evaluate.py (step 4, reads it) know this path.
ANSWER_KEY_PATH = EXPORT_2027_DIR / "_manifest" / "answer_key_2027.csv"
LOGISTICS_CC = {"FR01": "430100", "US01": "530100"}
SUBCONTRACT_CC = "420200"

# 2027 EUR/USD (USD per EUR). The dollar weakens: every USD is worth fewer EUR than budgeted.
FX_2027 = {1: (1.160, 1.163), 2: (1.170, 1.172), 3: (1.180, 1.184),
           4: (1.190, 1.195), 5: (1.205, 1.208), 6: (1.215, 1.220)}     # month: (average M, closing C)

# ---- The 9 business events of 2027 (the answer key) -------------------------
# kind = the Phase 1 event kinds (volume, scrap, efficiency, price, one_off, headcount) + 3 new ones.
EVENTS_2027 = [
    dict(event_id="E27-01", start="2027-01", end="2027-06", kind="volume", scope="HX-1101", company="US01",
         material="HX-1101", factor=0.80, variance_type="revenue_volume",
         effect="BizJet 7 rate cut goes on: HX-1101 sells 20% below the 2027 driver"),
    dict(event_id="E27-02", start="2027-03", end="2027-06", kind="sales_price", scope="HX-1002", company="FR01",
         material="HX-1002", factor=0.96, variance_type="sales_price",
         effect="SL200 customer gets a 4% price concession on HX-1002"),
    dict(event_id="E27-03", start="2027-02", end="2027-06", kind="price", scope="RM-AL7050-PL", company="ALL",
         material="RM-AL7050-PL", factor=1.08, variance_type="material_price",
         effect="aluminium 7050 plate surcharge +8% (both plants)"),
    dict(event_id="E27-04", start="2027-01", end="2027-06", kind="scrap", scope="HX-1003", company="FR01",
         material="HX-1003", scrap=0.08, variance_type="material_yield",
         effect="Inconel scrap 8% instead of 3% on HX-1003"),
    dict(event_id="E27-05", start="2027-04", end="2027-06", kind="efficiency", scope="US-5AX", company="US01",
         work_center="US-5AX", factor=1.15, variance_type="efficiency",
         effect="US 5-axis cycle time +15% (new operators)"),
    dict(event_id="E27-06", start="2027-01", end="2027-06", kind="wage", scope="FR01", company="FR01",
         factor=1.015, variance_type="labour_rate",
         effect="French wage agreement +4% instead of the 2.5% in the budget"),
    dict(event_id="E27-07", start="2027-03", end="2027-06", kind="headcount", scope="410100", company="FR01",
         kostl="410100", fte=2, variance_type="headcount",
         effect="2 temporary operators hired on 5-axis machining (not in budget)"),
    dict(event_id="E27-08", start="2027-05", end="2027-05", kind="one_off", scope="420100", company="FR01",
         kostl="420100", account="615200", amount=60000.0, variance_type="spending",
         effect="5-axis spindle replacement, one-off 60,000 EUR on 615200"),
    dict(event_id="E27-09", start="2027-01", end="2027-06", kind="fx", scope="US01", company="US01",
         variance_type="fx", effect="USD weaker than budget: EUR/USD 1.16 -> 1.215 vs 1.15"),
]


@contextmanager
def events_2027():
    """The Phase 1 production code reads its events from config.EVENTS: swap in the 2027 list."""
    saved = C.EVENTS
    C.EVENTS = EVENTS_2027
    try:
        yield
    finally:
        C.EVENTS = saved


def months():
    return [(YEAR, m) for m in range(1, LAST_MONTH + 1)]


def _event(kind, y, m, **match):
    for e in G.events(kind, y, m):
        if all(e.get(k) == v for k, v in match.items()):
            return e
    return None


def read_budget(db_path):
    """What the simulator needs from the FINAL budget: prices per product, fixed-cost months."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        prices = dict(con.execute("""
            SELECT material, AVG(unit_price_local) FROM budget.final_standards
            WHERE kind = 'sales units' GROUP BY 1""").fetchall())
        fixed = con.execute(f"""
            SELECT company_code, cost_center, account, period, SUM(amount_local) AS amount
            FROM budget.budget_final
            WHERE version = '{FINAL}' AND line_type IN ('n1', 'new') AND period <= {LAST_MONTH}
            GROUP BY ALL ORDER BY ALL""").df()
    finally:
        con.close()
    if not prices:
        raise RuntimeError("budget.final_standards is empty: run step 1 (budget_final) first.")
    return prices, fixed


class Simulator2027(G.Simulator):
    """The Phase 1 simulator, with the year-specific parts replaced by the 2027 budget values."""

    def __init__(self, R, prices, fixed, seed=SEED):
        super().__init__(R, seed)
        self.prices = prices                     # budget selling price per product (local currency)
        self.fixed = fixed                       # FINAL budget n1 / manager lines, per month
        self.volume_2027 = {(r.WERKS, r.MATNR, int(r.POPER)): float(r.QTY)
                            for r in R["sales_2027"].itertuples()}
        self.impact = defaultdict(float)         # event_id -> simulated impact (local currency)
        # 2025-26 used order numbers 1000001...; 2027 continues after them (no duplicates in the database)
        self.num.c["AUFNR"] = 1000
        self.num.c["RUECK"] = 1000
        self.num.c["EBELN"] = 2000

    # ---- volumes: 2027 driver +/- noise, events
    def sales_volume(self, mat, plant, y, m):
        v = self.volume_2027[(plant, mat, m)] * self.noise(VOLUME_NOISE)
        e = _event("volume", y, m, material=mat)
        if e:
            before = max(1, int(round(v)))
            v *= e["factor"]
            after = max(1, int(round(v)))
            self.impact[e["event_id"]] += (after - before) * self.prices[mat]
        return max(1, int(round(v)))

    def activity_rate(self, arbpl, y):
        return round(self.ref.wc.loc[arbpl].RATE_PER_HOUR * (1 + RATE_INCREASE), 2)

    def price_index(self, mat, y, m):
        idx = 1 + MATERIAL_INCREASE
        e = _event("price", y, m, material=mat)
        return idx * (e["factor"] if e else 1.0)

    # ---- revenue at the budget price, events
    def revenue(self, y, m):
        days = G.bdays(y, m)
        for (plant, yy, mm), sales in self.month_sales.items():
            if (yy, mm) != (y, m):
                continue
            bukrs = self.ref.plant_bukrs[plant]
            for mat, q in sales.items():
                price = self.prices[mat]
                e = _event("sales_price", y, m, material=mat)
                if e:
                    self.impact[e["event_id"]] -= q * price * (1 - e["factor"])
                    price *= e["factor"]
                for k, part in enumerate(np.array_split(np.arange(q), 4)):
                    if len(part) == 0:
                        continue
                    d = days[min(len(days) - 1, (k + 1) * len(days) // 4 - 1)]
                    self.doc(bukrs, d, "RV", [dict(racct="701000", matnr=mat, werks=plant,
                             amount=-len(part) * price * self.noise(0.01), qty=-len(part),
                             unit="EA", text="Billing")], first_line=2)

    # ---- period costs from the FINAL budget + events
    def period_costs(self, y, m):
        days = G.bdays(y, m)
        for bukrs in self.ref.currency:
            plant = self.ref.bukrs_plant[bukrs]
            prod_cc = sorted({k for (b, yy, mm, k), h in self.hours.items() if b == bukrs and (yy, mm) == (y, m)})
            for kostl in prod_cc:                                     # consumables
                h = self.hours[(bukrs, y, m, kostl)]
                surface = kostl.endswith("0300")
                mat = "CS-CHEM" if surface else "CS-TOOLS"
                q = round(h * (C.CHEM_LITRES_PER_SURF_HOUR if surface else 1 / 40) * self.noise(0.05))
                if q <= 0:
                    continue
                lifnr = self.ref.supplier(bukrs, material=mat)
                price = self.ref.std[(plant, mat)] * self.price_index(mat, y, m)
                self.doc(bukrs, days[int(self.rng.integers(len(days)))], "RE", [dict(
                    racct="602100", kostl=kostl, matnr=mat, lifnr=lifnr, amount=q * price, qty=q,
                    unit=self.ref.unit[mat], text="Consumables")], xblnr=self.invoice_ref(lifnr, y), first_line=2)
            kwh_h = self.ref.param[("ALL", "energy_kwh_per_machine_hour")]  # energy
            price = self.ref.param[(bukrs, "energy_price")]
            lines = [dict(racct="606100", kostl=k, amount=self.hours[(bukrs, y, m, k)] * kwh_h * price
                          * self.noise(0.03), qty=round(self.hours[(bukrs, y, m, k)] * kwh_h), unit="KWH",
                          text="Electricity") for k in prod_cc]
            self.doc(bukrs, days[-5], "RE", lines, xblnr=f"EN{y}{m:02d}{bukrs[:2]}", first_line=2)
            if bukrs == "FR01":                                       # subcontracting per part sold
                sales = self.month_sales[("FR10", y, m)]
                lifnr = self.ref.supplier(bukrs, account="611000")
                for mat, rate in C.SUBCONTRACT_PER_UNIT.items():
                    self.doc(bukrs, days[-4], "RE", [dict(racct="611000", kostl=SUBCONTRACT_CC, matnr=mat,
                             lifnr=lifnr, amount=sales[mat] * rate * (1 + RATE_INCREASE) * self.noise(0.03),
                             qty=sales[mat], unit="EA", text="Heat treatment / NDT")],
                             xblnr=self.invoice_ref(lifnr, y), first_line=2)
            fixed = self.fixed[(self.fixed.company_code == bukrs) & (self.fixed.period == m)]
            for r in fixed.itertuples():                              # fixed costs = budget +/- noise
                if r.account == "706000":
                    self.doc(bukrs, days[-3], "RV", [dict(racct="706000", amount=r.amount * self.noise(0.2),
                             text="NRE / repair services")], first_line=2)
                    continue
                flat = r.account in ("613200", "681100")              # rent and depreciation do not move
                amt = r.amount * (1.0 if flat else self.noise(FIXED_NOISE))
                blart = "AF" if r.account == "681100" else "RE"
                self.doc(bukrs, days[-1] if flat else days[int(self.rng.integers(len(days)))], blart,
                         [dict(racct=r.account, kostl=r.cost_center, amount=amt,
                               text="Depreciation" if blart == "AF" else "Invoice")],
                         xblnr="" if blart == "AF" else self.invoice_ref("", y), first_line=2 if blart == "RE" else 1)
            for e in G.events("one_off", y, m):
                if self.ref.cc_bukrs[e["kostl"]] == bukrs:
                    self.doc(bukrs, days[10], "RE", [dict(racct=e["account"], kostl=e["kostl"],
                             amount=e["amount"], text="Spindle replacement FR-5AX")],
                             xblnr=self.invoice_ref("", y), first_line=2)
                    self.impact[e["event_id"]] -= e["amount"]
            self.doc(bukrs, days[-1], "SA", self.payroll_lines(bukrs, y, m, actual=True))
            if bukrs == "FR01":                                       # realised FX (not budgeted)
                fx = self.rng.normal(0, 1500)
                self.doc(bukrs, days[-1], "SA", [dict(racct="666000" if fx > 0 else "766000",
                         kostl="490200", amount=fx, text="Realised FX")])
            self.assessment(bukrs, y, m, days[-1])

    def payroll_lines(self, bukrs, y, m, actual=True):
        hc = self.ref.R["headcount"]
        salary = self.ref.param[(bukrs, "average_gross_salary")]
        social = self.ref.param[(bukrs, "social_charge_rate")]
        wage = _event("wage", y, m, scope=bukrs)
        months_paid = 13 if bukrs == "FR01" else 12
        share = (2 if (months_paid == 13 and m == 12) else 1) / months_paid
        lines = []
        for r in hc[hc.BUKRS == bukrs].itertuples():
            fte = r.FTE
            extra = _event("headcount", y, m, kostl=r.KOSTL)
            if extra:
                fte += extra["fte"]
            sal = fte * salary * share * self.noise(SALARY_NOISE)
            if extra:
                self.impact[extra["event_id"]] -= extra["fte"] * salary * share * (1 + social)
            if wage:
                self.impact[wage["event_id"]] -= sal * (wage["factor"] - 1) * (1 + social)
                sal *= wage["factor"]
            lines.append(dict(racct="641000", kostl=r.KOSTL, amount=sal, qty=fte, unit="FTE", text="Payroll"))
            lines.append(dict(racct="645000", kostl=r.KOSTL, amount=sal * social, text="Social charges"))
        return lines

    def run(self):
        with events_2027():
            for y, m in months():
                self.run_production(y, m)
                self.revenue(y, m)
                self.period_costs(y, m)


def add_2027_rates(R):
    """2027 monthly average (M) and closing (C) EUR/USD rates, in the TCURR reference format."""
    rows = []
    for m, (avg, close) in FX_2027.items():
        last = pd.Timestamp(YEAR, m, 1) + pd.offsets.MonthEnd(0)
        for kurst, rate, text in (("M", avg, "monthly average"), ("C", close, "month-end closing")):
            rows.append(dict(KURST=kurst, FCURR="EUR", TCURR="USD", GDATU=last.strftime("%d.%m.%Y"),
                             UKURS=rate, GUESS="Y", KURST_TEXT=text))
    new = pd.DataFrame(rows)
    R["tcurr"] = pd.concat([R["tcurr"], new[R["tcurr"].columns]], ignore_index=True)
    return new[R["tcurr"].columns]


def answer_key(sim, R):
    """The planted events with their simulated impact on the operating result (EUR, - = worse)."""
    ac = pd.DataFrame(sim.acdoca)
    af = pd.DataFrame(sim.afru)
    fx = {m: avg for m, (avg, _) in FX_2027.items()}
    impact = dict(sim.impact)
    std = sim.ref.std
    # E27-03 material price: what the surcharge added to the aluminium invoices
    e = EVENTS_2027[2]
    al = ac[(ac.RACCT == "601000") & (ac.MATNR == e["material"]) & (ac.POPER >= 2)]
    to_eur = al.RBUKRS.map({"FR01": 1.0, "US01": BUDGET_FX})     # non-FX effects at the budget rate
    impact[e["event_id"]] = -(al.HSL * (1 - 1 / e["factor"]) / to_eur).sum()
    # E27-04 scrap: kg of Inconel for the extra scrapped parts, at the budget price
    e = EVENTS_2027[3]
    hx = af[(af.MATNR == e["material"]) & (af.VORNR == "0010")]
    extra_parts = (hx.XMNGA - hx.LMNGA * C.SCRAP_RATE).sum()
    kg = R["bom"][R["bom"].MATNR == e["material"]].MENGE.iloc[0]
    impact[e["event_id"]] = -extra_parts * kg * std[("FR10", "RM-IN718-BAR")] * (1 + MATERIAL_INCREASE)
    # E27-05 efficiency: extra machine hours on US-5AX, valued at the 2027 activity rate
    e = EVENTS_2027[4]
    us = af[(af.ARBPL == e["work_center"]) & af.BUDAT.map(lambda d: d.month >= 4)]
    extra_hours = (us.ISM01 * (1 - 1 / e["factor"])).sum()
    rate = sim.activity_rate(e["work_center"], YEAR)
    impact[e["event_id"]] = -extra_hours * rate / BUDGET_FX
    # E27-09 FX: US01 revenue at the actual monthly rates instead of the budget rate.
    # (Costs move the other way, so the net effect on the result is much smaller: see basis.)
    us01 = ac[(ac.RBUKRS == "US01") & ~ac.RACCT.str.startswith("9")]
    effect = -us01.HSL / us01.POPER.map(fx) + us01.HSL / BUDGET_FX       # result in EUR: actual - budget rate
    is_revenue = us01.RACCT.str.startswith("7")
    impact["E27-09"] = effect[is_revenue].sum()
    fx_net = effect.sum()
    # E27-01 volume was counted in USD: convert at the budget rate (FX is E27-09's job)
    impact["E27-01"] = impact.get("E27-01", 0.0) / BUDGET_FX
    notes = {
        "E27-01": "lost units x budget price (revenue only, at the budget rate)",
        "E27-02": "units sold x budget price x 4%",
        "E27-03": "aluminium invoices x (1 - 1/1.08), US at the budget rate",
        "E27-04": f"{extra_parts:,.0f} extra scrapped parts x {kg:g} kg x budget price",
        "E27-05": f"{extra_hours:,.0f} extra machine hours x {rate:,.2f} USD (activity value, not cash),"
                  " at the budget rate",
        "E27-06": "salaries + social charges x 1.5%",
        "E27-07": "2 FTE x budget salary + social charges, March to June",
        "E27-08": "invoice amount",
        "E27-09": f"US01 revenue at the actual monthly rates - at the budget rate 1.15"
                  f" (net effect on the result, costs included: {fx_net:,.0f} EUR)",
    }
    rows = [dict(event_id=e["event_id"], start=e["start"], end=e["end"], company_code=e["company"],
                 scope=e["scope"], variance_type=e["variance_type"], effect=e["effect"],
                 impact_eur=round(impact.get(e["event_id"], 0.0), 0), basis=notes[e["event_id"]])
            for e in EVENTS_2027]
    return pd.DataFrame(rows)


def simulate(db_path=DEFAULT_DB_PATH, ref_dir=PHASE0_REF_DIR, out_dir=EXPORT_2027_DIR,
             key_path=ANSWER_KEY_PATH, seed=SEED, run_date=date(YEAR, 7, 5)):
    """Write the 2027 SAP files + answer key. Returns {file: rows} and the answer key."""
    prices, fixed = read_budget(db_path)
    R = G.load_reference(ref_dir, None)
    R["sales_2027"] = pd.read_csv(ref_dir / "drv_sales_volume_2027.csv", dtype={"POPER": str})
    tcurr_2027 = add_2027_rates(R)
    sim = Simulator2027(R, prices, fixed, seed)
    sim.run()

    out_dir.mkdir(parents=True, exist_ok=True)
    tables = {"ACDOCA": G.fmt_tx(sim.acdoca, G.ACDOCA_SPEC),
              "AFKO_AFRU": G.fmt_tx(sim.afru, G.AFRU_SPEC),
              "MATDOC": G.fmt_tx(sim.matdoc, G.MATDOC_SPEC),
              "TCURR_2027": G.fmt_tcurr(tcurr_2027)}
    for name, df in tables.items():
        write_se16n(df, out_dir / f"{name}.txt", name.split("_")[0], run_date)
    key = answer_key(sim, R)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key.to_csv(key_path, index=False, encoding="utf-8")
    return {f"{n}.txt": len(df) for n, df in tables.items()}, key


if __name__ == "__main__":
    if not DEFAULT_DB_PATH.exists():
        print(f"Database not found: {DEFAULT_DB_PATH}. Run Phases 2 to 5 and step 1 first.")
        sys.exit(1)
    try:
        counts, key = simulate()
    except RuntimeError as problem:
        print(problem)
        sys.exit(1)
    print(f"2027 actuals, January to June, written to {EXPORT_2027_DIR}")
    for name, n in counts.items():
        print(f"    {name:<16}{n:>6} rows")
    print(f"\n{len(key)} business events planted (answer key: {ANSWER_KEY_PATH.name}, NOT read by the engine)")
    pd.set_option("display.width", 160)
    print(key[["event_id", "variance_type", "scope", "impact_eur"]].to_string(index=False))
    print("\nNext: python -m helixa_variance.load_2027")
