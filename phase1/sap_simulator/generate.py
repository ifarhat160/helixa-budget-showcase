"""Generate 24 months of Helixa Aerospace SAP exports from the Phase 0 reference data.

Usage (from the phase1 folder):
    python -m sap_simulator --ref ../phase0/reference-data --out sap_exports
    python -m sap_simulator --suppliers path/to/LFA1_from_smart_ap.csv   # swap suppliers
"""
import argparse
import calendar
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

from . import config as C
from .anomalies import inject_all
from .sap_format import alpha, pad, sap_amount, sap_date, sap_qty, write_se16n

HERE = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- reference
def load_reference(ref: Path, suppliers: Path | None):
    r = lambda name: pd.read_csv(ref / name, dtype=str, keep_default_na=False)
    R = dict(
        t001=r("T001_company_codes.csv"), t001w=r("T001W_plants.csv"),
        csks=r("CSKS_CSKT_cost_centers.csv"), ska1=r("SKA1_SKAT_accounts.csv"),
        mara=r("MARA_materials.csv"), mbew=r("MBEW_valuation.csv"),
        bom=r("STKO_STPO_bom.csv"), crhd=r("CRHD_work_centers.csv"),
        routing=r("PLKO_PLPO_routings.csv"), tcurr=r("TCURR_fx_rates.csv"),
        headcount=r("drv_headcount_2027.csv"), params=r("drv_parameters.csv"),
        lfa1=pd.read_csv(suppliers or ref / "LFA1_suppliers_PLACEHOLDER.csv",
                         dtype=str, keep_default_na=False),
    )
    for col in ("STPRS", "SELLING_PRICE"):
        R["mbew"][col] = pd.to_numeric(R["mbew"][col], errors="coerce")
    R["bom"]["MENGE"] = R["bom"]["MENGE"].astype(float)
    R["routing"]["VGW01"] = R["routing"]["VGW01"].astype(float)
    R["crhd"]["RATE_PER_HOUR"] = R["crhd"]["RATE_PER_HOUR"].astype(float)
    R["headcount"]["FTE"] = R["headcount"]["FTE"].astype(float)
    R["tcurr"]["UKURS"] = R["tcurr"]["UKURS"].astype(float)
    R["params"]["VALUE"] = R["params"]["VALUE"].astype(float)
    return R


class Ref:
    """Convenience lookups over the reference tables."""

    def __init__(self, R):
        self.R = R
        self.plant_bukrs = dict(zip(R["t001w"].WERKS, R["t001w"].BUKRS))
        self.bukrs_plant = {v: k for k, v in self.plant_bukrs.items()}
        self.currency = dict(zip(R["t001"].BUKRS, R["t001"].WAERS))
        self.std = {(r.BWKEY, r.MATNR): r.STPRS for r in R["mbew"].itertuples()}
        self.sell = {r.MATNR: r.SELLING_PRICE for r in R["mbew"].itertuples()
                     if not pd.isna(r.SELLING_PRICE)}
        self.wc = R["crhd"].set_index("ARBPL")
        self.unit = dict(zip(R["mara"].MATNR, R["mara"].MEINS))
        self.cc_bukrs = dict(zip(R["csks"].KOSTL, R["csks"].BUKRS))
        p = R["params"]
        self.param = {(r.SCOPE, r.DRIVER): r.VALUE for r in p.itertuples()}
        fx = R["tcurr"]
        self.fx_avg = {(int(d[6:]), int(d[3:5])): u for k, d, u in
                       zip(fx.KURST, fx.GDATU, fx.UKURS) if k == "M"}
        self.fx_budget = {int(d[6:]): u for k, d, u in zip(fx.KURST, fx.GDATU, fx.UKURS) if k == "P"}

    def bom(self, mat):
        return self.R["bom"][self.R["bom"].MATNR == mat]

    def routing(self, mat):
        return self.R["routing"][self.R["routing"].MATNR == mat]

    def supplier(self, bukrs, material=None, account=None):
        """Supplier for a material (SUPPLIES column) or service account, in the company's currency.
        Returns '' when the supplier file has no match: the swap-in Smart AP list may not cover all."""
        cur = self.currency[bukrs]
        for r in self.R["lfa1"].itertuples():
            if r.WAERS != cur:
                continue
            supplies = [s.strip() for s in str(r.SUPPLIES).split(";")]
            if material and material in supplies:
                return r.LIFNR
            if account and not material and str(r.DEFAULT_ACCOUNT) == account:
                return r.LIFNR
        return ""


# --------------------------------------------------------------------------- helpers
def periods():
    y, m = C.START.year, C.START.month
    for _ in range(C.MONTHS):
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def ym(y, m):
    return f"{y}-{m:02d}"


def event_active(ev, y, m):
    return ev["start"] <= ym(y, m) <= ev["end"]


def events(kind, y, m):
    return [e for e in C.EVENTS if e["kind"] == kind and event_active(e, y, m)]


def bdays(y, m):
    return [d.date() for d in pd.bdate_range(date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]))]


def last_bday(y, m):
    return bdays(y, m)[-1]


class Numbers:
    """SAP-like number ranges."""

    def __init__(self):
        self.c = defaultdict(int)

    def next(self, key, start):
        self.c[key] += 1
        return start + self.c[key] - 1


# --------------------------------------------------------------------------- simulation
class Simulator:
    def __init__(self, R, seed=C.SEED):
        self.ref = Ref(R)
        self.rng = np.random.default_rng(seed)
        self.fake = Faker("fr_FR")
        self.fake.seed_instance(seed)
        self.num = Numbers()
        self.users = {"FR01": [self._user() for _ in range(4)], "US01": [self._user() for _ in range(3)]}
        self.acdoca, self.afru, self.matdoc, self.acdocp = [], [], [], []
        self.hours = defaultdict(float)  # (bukrs, y, m, kostl) -> machine hours

    def _user(self):
        return (self.fake.first_name()[0] + self.fake.last_name()).upper().replace(" ", "")[:12]

    def noise(self, width):
        return 1 + self.rng.uniform(-width, width)

    # ---- volumes
    def sales_volume(self, mat, plant, y, m):
        season = C.SEASONALITY[plant].get(m, 1.0)
        v = C.BASE_VOLUME[mat] * C.YEAR_LEVEL[y] * season * self.noise(C.VOLUME_NOISE)
        for e in events("volume", y, m):
            if e["material"] == mat:
                v *= e["factor"]
        return max(1, int(round(v)))

    # ---- ACDOCA document builder
    def doc(self, bukrs, budat, blart, lines, xblnr="", first_line=1, poper=None):
        y = budat.year
        start = {"RV": 9000000000, "RE": 5100000000, "SA": 100000000, "AF": 200000000,
                 "CO": 300000000, "WA": 4900000000}[blart]
        belnr = self.num.next((bukrs, y, blart), start)
        cur = self.ref.currency[bukrs]
        rate = 1.0 if cur == "EUR" else self.ref.fx_avg[(y, budat.month)]
        user = self.users[bukrs][int(self.rng.integers(len(self.users[bukrs])))]
        bldat = budat - timedelta(days=int(self.rng.integers(0, 6))) if blart == "RE" else budat
        for i, ln in enumerate(lines):
            hsl = round(ln["amount"], 2)
            self.acdoca.append(dict(
                RLDNR="0L", RBUKRS=bukrs, GJAHR=y, BELNR=belnr, DOCLN=first_line + i, BLART=blart,
                BLDAT=bldat, BUDAT=budat, POPER=poper or budat.month, RACCT=ln["racct"],
                RCNTR=ln.get("kostl", ""), AUFNR=ln.get("aufnr", ""), MATNR=ln.get("matnr", ""),
                WERKS=ln.get("werks", self.ref.bukrs_plant[bukrs]), LIFNR=ln.get("lifnr", ""),
                XBLNR=xblnr, RWCUR=cur, WSL=hsl, RHCUR=cur, HSL=hsl, RKCUR="EUR",
                KSL=round(hsl / rate, 2), MSL=ln.get("qty", 0.0), RUNIT=ln.get("unit", ""),
                SGTXT=ln.get("text", ""), USNAM=user))
        return belnr

    def invoice_ref(self, lifnr, y):
        return f"F{y % 100}-{int(self.rng.integers(10000, 99999))}"

    # ---- production, goods movements, activity allocation
    def run_production(self, y, m):
        for plant, bukrs in self.ref.plant_bukrs.items():
            fert = [k for k in C.BASE_VOLUME if (plant, k) in self.ref.std]
            qty = {mat: self.sales_volume(mat, plant, y, m) for mat in fert}
            if "HX-1004" in qty:
                qty["HX-2001"] = 2 * qty["HX-1004"]  # semi-finished hinge arms
            self.month_sales = getattr(self, "month_sales", {})
            self.month_sales[(plant, y, m)] = {k: v for k, v in qty.items() if k != "HX-2001"}
            consumption = defaultdict(float)
            days = bdays(y, m)
            for mat, total in qty.items():
                scrap_rate = C.SCRAP_RATE
                for e in events("scrap", y, m):
                    if e["material"] == mat:
                        scrap_rate = e["scrap"]
                for half, good in enumerate((total // 2, total - total // 2)):
                    aufnr = self.num.next("AUFNR", 1000001)
                    gstrp = days[0] if half == 0 else days[len(days) // 2]
                    gltrp = days[len(days) // 2 - 1] if half == 0 else days[-1]
                    scrap = int(round(good * scrap_rate * self.noise(0.5)))
                    # 261 component issues
                    for b in self.ref.bom(mat).itertuples():
                        q = round(b.MENGE * (good + scrap) * self.noise(C.CONSUMPTION_NOISE), 3)
                        if self.ref.unit[b.IDNRK] == "EA":
                            q = round(q)
                        consumption[b.IDNRK] += q
                        self.mvt(bukrs, plant, gstrp, "261", b.IDNRK, q, aufnr=aufnr)
                    # 101 receipt of finished / semi-finished goods
                    self.mvt(bukrs, plant, gltrp, "101", mat, good, aufnr=aufnr)
                    # confirmations + activity allocation
                    rueck = self.num.next("RUECK", 1)
                    for op in self.ref.routing(mat).itertuples():
                        eff = self.noise(C.EFFICIENCY_NOISE)
                        for e in events("efficiency", y, m):
                            if e["work_center"] == op.ARBPL:
                                eff *= e["factor"]
                        hours = round(op.VGW01 * (good + scrap) * eff, 2)
                        wc = self.ref.wc.loc[op.ARBPL]
                        self.afru.append(dict(
                            AUFNR=aufnr, AUART="PP01", MATNR=mat, WERKS=plant, GAMNG=good,
                            GSTRP=gstrp, GLTRP=gltrp, RUECK=rueck, RMZHL=int(op.VORNR) // 10,
                            VORNR=op.VORNR, ARBPL=op.ARBPL, LMNGA=good, XMNGA=scrap,
                            MEINH="EA", ISM01=hours, ILE01="H", BUDAT=gltrp))
                        self.hours[(bukrs, y, m, wc.KOSTL)] += hours
                        rate = self.activity_rate(op.ARBPL, y)
                        self.doc(bukrs, gltrp, "CO", [
                            dict(racct="943000", kostl=wc.KOSTL, amount=-hours * rate, qty=-hours,
                                 unit="H", text=f"Activity {op.ARBPL}"),
                            dict(racct="943000", aufnr=aufnr, matnr=mat, amount=hours * rate,
                                 qty=hours, unit="H", text=f"Activity {op.ARBPL}")])
            self.purchases(bukrs, plant, y, m, consumption)

    def activity_rate(self, arbpl, y):
        """Plan activity price: CRHD rate is the 2026 rate; 2025 is one increase lower (G)."""
        return self.ref.wc.loc[arbpl].RATE_PER_HOUR / (1.025 if y == 2025 else 1.0)

    def mvt(self, bukrs, plant, budat, bwart, matnr, qty, aufnr="", lifnr="", ebeln=""):
        mblnr = self.num.next(("MBLNR", budat.year), 4900000001 if bwart == "101" and lifnr else 4910000001)
        self.matdoc.append(dict(
            MBLNR=mblnr, MJAHR=budat.year, ZEILE=1, BWART=bwart, MATNR=matnr, WERKS=plant,
            LGORT="0001" if matnr.startswith(("RM", "PP")) else "0002",
            SHKZG="H" if bwart == "261" else "S", MENGE=qty, MEINS=self.ref.unit[matnr],
            DMBTR=round(qty * self.ref.std[(plant, matnr)], 2), WAERS=self.ref.currency[bukrs],
            BUDAT=budat, AUFNR=aufnr, LIFNR=lifnr, EBELN=ebeln))

    def price_index(self, mat, y, m):
        idx = 0.98 if y == 2025 else 1.0  # MBEW standards are the 2026 standards (G)
        for e in events("price", y, m):
            if e["material"] == mat:
                idx *= e["factor"]
        return idx

    def purchases(self, bukrs, plant, y, m, consumption):
        """Raw material receipts (MATDOC 101) and supplier invoices (ACDOCA 601000)."""
        days = bdays(y, m)
        logistics = "430100" if bukrs == "FR01" else "530100"
        for mat, cons in sorted(consumption.items()):
            if self.ref.unit[mat] == "EA" and not mat.startswith("PP"):
                continue  # semi-finished parts are produced, not bought
            lifnr = self.ref.supplier(bukrs, material=mat)
            total = cons * self.noise(0.06)  # stock build / draw (G)
            stock_change = 0.0
            n = int(self.rng.integers(1, 4))
            for k in range(n):
                q = round(total / n, 3) if self.ref.unit[mat] != "EA" else round(total / n)
                gr = days[min(len(days) - 1, k * len(days) // n + int(self.rng.integers(0, 3)))]
                ebeln = str(self.num.next("EBELN", 4500000001))
                self.mvt(bukrs, plant, gr, "101", mat, q, lifnr=lifnr, ebeln=ebeln)
                price = self.ref.std[(plant, mat)] * self.price_index(mat, y, m) * self.noise(0.015)
                inv = min(days[-1], gr + timedelta(days=int(self.rng.integers(0, 4))))
                self.doc(bukrs, inv, "RE", [dict(racct="601000", kostl=logistics, matnr=mat,
                         lifnr=lifnr, amount=q * price, qty=q, unit=self.ref.unit[mat],
                         text=f"PO {ebeln}")], xblnr=self.invoice_ref(lifnr, y), first_line=2)
                stock_change += q
            # 603100 change in stock at standard: stock increase reduces expense
            delta = (stock_change - cons) * self.ref.std[(plant, mat)]
            self.doc(bukrs, days[-1], "SA", [dict(racct="603100", kostl=logistics, matnr=mat,
                     amount=-delta, text="Change in stock")], first_line=1)

    # ---- revenue
    def revenue(self, y, m):
        for (plant, yy, mm), sales in self.month_sales.items():
            if (yy, mm) != (y, m):
                continue
            bukrs = self.ref.plant_bukrs[plant]
            days = bdays(y, m)
            for mat, q in sales.items():
                price = self.ref.sell[mat] * (1 + C.SELLING_PRICE_INCREASE_2026 if y == 2026 else 1)
                parts = np.array_split(np.arange(q), 4)
                for k, part in enumerate(parts):
                    if len(part) == 0:
                        continue
                    d = days[min(len(days) - 1, (k + 1) * len(days) // 4 - 1)]
                    self.doc(bukrs, d, "RV", [dict(racct="701000", matnr=mat, werks=plant,
                             amount=-len(part) * price * self.noise(0.01), qty=-len(part),
                             unit="EA", text="Billing")], first_line=2)
            if m in (3, 9):  # NRE / repair services twice a year (G)
                amt = 25000 if bukrs == "FR01" else 18000
                self.doc(bukrs, days[-3], "RV", [dict(racct="706000", amount=-amt * self.noise(0.3),
                         text="NRE / repair services")], first_line=2)

    # ---- period costs
    def period_costs(self, y, m):
        days = bdays(y, m)
        for bukrs in self.ref.currency:
            cur_scope = bukrs
            prod_cc = [k for (b, yy, mm, k), h in self.hours.items() if b == bukrs and (yy, mm) == (y, m)]
            # consumables (tools on machining hours, chemicals on surface hours)
            for kostl in sorted(set(prod_cc)):
                h = self.hours[(bukrs, y, m, kostl)]
                plant = self.ref.bukrs_plant[bukrs]
                surface = kostl.endswith("0300")
                mat = "CS-CHEM" if surface else "CS-TOOLS"
                q = round(h * (C.CHEM_LITRES_PER_SURF_HOUR if surface else 1 / 40) * self.noise(0.1))
                if q <= 0:
                    continue
                lifnr = self.ref.supplier(bukrs, material=mat)
                price = self.ref.std[(plant, mat)] * self.price_index(mat, y, m)
                self.doc(bukrs, days[int(self.rng.integers(len(days)))], "RE", [dict(
                    racct="602100", kostl=kostl, matnr=mat, lifnr=lifnr, amount=q * price, qty=q,
                    unit=self.ref.unit[mat], text="Consumables")], xblnr=self.invoice_ref(lifnr, y), first_line=2)
            # energy: one invoice per plant, one line per production cost center
            kwh_h = self.ref.param[("ALL", "energy_kwh_per_machine_hour")]
            price = self.ref.param[(cur_scope, "energy_price")] * (0.96 if y == 2025 else 1.0)
            lines = [dict(racct="606100", kostl=k, amount=self.hours[(bukrs, y, m, k)] * kwh_h * price
                          * self.noise(0.05), qty=round(self.hours[(bukrs, y, m, k)] * kwh_h), unit="KWH",
                          text="Electricity") for k in sorted(set(prod_cc))]
            self.doc(bukrs, days[-5], "RE", lines, xblnr=f"EN{y}{m:02d}{bukrs[:2]}", first_line=2)
            # subcontracting (FR only): heat treatment / external NDT per unit
            if bukrs == "FR01":
                sales = self.month_sales[("FR10", y, m)]
                lifnr = self.ref.supplier(bukrs, account="611000")
                for mat, rate in C.SUBCONTRACT_PER_UNIT.items():
                    self.doc(bukrs, days[-4], "RE", [dict(racct="611000", kostl="420200", matnr=mat,
                             lifnr=lifnr, amount=sales[mat] * rate * self.noise(0.04), qty=sales[mat],
                             unit="EA", text="Heat treatment / NDT")], xblnr=self.invoice_ref(lifnr, y), first_line=2)
            # fixed costs
            for (b, kostl, racct), base in C.FIXED_COSTS.items():
                if b != bukrs:
                    continue
                amt = base * (0.975 if y == 2025 else 1.0) * self.noise(C.FIXED_NOISE)
                if racct == "613200":
                    amt = base * (0.975 if y == 2025 else 1.0)  # rent is flat
                if racct == "622600" and m == 3:
                    amt *= 3  # statutory audit fees (G)
                self.doc(bukrs, days[int(self.rng.integers(len(days)))], "RE",
                         [dict(racct=racct, kostl=kostl, amount=amt, text="Invoice")],
                         xblnr=self.invoice_ref("", y), first_line=2)
            for e in events("one_off", y, m):
                if self.ref.cc_bukrs[e["kostl"]] == bukrs:
                    self.doc(bukrs, days[10], "RE", [dict(racct=e["account"], kostl=e["kostl"],
                             amount=e["amount"], text="Spindle overhaul FR-5AX")],
                             xblnr=self.invoice_ref("", y), first_line=2)
            # payroll
            self.doc(bukrs, days[-1], "SA", self.payroll_lines(bukrs, y, m, actual=True))
            # depreciation
            self.doc(bukrs, days[-1], "AF", [dict(racct="681100", kostl=k, amount=v, text="Depreciation")
                                            for k, v in C.DEPRECIATION.items() if self.ref.cc_bukrs[k] == bukrs])
            # realised FX on USD customer receipts (FR01 only) (G)
            if bukrs == "FR01":
                fx = self.rng.normal(0, 1500)
                self.doc(bukrs, days[-1], "SA", [dict(racct="666000" if fx > 0 else "766000",
                         kostl="490200", amount=fx, text="Realised FX")])
            self.assessment(bukrs, y, m, days[-1])

    def payroll_lines(self, bukrs, y, m, actual):
        hc = self.ref.R["headcount"]
        hc = hc[hc.BUKRS == bukrs]
        salary = self.ref.param[(bukrs, "average_gross_salary")] * C.SALARY_INDEX[y]
        social = self.ref.param[(bukrs, "social_charge_rate")]
        delta = C.HEADCOUNT_DELTA[y][bukrs]
        lines = []
        for i, r in enumerate(hc.itertuples()):
            fte = r.FTE + (delta if i == 0 else 0)  # 2025/26 reductions sit on the first cost center (G)
            if actual:
                for e in events("headcount", y, m):
                    if e["kostl"] == r.KOSTL:
                        fte += e["fte"]
            # France pays a 13th month in December (G)
            months = 13 if bukrs == "FR01" else 12
            factor = (2 if (bukrs == "FR01" and m == 12) else 1) / months
            sal = fte * salary * factor * (self.noise(0.015) if actual else 1)
            lines.append(dict(racct="641000", kostl=r.KOSTL, amount=sal, qty=fte, unit="FTE", text="Payroll"))
            lines.append(dict(racct="645000", kostl=r.KOSTL, amount=sal * social, text="Social charges"))
        return lines

    def assessment(self, bukrs, y, m, d):
        senders = C.ASSESSMENT_SENDERS[bukrs]
        recv = {k: h for (b, yy, mm, k), h in self.hours.items()
                if b == bukrs and (yy, mm) == (y, m) and k not in senders}
        tot_h = sum(recv.values())
        lines = []
        for s in senders:
            cost = sum(l["HSL"] for l in self.acdoca if l["RBUKRS"] == bukrs and l["GJAHR"] == y
                       and l["POPER"] == m and l["RCNTR"] == s)
            lines.append(dict(racct="944000", kostl=s, amount=-cost, text="Assessment"))
            lines += [dict(racct="944000", kostl=k, amount=cost * h / tot_h, text=f"Assessment from {s}")
                      for k, h in sorted(recv.items())]
        self.doc(bukrs, d, "CO", lines)

    # ---- plan (ACDOCP)
    def plan(self):
        y = C.PLAN_YEAR
        rate = self.ref.fx_budget[y]
        for bukrs in self.ref.currency:
            plant = self.ref.bukrs_plant[bukrs]
            cur = self.ref.currency[bukrs]
            r = 1.0 if cur == "EUR" else rate

            def add(m, racct, amount, kostl="", matnr="", qty=0.0, unit=""):
                self.acdocp.append(dict(RLDNR="0L", RBUKRS=bukrs, GJAHR=y, POPER=m,
                    CATEGORY=C.PLAN_CATEGORY, RACCT=racct, RCNTR=kostl, MATNR=matnr, WERKS=plant,
                    RHCUR=cur, HSL=round(amount, 2), RKCUR="EUR", KSL=round(amount / r, 2),
                    MSL=round(qty, 3), RUNIT=unit))

            for m in range(1, 13):
                hours = defaultdict(float)
                season = C.SEASONALITY[plant].get(m, 1.0)
                vol = {k: round(v * season) for k, v in C.BASE_VOLUME.items() if (plant, k) in self.ref.std}
                if "HX-1004" in vol:
                    vol["HX-2001"] = 2 * vol["HX-1004"]
                cons = defaultdict(float)
                for mat, q in vol.items():
                    if mat in self.ref.sell:
                        add(m, "701000", -q * self.ref.sell[mat] * (1 + C.SELLING_PRICE_INCREASE_2026),
                            matnr=mat, qty=-q, unit="EA")
                    for b in self.ref.bom(mat).itertuples():
                        cons[b.IDNRK] += b.MENGE * q * (1 + C.SCRAP_RATE)
                    for op in self.ref.routing(mat).itertuples():
                        h = op.VGW01 * q * (1 + C.SCRAP_RATE)
                        kostl = self.ref.wc.loc[op.ARBPL].KOSTL
                        hours[kostl] += h
                        amt = h * self.activity_rate(op.ARBPL, y)
                        add(m, "943000", -amt, kostl=kostl, qty=-h, unit="H")
                        add(m, "943000", amt, matnr=mat, qty=h, unit="H")
                logistics = "430100" if bukrs == "FR01" else "530100"
                for mat, q in cons.items():
                    if mat.startswith(("RM", "PP")):
                        add(m, "601000", q * self.ref.std[(plant, mat)], kostl=logistics, matnr=mat,
                            qty=q, unit=self.ref.unit[mat])
                kwh = self.ref.param[("ALL", "energy_kwh_per_machine_hour")]
                for k, h in hours.items():
                    add(m, "606100", h * kwh * self.ref.param[(bukrs, "energy_price")], kostl=k, qty=h * kwh, unit="KWH")
                    mat = "CS-CHEM" if k.endswith("0300") else "CS-TOOLS"
                    q = h * (C.CHEM_LITRES_PER_SURF_HOUR if mat == "CS-CHEM" else 1 / 40)
                    add(m, "602100", q * self.ref.std[(plant, mat)], kostl=k, matnr=mat, qty=q, unit=self.ref.unit[mat])
                if bukrs == "FR01":
                    for mat, rate_u in C.SUBCONTRACT_PER_UNIT.items():
                        add(m, "611000", vol[mat] * rate_u, kostl="420200", matnr=mat, qty=vol[mat], unit="EA")
                for (b, kostl, racct), base in C.FIXED_COSTS.items():
                    if b == bukrs:
                        add(m, racct, base * (3 if racct == "622600" and m == 3 else 1), kostl=kostl)
                for k, v in C.DEPRECIATION.items():
                    if self.ref.cc_bukrs[k] == bukrs:
                        add(m, "681100", v, kostl=k)
                for ln in self.payroll_lines(bukrs, y, m, actual=False):
                    add(m, ln["racct"], ln["amount"], kostl=ln["kostl"], qty=ln.get("qty", 0), unit=ln.get("unit", ""))
                if m in (3, 9):
                    add(m, "706000", -(25000 if bukrs == "FR01" else 18000))

    def run(self):
        for y, m in periods():
            self.run_production(y, m)
            self.revenue(y, m)
            self.period_costs(y, m)
        self.plan()


# --------------------------------------------------------------------------- export
def fmt_master(R, ref: Ref):
    out = {}
    out["T001"] = pd.DataFrame(dict(MANDT="100", BUKRS=R["t001"].BUKRS, BUTXT=R["t001"].BUTXT.map(lambda s: pad(s, 25)),
                                    ORT01=R["t001"].ORT01.map(lambda s: pad(s, 25)), LAND1=R["t001"].LAND1,
                                    WAERS=R["t001"].WAERS, KTOPL=R["t001"].KTOPL))
    out["T001W"] = pd.DataFrame(dict(MANDT="100", WERKS=R["t001w"].WERKS, NAME1=R["t001w"].NAME1.map(lambda s: pad(s, 30)),
                                     BWKEY=R["t001w"].WERKS, ORT01=R["t001w"].ORT01, LAND1=R["t001w"].LAND1))
    c = R["csks"]
    out["CSKS_CSKT"] = pd.DataFrame(dict(KOKRS=c.KOKRS, KOSTL=c.KOSTL.map(alpha), DATBI=c.DATBI, DATAB=c.DATAB,
                                         BUKRS=c.BUKRS, KOSAR=c.KOSAR, VERAK=c.VERAK.map(lambda s: pad(s, 20)),
                                         SPRAS=c.BUKRS.map({"FR01": "F", "US01": "E"}), KTEXT=c.KTEXT.map(lambda s: pad(s, 20))))
    a = R["ska1"]
    gvtyp = {"Revenue": "P", "Primary cost": "P", "Secondary cost": "S", "Financial": "N"}
    out["SKA1_SKAT"] = pd.DataFrame(dict(KTOPL=a.KTOPL, SAKNR=a.SAKNR.map(alpha), GLACCOUNT_TYPE=a.ACCOUNT_TYPE.map(gvtyp),
                                         SPRAS="E", TXT50=a.TXT50.map(lambda s: pad(s, 50))))
    mm = R["mbew"].merge(R["mara"], on="MATNR")
    out["MARA_MBEW"] = pd.DataFrame(dict(MATNR=mm.MATNR.map(lambda s: pad(s, 18)), MTART=mm.MTART, MATKL=mm.PROGRAM,
                                         MEINS=mm.MEINS, MAKTX=mm.MAKTX.map(lambda s: pad(s, 40)), BWKEY=mm.BWKEY,
                                         VPRSV="S", STPRS=mm.STPRS.map(sap_amount), PEINH=mm.PEINH, WAERS=mm.WAERS))
    b = R["bom"]
    out["STKO_STPO"] = pd.DataFrame(dict(MATNR=b.MATNR, WERKS=b.WERKS, STLAN="1", BMENG=sap_qty(1), POSNR=b.POSNR,
                                         IDNRK=b.IDNRK, MENGE=b.MENGE.map(sap_qty), MEINS=b.MEINS))
    w = R["crhd"]
    out["CRHD"] = pd.DataFrame(dict(OBJTY="A", ARBPL=w.ARBPL, WERKS=w.WERKS, KTEXT=w.KTEXT.map(lambda s: pad(s, 40)),
                                    KOSTL=w.KOSTL.map(alpha), LSTAR="MACHHR", TARIF=w.RATE_PER_HOUR.map(sap_amount),
                                    WAERS=w.WAERS, ANZMA=w.MACHINES, KAPAZ=w.CAPACITY_HOURS_MONTH.astype(float).map(sap_qty),
                                    KAPEH="H"))
    p = R["routing"]
    out["PLKO_PLPO"] = pd.DataFrame(dict(MATNR=p.MATNR, WERKS=p.WERKS, PLNTY="N", VORNR=p.VORNR, ARBPL=p.ARBPL,
                                         BMSCH=sap_qty(1), VGW01=p.VGW01.map(sap_qty), VGE01=p.VGE01))
    s = R["lfa1"]
    out["LFA1"] = pd.DataFrame(dict(LIFNR=s.LIFNR.map(alpha), NAME1=s.NAME1.map(lambda x: pad(x, 35)), LAND1=s.LAND1,
                                    KTOKK="KRED", WAERS=s.WAERS))
    return out


def fmt_tcurr(t):
    inv = t.GDATU.map(lambda d: str(99999999 - int(d[6:] + d[3:5] + d[:2])))  # SAP inverted date
    return pd.DataFrame(dict(MANDT="100", KURST=t.KURST, FCURR=t.FCURR, TCURR=t.TCURR, GDATU=inv,
                             UKURS=t.UKURS.map(lambda x: sap_amount(x, 5)), FFACT="1", TFACT="1"))


def fmt_tx(rows, spec):
    df = pd.DataFrame(rows)
    out = pd.DataFrame()
    for col, f in spec.items():
        out[col] = df[col].map(f) if f else df[col].astype(str)
    return out


DATE, AMT, QTY = sap_date, sap_amount, sap_qty
A10 = lambda v: alpha(v, 10)
A12 = lambda v: alpha(v, 12)
ACDOCA_SPEC = dict(RLDNR=None, RBUKRS=None, GJAHR=None, BELNR=A10, DOCLN=lambda v: f"{int(v):06d}", BLART=None,
                   BLDAT=DATE, BUDAT=DATE, POPER=lambda v: f"{int(v):03d}", RACCT=A10, RCNTR=A10, AUFNR=A12,
                   MATNR=lambda v: pad(v, 18), WERKS=None, LIFNR=A10, XBLNR=lambda v: pad(v, 16), RWCUR=None, WSL=AMT,
                   RHCUR=None, HSL=AMT, RKCUR=None, KSL=AMT, MSL=QTY, RUNIT=None, SGTXT=lambda v: pad(v, 50),
                   USNAM=lambda v: pad(v, 12))
ACDOCP_SPEC = dict(RLDNR=None, RBUKRS=None, GJAHR=None, POPER=lambda v: f"{int(v):03d}", CATEGORY=None, RACCT=A10,
                   RCNTR=A10, MATNR=lambda v: pad(v, 18), WERKS=None, RHCUR=None, HSL=AMT, RKCUR=None, KSL=AMT,
                   MSL=QTY, RUNIT=None)
AFRU_SPEC = dict(AUFNR=A12, AUART=None, MATNR=lambda v: pad(v, 18), WERKS=None, GAMNG=QTY, GSTRP=DATE, GLTRP=DATE,
                 RUECK=A10, RMZHL=lambda v: f"{int(v):08d}", VORNR=None, ARBPL=lambda v: pad(v, 8), LMNGA=QTY,
                 XMNGA=QTY, MEINH=None, ISM01=QTY, ILE01=None, BUDAT=DATE)
MATDOC_SPEC = dict(MBLNR=A10, MJAHR=None, ZEILE=lambda v: f"{int(v):04d}", BWART=None, MATNR=lambda v: pad(v, 18),
                   WERKS=None, LGORT=None, SHKZG=None, MENGE=QTY, MEINS=None, DMBTR=AMT, WAERS=None, BUDAT=DATE,
                   AUFNR=A12, LIFNR=A10, EBELN=None)


def build(ref_dir: Path, out_dir: Path, suppliers: Path | None = None, seed=C.SEED, run_date=date(2027, 1, 8)):
    R = load_reference(ref_dir, suppliers)
    sim = Simulator(R, seed)
    sim.run()
    manifest = inject_all(sim, R, seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = fmt_master(R, sim.ref)
    tables["TCURR"] = fmt_tcurr(R.get("tcurr_export", R["tcurr"]))
    tables["AFKO_AFRU"] = fmt_tx(sim.afru, AFRU_SPEC)
    tables["MATDOC"] = fmt_tx(sim.matdoc, MATDOC_SPEC)
    tables["ACDOCA"] = fmt_tx(sim.acdoca, ACDOCA_SPEC)
    tables["ACDOCP"] = fmt_tx(sim.acdocp, ACDOCP_SPEC)
    for name, df in tables.items():
        write_se16n(df, out_dir / f"{name}.txt", name.split("_")[0], run_date)
    mdir = out_dir / "_manifest"
    mdir.mkdir(exist_ok=True)
    manifest.to_csv(mdir / "anomalies.csv", index=False, encoding="utf-8")
    ev = pd.DataFrame(C.EVENTS)[["event_id", "start", "end", "scope", "kind", "effect"]]
    ev.to_csv(mdir / "business_events.csv", index=False, encoding="utf-8")
    counts = pd.DataFrame([(n, len(df)) for n, df in tables.items()], columns=["file", "rows"])
    counts.to_csv(mdir / "row_counts.csv", index=False)
    return tables, manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", type=Path, default=HERE.parent / "phase0" / "reference-data")
    ap.add_argument("--out", type=Path, default=HERE / "sap_exports")
    ap.add_argument("--suppliers", type=Path, default=None, help="LFA1 csv to use instead of the placeholder")
    ap.add_argument("--seed", type=int, default=C.SEED)
    a = ap.parse_args()
    tables, manifest = build(a.ref, a.out, a.suppliers, a.seed)
    for n, df in tables.items():
        print(f"{n + '.txt':<16}{len(df):>7} rows")
    print(f"{len(manifest)} anomalies -> {a.out / '_manifest' / 'anomalies.csv'}")
