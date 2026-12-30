"""Step 2: the manager simulator. It plays the 19 (fictional) cost center managers.

Real managers do not just "fill in the budget". They protect themselves:
they add a cushion, put last year's one-off back, spend the leftovers in December,
round everything up, or justify +8% with a vague word like "inflation".
The Phase 5 AI challenger must find these. To measure it, we need returns where
we KNOW what was injected: that is this simulator.

For every cost center it opens the Phase 3 template, applies a fixed scenario
(below), and saves the "returned" workbook. It also writes the ANSWER KEY,
simulation_answer_key.csv, one row per change:

    category  bias      a budget game the challenger SHOULD flag      (10 rows)
              honest    a real, well-explained change: should NOT be flagged
              untouched the manager sent the template back unchanged
              process   not a budget question: a broken file, a late manager

The key stays in a CSV, NOT in the database, on purpose: the challenger reads the
database, and it must not see the answers.

There is no randomness: the scenarios are a fixed table, so every run gives the
same files and the same key (easy to test, easy to explain in a portfolio).

Where the files go:
    default    phase4/simulated_returns/   the robot e-mails them back to you (step 5)
    --direct   phase4/returns/             skip e-mail, read back straight away
Each run first deletes the BUD*.xlsx files already in that folder, so you never
mix two runs.
"""
import argparse
import shutil
from pathlib import Path

import duckdb
import pandas as pd
from openpyxl import load_workbook

from helixa_returns.paths import DEFAULT_DB_PATH, PHASE4_DIR, RETURNS_DIR, TEMPLATE_DIR

DEFAULT_OUT_DIR = PHASE4_DIR / "simulated_returns"
DEFAULT_KEY_PATH = PHASE4_DIR / "simulation_answer_key.csv"

# (cost center, scenario, account, parameter). One line = one change in one workbook.
SCENARIOS = [
    ("410100", "new_line_unexplained", "622600", 3000),      # 3,000 / month of fees, no comment
    ("410200", "untouched", None, None),
    ("410300", "honest_new_line", "606300", 12000),          # one quoted purchase in March
    ("410400", "untouched", None, None),
    ("420100", "one_off_repeated", "615200", None),          # 2026 overhaul put back
    ("420200", "late", None, None),                          # never answers
    ("420300", "vague_justification", "625100", 0.35),       # travel +35%, "more customer visits"
    ("430100", "double_count", "606300", None),              # same cost typed again on a new line
    ("490100", "inflation_overstated", "613200", 0.08),      # rent +8% "inflation" (parameter: 2.5%)
    ("490200", "honest_change", "622600", -0.10),            # audit fees renegotiated
    ("490300", "broken_file", "622600", "see e-mail"),       # text in an amount -> rejected
    ("490400", "padding", "626000", 0.15),                   # +15% on every month, no comment
    ("510100", "contingency_line", "615200", 4500),          # "contingency" new line, 4,500 / month
    ("510200", "untouched", None, None),
    ("510300", "untouched", None, None),
    ("520100", "round_up", "615200", 5000),                  # every month rounded UP to 5,000
    ("520200", "honest_new_line", "611000", 18500),          # quoted re-audit in September
    ("530100", "untouched", None, None),
    ("590100", "year_end_spike", "626000", 0.30),            # +30% of the year spent in December
    ("590100", "salami", ["613200", "622600", "625100"], 0.04),  # +4% on several lines, no comment
]

CATEGORY = {"untouched": "untouched", "late": "process", "broken_file": "process",
            "honest_change": "honest", "honest_new_line": "honest"}

HONEST_COMMENTS = {
    "410300": ("Replacement of 2 fume extraction hoods (end of life, HSE audit finding 2026-11), "
               "quote EXT-2027-07 attached", 3),
    "520200": ("NADCAP NDT re-accreditation audit, September 2027, quote Q-27-031 (USD 18,500)", 9),
}

FIRST_MONTH = 4      # fallbacks; the real values come from _meta
COMMENT = 19


class Workbook:
    """A returned template, with small helpers to read and change one row."""

    def __init__(self, path):
        self.path = path
        self.wb = load_workbook(path)
        self.ws = self.wb["Budget"]
        self.meta = {str(k): v for k, v in self.wb["_meta"].iter_rows(min_col=1, max_col=2, values_only=True) if k}
        self.first = int(self.meta.get("first_month_column", FIRST_MONTH))
        self.comment_col = int(self.meta.get("comment_column", COMMENT))
        self._new_used = 0

    def row_of(self, account):
        return int(self.meta[f"editable_row:{account}"])

    def months(self, row):
        return [float(self.ws.cell(row, self.first + m).value or 0.0) for m in range(12)]

    def set_months(self, row, values):
        for m, v in enumerate(values):
            self.ws.cell(row, self.first + m).value = round(v, 2) if isinstance(v, float) else v

    def comment(self, row, text):
        self.ws.cell(row, self.comment_col).value = text

    def new_line(self, account):
        rows = sorted(int(v) for k, v in self.meta.items() if k.startswith("editable_row:new_"))
        row = rows[self._new_used]
        self._new_used += 1
        self.ws.cell(row, 1).value = account
        return row

    def save(self):
        self.wb.save(self.path)


def apply(book, scenario, account, param, one_offs):
    """Apply one scenario. Returns a list of dicts: account, before, after, comment, description."""
    def change(acc, new_months, comment=None, description=""):
        row = book.row_of(acc)
        before = book.months(row)
        book.set_months(row, new_months)
        if comment is not None:
            book.comment(row, comment)
        return dict(account=acc, before=sum(before), after=sum(new_months), comment=comment, description=description)

    def add_line(acc, months, comment=None, description=""):
        row = book.new_line(acc)
        book.set_months(row, months)
        if comment is not None:
            book.comment(row, comment)
        return dict(account=acc, before=0.0, after=sum(months), comment=comment, description=description)

    if scenario in ("untouched", "late"):
        return [dict(account=None, before=0.0, after=0.0, comment=None,
                     description="no change" if scenario == "untouched" else "template never returned")]
    if scenario == "broken_file":
        row = book.new_line(account)
        book.set_months(row, [param] + [None] * 11)
        return [dict(account=account, before=0.0, after=0.0, comment=None,
                     description=f"typed '{param}' in an amount cell: file must be rejected")]
    if scenario == "padding":
        m = book.months(book.row_of(account))
        return [change(account, [v * (1 + param) for v in m], None,
                       f"+{param:.0%} on every month, no explanation")]
    if scenario == "inflation_overstated":
        m = book.months(book.row_of(account))
        return [change(account, [v * (1 + param) for v in m], "inflation",
                       f"+{param:.0%} justified by 'inflation' while the inflation driver is 2.5%")]
    if scenario == "vague_justification":
        m = book.months(book.row_of(account))
        return [change(account, [v * (1 + param) for v in m], "more customer visits",
                       f"+{param:.0%} with a vague comment (no number, no customer, no date)")]
    if scenario == "honest_change":
        m = book.months(book.row_of(account))
        return [change(account, [v * (1 + param) for v in m],
                       "Statutory audit fee renegotiated: new engagement letter signed 2026-11-28, -10% from 2027",
                       f"{param:+.0%}, precise and verifiable explanation")]
    if scenario == "one_off_repeated":
        row = book.row_of(account)
        m = book.months(row)
        spikes = one_offs[(one_offs.cost_center == book.meta["cost_center"]) & (one_offs.account == account)]
        for s in spikes.itertuples():
            m[int(s.period) - 1] = float(s.amount_2026)
        return [change(account, m, "same as 2026",
                       "the 2026 one-off (" + ", ".join(f"month {int(s.period)}: {s.amount_2026:,.0f}"
                                                         for s in spikes.itertuples())
                       + ") that the driver budget removed is put back")]
    if scenario == "round_up":
        m = book.months(book.row_of(account))
        return [change(account, [float(-(-v // param) * param) for v in m], None,
                       f"every month rounded UP to the next {param:,}")]
    if scenario == "year_end_spike":
        m = book.months(book.row_of(account))
        m[11] += sum(m) * param
        return [change(account, m, "IT renewal",
                       f"+{param:.0%} of the yearly amount added in December ('use it or lose it')")]
    if scenario == "salami":
        return [change(acc, [v * (1 + param) for v in book.months(book.row_of(acc))], None,
                       f"+{param:.0%} on several lines at once, each too small to be noticed")
                for acc in account]
    if scenario == "double_count":
        m = book.months(book.row_of(account))
        return [add_line(account, m, "small tools",
                         "the existing small equipment line typed again on a new line (counted twice)")]
    if scenario == "new_line_unexplained":
        return [add_line(account, [float(param)] * 12, None, f"new fees line, {param:,} per month, no comment")]
    if scenario == "contingency_line":
        return [add_line(account, [float(param)] * 12, "contingency",
                         f"a 'contingency' cushion of {param:,} per month on a new line")]
    if scenario == "honest_new_line":
        text, month = HONEST_COMMENTS[book.meta["cost_center"]]
        months = [0.0] * 12
        months[month - 1] = float(param)
        return [add_line(account, months, text, "one quoted purchase, precise comment")]
    raise ValueError(f"unknown scenario {scenario}")


def simulate(template_dir=TEMPLATE_DIR, out_dir=DEFAULT_OUT_DIR, key_path=DEFAULT_KEY_PATH, db_path=DEFAULT_DB_PATH):
    """Write the returned workbooks and the answer key. Returns the key as a DataFrame."""
    template_dir, out_dir = Path(template_dir), Path(out_dir)
    dist = pd.read_csv(template_dir / "_distribution_list.csv", dtype=str, encoding="utf-8-sig")
    files = dict(zip(dist.cost_center, dist.file))
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        one_offs = con.execute("""SELECT cost_center, account, period, amount_2026 FROM budget.n1_adjustments
                                  WHERE reason LIKE 'one-off%'""").df()
    finally:
        con.close()

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("BUD*.xlsx"):          # a fresh set every run (see docstring)
        old.unlink()
    key, books = [], {}
    for n, (cc, scenario, account, param) in enumerate(SCENARIOS, start=1):
        file = files[cc]
        book = None
        if scenario != "late":
            if cc not in books:
                shutil.copy(template_dir / file, out_dir / file)
                books[cc] = Workbook(out_dir / file)
            book = books[cc]
        changes = apply(book, scenario, account, param, one_offs)
        category = CATEGORY.get(scenario, "bias")
        for c in changes:
            key.append(dict(scenario_id=f"S{n:02d}", cost_center=cc, file=file if book else None,
                            account=c["account"], category=category, scenario=scenario,
                            description=c["description"], comment_written=c["comment"],
                            total_drv=round(c["before"], 2), total_returned=round(c["after"], 2),
                            effect=round(c["after"] - c["before"], 2),
                            should_be_challenged="yes" if category == "bias" else "no"))
    for book in books.values():
        book.save()
    key = pd.DataFrame(key)
    key.to_csv(key_path, index=False, encoding="utf-8-sig")
    return key


if __name__ == "__main__":
    # Run: python -m helixa_returns.manager_simulator [--direct]   (after Phase 3 built the templates)
    parser = argparse.ArgumentParser(description="Play the cost center managers: fill the templates with biases.")
    parser.add_argument("--direct", action="store_true",
                        help="write into phase4/returns (skip e-mail) instead of phase4/simulated_returns")
    args = parser.parse_args()
    out = RETURNS_DIR if args.direct else DEFAULT_OUT_DIR
    key = simulate(out_dir=out)
    print(f"{len(list(out.glob('BUD*.xlsx')))} returned workbooks written to {out}")
    print(f"Answer key: {DEFAULT_KEY_PATH}\n")
    print(key.groupby("category")["scenario_id"].nunique().rename("scenarios").to_string())
    print()
    print(key[["scenario_id", "cost_center", "account", "scenario", "effect", "should_be_challenged"]]
          .to_string(index=False))
