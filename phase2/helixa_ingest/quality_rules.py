"""Step 3 (part 2): data quality rules, written with pandera.

What is pandera? A library where you describe what "good data" looks like
(a "schema"): which columns, which values are allowed, which business rules
must hold. pandera then checks a table and lists every row that breaks a rule.

How this file works:
1. RULES lists every rule: its name, how serious it is, and what it means.
2. One pandera schema per SAP table holds the checks for that table.
   Each check returns True (row OK) or False (row has a problem).
3. run_quality_checks() validates every table and returns ONE table of issues:
   rule, severity, table, record_key (which SAP row), field, value, message.

Rule names match the "category" column of phase1/sap_exports/_manifest/anomalies.csv,
so the tests can prove that every planted anomaly is caught.
"""
import pandas as pd
import pandera.pandas as pa

from helixa_ingest.load_raw import DEFAULT_DB_PATH
from helixa_ingest.prepare import typed_tables

# rule name: (severity, field checked, plain-English meaning)
RULES = {
    "valid_company":                ("high",   "RBUKRS", "Company code is not FR01 or US01"),
    "duplicate_row":                ("medium", "*",      "Same row exported twice (same primary key)"),
    "duplicate_invoice":            ("high",   "BELNR",  "Same supplier invoice (supplier + reference + amount) posted on two documents"),
    "unknown_cost_center":          ("high",   "RCNTR",  "Cost center does not exist in CSKS_CSKT"),
    "cost_center_company_mismatch": ("high",   "RCNTR",  "Cost center belongs to another company code"),
    "wrong_period":                 ("high",   "POPER",  "Posting period is not the month of the posting date"),
    "special_period":               ("info",   "POPER",  "Special period 13-16 (year-end adjustment): report it in period 12"),
    "unknown_account":              ("high",   "RACCT",  "G/L account does not exist in SKA1_SKAT"),
    "sign_error":                   ("high",   "HSL",    "Revenue line with a positive amount (revenue must be negative in SAP)"),
    "decimal_shift":                ("high",   "HSL",    "Amount more than 30x the usual amount for this company + account + cost center"),
    "missing_cost_center":          ("medium", "RCNTR",  "Cost line (6xxxxx, except 601/603) without a cost center"),
    "fx_not_converted":             ("high",   "KSL",    "Group amount (EUR) does not match local amount / average EUR-USD rate"),
    "component_not_in_bom":         ("medium", "MATNR",  "Material issued to a production order is not in that product's bill of materials"),
    "hours_outlier":                ("high",   "ISM01",  "Machine hours per unit more than 3x the routing standard"),
    "unknown_work_center":          ("medium", "ARBPL",  "Work center does not exist in CRHD"),
    "missing_fx_rate":              ("medium", "*",      "No average (M) or closing (C) rate for a month"),
}

# Columns that identify one SAP row (used to build record_key)
KEYS = {
    "acdoca": ["RBUKRS", "GJAHR", "BELNR", "DOCLN"],
    "matdoc": ["MBLNR", "MJAHR", "ZEILE"],
    "afko_afru": ["RUECK", "RMZHL"],
}

DECIMAL_SHIFT_FACTOR = 30   # "x times the median" that counts as an outlier
FX_TOLERANCE = 0.005        # 0.5 %
HOURS_FACTOR = 3


def check(rule, fn):
    """A dataframe-wide pandera check: fn(df) returns True/False per row."""
    return pa.Check(fn, name=rule)


# ---------------------------------------------------------------- ACDOCA (actuals)
def acdoca_schema(t):
    """Rules for the actuals journal. t = all typed tables (for lookups)."""
    cost_centers = t["csks_cskt"].set_index("KOSTL")["BUKRS"]   # KOSTL -> company
    accounts = set(t["ska1_skat"]["SAKNR"])
    m_rates = t["tcurr"].query("KURST == 'M'")
    m_rates = m_rates.set_index(m_rates["VALID_FROM"].dt.to_period("M"))["UKURS"]

    def not_duplicate_row(df):
        return ~df.duplicated(KEYS["acdoca"], keep="first")

    def not_duplicate_invoice(df):
        # Same company + supplier + invoice reference + amount on a LATER document number
        has_ref = df["XBLNR"].str.strip().ne("") & df["LIFNR"].notna()
        first_doc = df.groupby(["RBUKRS", "LIFNR", "XBLNR", "HSL"])["BELNR"].transform("min")
        return ~(has_ref & (df["BELNR"] != first_doc))

    def known_cost_center(df):
        return df["RCNTR"].isna() | df["RCNTR"].isin(cost_centers.index)

    def cost_center_same_company(df):
        owner = df["RCNTR"].map(cost_centers)
        return owner.isna() | (owner == df["RBUKRS"])

    def right_period(df):
        return (df["POPER"] > 12) | (df["POPER"] == df["BUDAT"].dt.month)

    def normal_period(df):
        return df["POPER"] <= 12

    def known_account(df):
        return df["RACCT"].isin(accounts)

    def revenue_is_negative(df):
        return ~(df["RACCT"].str.startswith("70") & (df["HSL"] > 0))

    def no_decimal_shift(df):
        primary = ~df["RACCT"].str.startswith("9")          # 9xxxxx = internal allocations
        size = df["HSL"].abs()
        group = [df["RBUKRS"], df["RACCT"], df["RCNTR"].fillna("-")]
        median = size.where(size > 0).groupby(group).transform("median")
        return ~(primary & (size > DECIMAL_SHIFT_FACTOR * median))

    def has_cost_center(df):
        cost = df["RACCT"].str.startswith("6") & ~df["RACCT"].str[:3].isin(["601", "603"])
        return ~(cost & df["RCNTR"].isna())

    def fx_converted(df):
        us = df["RBUKRS"] == "US01"
        rate = df["BUDAT"].dt.to_period("M").map(m_rates)
        expected = df["HSL"] / rate
        wrong = (df["KSL"] - expected).abs() > FX_TOLERANCE * expected.abs() + 0.01
        return ~(us & wrong)

    return pa.DataFrameSchema(
        columns={
            "RBUKRS": pa.Column(str, check("valid_company", lambda s: s.isin(["FR01", "US01"]))),
            "BUDAT": pa.Column(nullable=False),       # every line needs a posting date
            "HSL": pa.Column(float, nullable=False),
        },
        checks=[
            check("duplicate_row", not_duplicate_row),
            check("duplicate_invoice", not_duplicate_invoice),
            check("unknown_cost_center", known_cost_center),
            check("cost_center_company_mismatch", cost_center_same_company),
            check("wrong_period", right_period),
            check("special_period", normal_period),
            check("unknown_account", known_account),
            check("sign_error", revenue_is_negative),
            check("decimal_shift", no_decimal_shift),
            check("missing_cost_center", has_cost_center),
            check("fx_not_converted", fx_converted),
        ],
    )


# ---------------------------------------------------------------- MATDOC (stock movements)
def matdoc_schema(t):
    order_material = t["afko_afru"].drop_duplicates("AUFNR").set_index("AUFNR")["MATNR"]
    bom = set(zip(t["stko_stpo"]["MATNR"], t["stko_stpo"]["IDNRK"]))   # (product, component)

    def not_duplicate_row(df):
        return ~df.duplicated(KEYS["matdoc"], keep="first")

    def component_in_bom(df):
        issue = df["BWART"] == "261"                      # 261 = goods issue to an order
        product = df["AUFNR"].map(order_material)
        in_bom = [(p, m) in bom for p, m in zip(product, df["MATNR"])]
        return ~issue | pd.Series(in_bom, index=df.index)

    return pa.DataFrameSchema(checks=[
        check("duplicate_row", not_duplicate_row),
        check("component_not_in_bom", component_in_bom),
    ])


# ---------------------------------------------------------------- AFKO_AFRU (production)
def afko_afru_schema(t):
    work_centers = set(zip(t["crhd"]["WERKS"], t["crhd"]["ARBPL"]))
    routing = t["plko_plpo"].assign(STD=lambda r: r["VGW01"] / r["BMSCH"])
    std_hours = routing.set_index(["MATNR", "WERKS", "VORNR"])["STD"]

    def known_work_center(df):
        return pd.Series([(w, a) in work_centers for w, a in zip(df["WERKS"], df["ARBPL"])],
                         index=df.index)

    def hours_plausible(df):
        qty = df["LMNGA"] + df["XMNGA"]                   # good + scrap quantity
        std = pd.Series(list(zip(df["MATNR"], df["WERKS"], df["VORNR"])),
                        index=df.index).map(std_hours)
        return ~((qty > 0) & (df["ISM01"] / qty > HOURS_FACTOR * std))

    return pa.DataFrameSchema(checks=[
        check("unknown_work_center", known_work_center),
        check("hours_outlier", hours_plausible),
    ])


# ---------------------------------------------------------------- TCURR (FX rates)
def missing_fx_rates(tcurr, first="2025-01", last="2026-12"):
    """A missing row cannot be pointed at by pandera (it isn't there!), so this
    rule is plain pandas: list every month without an M or a C rate."""
    issues = []
    have = set(zip(tcurr["KURST"], tcurr["VALID_FROM"].dt.to_period("M")))
    for month in pd.period_range(first, last, freq="M"):
        for kind in ("M", "C"):
            if (kind, month) not in have:
                month_end = month.to_timestamp(how="end")
                gdatu = 99999999 - int(month_end.strftime("%Y%m%d"))
                issues.append(issue_row(
                    "missing_fx_rate", "TCURR",
                    f"KURST={kind}|FCURR=EUR|TCURR=USD|GDATU={gdatu}", "",
                    extra=f" ({kind} rate for {month.strftime('%m.%Y')})"))
    return issues


# ---------------------------------------------------------------- running the checks
def issue_row(rule, table, record_key, value, extra=""):
    severity, field, message = RULES[rule]
    return {"rule": rule, "severity": severity, "table": table, "record_key": record_key,
            "field": field, "value": value, "message": message + extra}


def record_key(table, row):
    return "|".join(f"{k}={row[k]}" for k in KEYS[table])


def validate(table, schema, df):
    """Run one pandera schema; turn its failures into issue rows."""
    try:
        schema.validate(df, lazy=True)        # lazy = collect ALL failures, don't stop at the first
        return []
    except pa.errors.SchemaErrors as err:
        failures = err.failure_cases
    failures = failures[failures["check"].isin(RULES)].drop_duplicates(["check", "index"])
    rows = []
    for f in failures.itertuples():
        row = df.loc[f.index]
        field = RULES[f.check][1]
        value = "" if field == "*" else row[field]
        rows.append(issue_row(f.check, table.upper(), record_key(table, row),
                              "" if pd.isna(value) else str(value)))
    return rows


def run_quality_checks(tables) -> pd.DataFrame:
    """tables = typed tables (from prepare.typed_tables). Returns one row per issue."""
    rows = []
    rows += validate("acdoca", acdoca_schema(tables), tables["acdoca"])
    rows += validate("matdoc", matdoc_schema(tables), tables["matdoc"])
    rows += validate("afko_afru", afko_afru_schema(tables), tables["afko_afru"])
    rows += missing_fx_rates(tables["tcurr"])
    issues = pd.DataFrame(rows, columns=["rule", "severity", "table", "record_key",
                                         "field", "value", "message"])
    return issues.sort_values(["table", "rule", "record_key"], ignore_index=True)


if __name__ == "__main__":
    # Run: python -m helixa_ingest.quality_rules  (after python -m helixa_ingest.load_raw)
    issues = run_quality_checks(typed_tables(DEFAULT_DB_PATH))
    print(f"{len(issues)} issues found\n")
    summary = issues.groupby(["severity", "rule"]).size().rename("rows").reset_index()
    print(summary.to_string(index=False))
    print("\nFirst 5 issues:")
    print(issues[["rule", "table", "record_key", "value"]].head().to_string(index=False))
