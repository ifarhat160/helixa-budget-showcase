"""Planted data-quality anomalies.

Every anomaly is logged in sap_exports/_manifest/anomalies.csv with the record key,
so Phase 2 tests can assert that each one is caught (recall) and nothing else is
flagged (precision). Business events (price rises, efficiency loss...) are NOT
anomalies: they are real variances and are listed in business_events.csv.
"""
import copy
from datetime import timedelta

import numpy as np
import pandas as pd

UNKNOWN_CC = "499999"
UNKNOWN_ACCOUNT = "699999"
UNKNOWN_WC = "FR-5AXX"


def acdoca_key(r):
    return f"RBUKRS={r['RBUKRS']}|GJAHR={r['GJAHR']}|BELNR={r['BELNR']:010d}|DOCLN={r['DOCLN']:06d}"


class Injector:
    def __init__(self, sim, R, seed):
        self.sim, self.R = sim, R
        self.rng = np.random.default_rng(seed + 1)
        self.log = []
        self.used = set()

    def pick(self, rows, n, pred):
        cands = [r for r in rows if pred(r) and id(r) not in self.used]
        idx = self.rng.choice(len(cands), size=n, replace=False)
        chosen = [cands[i] for i in sorted(idx)]
        self.used.update(id(r) for r in chosen)
        return chosen

    def add(self, category, severity, table, key, field, injected, correct, description, check):
        self.log.append(dict(anomaly_id=f"A{len(self.log) + 1:02d}", category=category, severity=severity,
                             table=table, record_key=key, field=field, injected_value=injected,
                             correct_value=correct, description=description, expected_check=check))

    # ------------------------------------------------------------------ ACDOCA
    def acdoca(self):
        A = self.sim.acdoca
        nxt = lambda r: self.sim.num.next((r["RBUKRS"], r["GJAHR"], r["BLART"]), 5100000000)

        # 1. supplier invoice posted twice (new document number, same reference and amount)
        for r in self.pick(A, 3, lambda r: r["BLART"] == "RE" and r["LIFNR"] and r["RACCT"] == "601000"):
            dup = copy.deepcopy(r)
            dup["BELNR"] = nxt(r)
            dup["BUDAT"] = r["BUDAT"] + timedelta(days=int(self.rng.integers(1, 6)))
            if dup["BUDAT"].month != r["BUDAT"].month:
                dup["BUDAT"] = r["BUDAT"]
            A.append(dup)
            self.used.add(id(dup))
            self.add("duplicate_invoice", "high", "ACDOCA", acdoca_key(dup), "BELNR", f"{dup['BELNR']:010d}",
                     f"duplicate of {acdoca_key(r)}",
                     f"Supplier {r['LIFNR']} invoice {r['XBLNR']} posted twice",
                     "same RBUKRS+LIFNR+XBLNR+HSL on two BELNR")
        # 2. exact duplicate lines in the extract (export glitch)
        for r in self.pick(A, 2, lambda r: r["BLART"] in ("SA", "RE")):
            A.append(copy.deepcopy(r))
            self.add("duplicate_row", "medium", "ACDOCA", acdoca_key(r), "*", "row repeated", "single row",
                     "Identical line exported twice", "duplicate primary key RBUKRS+GJAHR+BELNR+DOCLN")
        # 3. unknown cost center
        for r in self.pick(A, 4, lambda r: r["RACCT"] in ("625100", "606300", "626000") and r["RBUKRS"] == "FR01"):
            self.add("unknown_cost_center", "high", "ACDOCA", acdoca_key(r), "RCNTR", UNKNOWN_CC, r["RCNTR"],
                     "Cost center not in CSKS", "RCNTR not found in CSKS_CSKT")
            r["RCNTR"] = UNKNOWN_CC
        # 4. cost center of the other company code
        for r in self.pick(A, 2, lambda r: r["RBUKRS"] == "FR01" and r["RACCT"] == "615200"):
            self.add("cost_center_company_mismatch", "high", "ACDOCA", acdoca_key(r), "RCNTR", "510100",
                     r["RCNTR"], "FR01 posting on a US01 cost center", "CSKS.BUKRS <> ACDOCA.RBUKRS")
            r["RCNTR"] = "510100"
        # 5. period does not match posting date
        for r in self.pick(A, 3, lambda r: r["BLART"] == "RE" and r["BUDAT"].month < 12):
            self.add("wrong_period", "high", "ACDOCA", acdoca_key(r), "POPER", f"{r['POPER'] + 1:03d}",
                     f"{r['POPER']:03d}", "POPER is one month after BUDAT", "POPER <> month(BUDAT) and POPER <= 012")
            r["POPER"] += 1
        # 6. special period 013 (year-end adjustment: legitimate but must be handled)
        for r in self.pick(A, 1, lambda r: r["GJAHR"] == 2025 and r["BUDAT"].month == 12 and r["BLART"] == "SA"
                           and r["RACCT"] == "603100"):
            self.add("special_period", "info", "ACDOCA", acdoca_key(r), "POPER", "013", "012",
                     "Year-end adjustment in special period 013", "POPER > 012: map to period 012")
            r["POPER"] = 13
        # 7. account not in chart of accounts
        for r in self.pick(A, 1, lambda r: r["RACCT"] == "606300"):
            self.add("unknown_account", "high", "ACDOCA", acdoca_key(r), "RACCT", UNKNOWN_ACCOUNT, r["RACCT"],
                     "G/L account not in SKA1", "RACCT not found in SKA1_SKAT")
            r["RACCT"] = UNKNOWN_ACCOUNT
        # 8. revenue with the wrong sign
        for r in self.pick(A, 1, lambda r: r["RACCT"] == "701000"):
            self.add("sign_error", "high", "ACDOCA", acdoca_key(r), "HSL", f"{-r['HSL']:.2f}", f"{r['HSL']:.2f}",
                     "Revenue posted as a debit", "701000 line with HSL > 0")
            for f in ("WSL", "HSL", "KSL", "MSL"):
                r[f] = -r[f]
        # 9. decimal shift (x100)
        for r in self.pick(A, 2, lambda r: r["RACCT"] in ("625100", "622600") and r["RBUKRS"] == "FR01"):
            self.add("decimal_shift", "high", "ACDOCA", acdoca_key(r), "HSL", f"{r['HSL'] * 100:.2f}",
                     f"{r['HSL']:.2f}", "Amount entered 100x too high", "amount outlier vs account history (z-score)")
            for f in ("WSL", "HSL", "KSL"):
                r[f] = round(r[f] * 100, 2)
        # 10. missing cost center on a cost account
        for r in self.pick(A, 2, lambda r: r["RACCT"] == "615200"):
            self.add("missing_cost_center", "medium", "ACDOCA", acdoca_key(r), "RCNTR", "", r["RCNTR"],
                     "Cost line without cost center", "primary cost account 6xxxxx with empty RCNTR (except 601/603)")
            r["RCNTR"] = ""
        # 11. US01 group amount not converted
        for r in self.pick(A, 1, lambda r: r["RBUKRS"] == "US01" and r["RACCT"] == "641000"):
            self.add("fx_not_converted", "high", "ACDOCA", acdoca_key(r), "KSL", f"{r['HSL']:.2f}",
                     f"{r['KSL']:.2f}", "KSL equals HSL in USD (no EUR conversion)",
                     "KSL <> HSL / TCURR M rate (tolerance 0.5%)")
            r["KSL"] = r["HSL"]

    # ------------------------------------------------------------------ others
    def matdoc(self):
        M = self.sim.matdoc
        for r in self.pick(M, 1, lambda r: r["BWART"] == "101" and r["LIFNR"]):
            M.append(copy.deepcopy(r))
            self.add("duplicate_row", "medium", "MATDOC", f"MBLNR={r['MBLNR']:010d}|MJAHR={r['MJAHR']}|ZEILE=0001",
                     "*", "row repeated", "single row", "Goods receipt exported twice",
                     "duplicate primary key MBLNR+MJAHR+ZEILE")
        for r in self.pick(M, 1, lambda r: r["BWART"] == "261" and r["MATNR"] == "RM-IN718-BAR"):
            key = f"MBLNR={r['MBLNR']:010d}|MJAHR={r['MJAHR']}|ZEILE=0001"
            self.add("component_not_in_bom", "medium", "MATDOC", key, "MATNR", "RM-AL7050-PL", r["MATNR"],
                     "Wrong raw material issued to an HX-1003 order", "261 MATNR not in STKO_STPO of the order material")
            r["MATNR"] = "RM-AL7050-PL"
            r["DMBTR"] = round(r["MENGE"] * self.sim.ref.std[(r["WERKS"], "RM-AL7050-PL")], 2)

    def afru(self):
        F = self.sim.afru
        key = lambda r: f"RUECK={r['RUECK']:010d}|RMZHL={r['RMZHL']:08d}"
        for r in self.pick(F, 1, lambda r: r["ARBPL"] == "FR-5AX"):
            self.add("hours_outlier", "high", "AFKO_AFRU", key(r), "ISM01", f"{r['ISM01'] * 10:.3f}",
                     f"{r['ISM01']:.3f}", "Confirmation typed with an extra digit",
                     "ISM01 / (LMNGA+XMNGA) > 3x routing VGW01")
            r["ISM01"] = round(r["ISM01"] * 10, 2)
        for r in self.pick(F, 1, lambda r: r["ARBPL"] == "FR-5AX"):
            self.add("unknown_work_center", "medium", "AFKO_AFRU", key(r), "ARBPL", UNKNOWN_WC, r["ARBPL"],
                     "Work center not in CRHD", "ARBPL not found in CRHD")
            r["ARBPL"] = UNKNOWN_WC

    def tcurr(self):
        t = self.R["tcurr"].copy()
        mask = (t.KURST == "C") & (t.GDATU == "30.09.2026")
        inv = str(99999999 - 20260930)
        self.add("missing_fx_rate", "medium", "TCURR", f"KURST=C|FCURR=EUR|TCURR=USD|GDATU={inv}", "*",
                 "row missing", f"{t[mask].UKURS.iloc[0]:.5f}", "Closing rate for 09.2026 missing",
                 "one M and one C rate per month 01.2025-12.2026")
        self.R["tcurr_export"] = t[~mask]


def inject_all(sim, R, seed):
    inj = Injector(sim, R, seed)
    inj.acdoca()
    inj.matdoc()
    inj.afru()
    inj.tcurr()
    # keep the extract in a realistic order (by company, year, document, line)
    sim.acdoca.sort(key=lambda r: (r["RBUKRS"], r["GJAHR"], r["BELNR"], r["DOCLN"]))
    sim.matdoc.sort(key=lambda r: (r["MJAHR"], r["MBLNR"]))
    return pd.DataFrame(inj.log)
