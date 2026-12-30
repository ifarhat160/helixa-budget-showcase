"""Step 3: the 2027 budget in money, per company, month, cost center and account.

Two kinds of budget lines:

1. CALCULATED from drivers (line_type 'driver'). The cost follows the activity:
       701000 revenue          = sales volume x 2026 average selling price x (1 + price increase)
       601000 raw material     = kg needed (step 2) x standard price x (1 + material increase)
       602100 consumables      = machine hours x tools / chemicals per hour x price
       606100 energy           = machine hours x kWh per hour x energy price
       611000 subcontracting   = parts sold x subcontracting cost per part (FR only)
       641000 salaries         = FTE x average salary (France: 13th month paid in December)
       645000 social charges   = salaries x social charge rate
       943000 activity         = machine hours x hourly rate: a CREDIT on the machine
                                 cost center, a DEBIT on the product (internal, nets to 0)
   Managers do not type these: they change if the DRIVER changes (volume, FTE...).

2. PROPOSED from last year (line_type 'n1'): rent, maintenance, IT, travel, fees,
   depreciation, services sold... There is no driver, so we start from the 2026
   actual ("N-1"), NORMALISED, plus inflation. The manager can change them in the
   Excel template (step 4).

   Normalising N-1 = removing what should not be copied into 2027:
     - a month missing because its SAP rows were flagged in Phase 2 -> use the median month
     - a one-off spike (> 2 x the median month) that did NOT happen in the same month
       of 2025 -> use the median month. A spike that happens every year in the same
       month (audit fees in March) is seasonal and is kept.
   Every change is written to budget.n1_adjustments so it can be explained.

US01 amounts are in USD; amount_eur uses the 2027 budget rate (1.15 USD per EUR).
Result: budget.driver_budget, version BUD2027_DRV ("driver-based proposal"), the
starting point of the Excel templates. The managers' returns will become BUD2027_V1.
"""
import duckdb
import pandas as pd

from helixa_budget.drivers import BUDGET_YEAR, get_parameter
from helixa_budget.paths import DEFAULT_DB_PATH

VERSION = "BUD2027_DRV"
COMPANIES = {"FR01": ("FR10", "EUR"), "US01": ("US10", "USD")}

# ---- Assumptions (G = guess, same values as the Phase 1 simulator) ----------
SELLING_PRICE_INCREASE_2027 = 0.02        # (G) price increase negotiated with customers
LOGISTICS_CC = {"FR01": "430100", "US01": "530100"}   # raw material purchases are booked here
SURFACE_CC = {"410300", "510300"}         # surface treatment uses chemicals, not tools
TOOLS_PER_HOUR = 1 / 40                   # (G) 1 carbide tool every 40 machine hours
CHEM_LITRES_PER_HOUR = 1.5                # (G) litres of chemicals per surface hour
SUBCONTRACT_PER_UNIT = {"HX-1001": 28.0, "HX-1003": 45.0}   # (G) heat treatment / NDT, EUR
SUBCONTRACT_CC = "420200"
N1_ACCOUNTS = ["606300", "613200", "615200", "622600", "625100", "626000", "681100", "706000"]
NO_INFLATION = {"681100"}                 # depreciation follows the assets, not prices
SPIKE_FACTOR = 2.0
REGULAR_MONTHS = 6                        # a line seen >= 6 months in 2026 is a monthly cost


def normalise_n1(actuals):
    """Normalise last year's actuals. Returns (12-month lines, list of adjustments).

    actuals: DataFrame company_code, cost_center, account, fiscal_year, period, amount
    """
    lines, adjustments = [], []
    n1 = actuals[actuals.fiscal_year == BUDGET_YEAR - 1]
    n2 = actuals[actuals.fiscal_year == BUDGET_YEAR - 2]
    for key, grp in n1.groupby(["company_code", "cost_center", "account"], dropna=False):
        months = grp.groupby("period")["amount"].sum()            # period -> amount
        median = months.median()
        before = n2
        for col, val in zip(["company_code", "cost_center", "account"], key):
            before = before[before[col].isna()] if pd.isna(val) else before[before[col] == val]
        months_n2 = before.groupby("period")["amount"].sum()
        median_n2 = months_n2.median() if len(months_n2) else 0.0
        regular = len(months) >= REGULAR_MONTHS
        for m in range(1, 13):
            value, reason = months.get(m), None
            if value is None:
                if not regular:
                    continue                                       # e.g. services sold twice a year
                value, reason = median, "month missing in 2026 (flagged rows) -> median month"
            elif abs(value) > SPIKE_FACTOR * abs(median):
                same_month_n2 = months_n2.get(m, 0.0)
                if abs(same_month_n2) > SPIKE_FACTOR * abs(median_n2):
                    pass                                           # spike every year: seasonal, keep
                else:
                    reason = f"one-off in 2026 ({value:,.0f}) -> median month"
                    value = median
            lines.append((*key, m, value))
            if reason:
                adjustments.append((*key, m, months.get(m), value, reason))
    cols = ["company_code", "cost_center", "account", "period"]
    return (pd.DataFrame(lines, columns=cols + ["amount"]),
            pd.DataFrame(adjustments, columns=cols + ["amount_2026", "amount_used", "reason"]))


def build_driver_budget(db_path=DEFAULT_DB_PATH):
    """Create budget.driver_budget and budget.n1_adjustments. Needs steps 1 and 2."""
    con = duckdb.connect(str(db_path))
    rows = []

    def add(company, period, account, amount, cost_center=None, material=None,
            quantity=None, unit=None, line_type="driver", driver=""):
        rows.append(dict(company_code=company, period=period, account=account,
                         cost_center=cost_center, material=material, amount_local=amount,
                         quantity=quantity, unit=unit, line_type=line_type, driver=driver))

    try:
        for company, (plant, currency) in COMPANIES.items():
            p = lambda name: get_parameter(con, name, company)      # noqa: E731 (short helper)
            mat_up, rate_up = p("material_price_increase_2027"), p("hourly_rate_increase_2027")
            inflation = p("fixed_cost_inflation_2027")

            # --- 701000 revenue: N-1 average price per product x (1 + increase)
            prices = dict(con.execute("""
                SELECT material, SUM(amount_local) / SUM(quantity) FROM reporting.fact_actuals
                WHERE account = '701000' AND fiscal_year = ? AND dq_status = 'ok' AND company_code = ?
                GROUP BY material""", [BUDGET_YEAR - 1, company]).fetchall())   # both negative -> price > 0
            for mat, per, qty in con.execute("""SELECT material, period, quantity FROM drivers.sales_volume
                                                WHERE plant = ?""", [plant]).fetchall():
                price = round(prices[mat] * (1 + SELLING_PRICE_INCREASE_2027), 2)
                add(company, per, "701000", -qty * price, material=mat, quantity=-qty, unit="EA",
                    driver=f"{qty:g} parts x {price:,.2f}")          # revenue is negative (credit), like SAP

            # --- 601000 raw material, on the logistics cost center
            for per, mat, qty, unit, std in con.execute("""
                    SELECT r.period_key % 100, r.material, SUM(r.quantity), r.unit, m.standard_price
                    FROM budget.material_requirements r JOIN reporting.dim_material m USING (material, plant)
                    WHERE r.plant = ? GROUP BY ALL""", [plant]).fetchall():
                price = std * (1 + mat_up)
                add(company, per, "601000", qty * price, LOGISTICS_CC[company], mat, qty, unit,
                    driver=f"{qty:,.1f} {unit} x {price:,.2f}")

            # --- hours per cost center: consumables, energy, activity credit
            hours = con.execute("""SELECT period_key % 100, cost_center, SUM(hours) FROM budget.machine_hours
                                   WHERE plant = ? GROUP BY ALL""", [plant]).fetchall()
            std = dict(con.execute("SELECT material, standard_price FROM reporting.dim_material WHERE plant = ?",
                                   [plant]).fetchall())
            kwh_h, kwh_price = p("energy_kwh_per_machine_hour"), p("energy_price")
            for per, cc, h in hours:
                if cc in SURFACE_CC:
                    mat, qty, unit = "CS-CHEM", h * CHEM_LITRES_PER_HOUR, "L"
                else:
                    mat, qty, unit = "CS-TOOLS", h * TOOLS_PER_HOUR, "EA"
                price = std[mat] * (1 + mat_up)
                add(company, per, "602100", qty * price, cc, mat, qty, unit,
                    driver=f"{h:,.0f} h -> {qty:,.1f} {unit} x {price:,.2f}")
                add(company, per, "606100", h * kwh_h * kwh_price, cc, None, h * kwh_h, "KWH",
                    driver=f"{h:,.0f} h x {kwh_h:g} kWh x {kwh_price:g}")

            for per, cc, wc, mat, h, rate in con.execute("""
                    SELECT h.period_key % 100, h.cost_center, h.work_center, h.material, SUM(h.hours), w.hourly_rate
                    FROM budget.machine_hours h JOIN reporting.dim_work_center w USING (work_center, plant)
                    WHERE h.plant = ? GROUP BY ALL""", [plant]).fetchall():
                rate27 = round(rate * (1 + rate_up), 2)
                add(company, per, "943000", -h * rate27, cc, None, -h, "H", "allocation",
                    f"{h:,.1f} h {wc} x {rate27:,.2f} (credit)")
                add(company, per, "943000", h * rate27, None, mat, h, "H", "allocation",
                    f"{h:,.1f} h {wc} x {rate27:,.2f} (to product)")

            # --- 611000 subcontracting (France only): per part sold
            if company == "FR01":
                for mat, per, qty in con.execute("""SELECT material, period, quantity FROM drivers.sales_volume
                                                    WHERE plant = ?""", [plant]).fetchall():
                    if mat in SUBCONTRACT_PER_UNIT:
                        price = SUBCONTRACT_PER_UNIT[mat] * (1 + inflation)
                        add(company, per, "611000", qty * price, SUBCONTRACT_CC, mat, qty, "EA",
                            driver=f"{qty:g} parts x {price:,.2f}")

            # --- 641000 / 645000 payroll: FTE x salary
            salary, social = p("average_gross_salary"), p("social_charge_rate")
            months_paid = 13 if company == "FR01" else 12
            for cc, fte in con.execute("SELECT cost_center, fte FROM drivers.headcount WHERE company_code = ?",
                                       [company]).fetchall():
                for per in range(1, 13):
                    share = (2 if months_paid == 13 and per == 12 else 1) / months_paid
                    pay = fte * salary * share
                    add(company, per, "641000", pay, cc, None, fte, "FTE",
                        driver=f"{fte:g} FTE x {salary:,.0f} x {share:.4f}")
                    add(company, per, "645000", pay * social, cc,
                        driver=f"salaries x {social:.0%}")

        # --- N-1 lines (no driver): normalised 2026 actual + inflation
        actuals = con.execute(f"""
            SELECT company_code, cost_center, account, fiscal_year, period, amount_local AS amount
            FROM reporting.fact_actuals
            WHERE dq_status = 'ok' AND fiscal_year IN ({BUDGET_YEAR - 2}, {BUDGET_YEAR - 1})
              AND account IN ({", ".join(f"'{a}'" for a in N1_ACCOUNTS)})""").df()
        n1, adjustments = normalise_n1(actuals)
        for r in n1.itertuples():
            up = 0.0 if r.account in NO_INFLATION else get_parameter(con, "fixed_cost_inflation_2027", r.company_code)
            add(r.company_code, r.period, r.account, r.amount * (1 + up),
                None if pd.isna(r.cost_center) else r.cost_center, line_type="n1",
                driver=f"2026 normalised {r.amount:,.0f} x {1 + up:g}")

        # --- write the table, with currencies and EUR amounts
        df = pd.DataFrame(rows)
        fx = get_parameter(con, "budget_rate_EURUSD_2027", "ALL")
        df["local_currency"] = df["company_code"].map({c: cur for c, (_, cur) in COMPANIES.items()})
        df["plant"] = df["company_code"].map({c: pl for c, (pl, _) in COMPANIES.items()})
        df["amount_local"] = df["amount_local"].round(2)
        df["amount_eur"] = (df["amount_local"] / df["local_currency"].map({"EUR": 1.0, "USD": fx})).round(2)
        con.execute("CREATE SCHEMA IF NOT EXISTS budget")
        con.execute(f"""
            CREATE OR REPLACE TABLE budget.driver_budget AS
            SELECT '{VERSION}' AS version, company_code, {BUDGET_YEAR} * 100 + period AS period_key,
                   {BUDGET_YEAR} AS fiscal_year, period, account, cost_center, material, plant,
                   amount_local, local_currency, amount_eur, quantity, unit, line_type, driver
            FROM df ORDER BY company_code, cost_center, account, period""")
        con.execute("CREATE OR REPLACE TABLE budget.n1_adjustments AS SELECT * FROM adjustments")
        # make the new version known to Power BI (dim_version comes from Phase 2)
        con.execute(f"""INSERT INTO reporting.dim_version
                        SELECT '{VERSION}', 'Budget 2027, driver-based proposal', 'budget'
                        WHERE '{VERSION}' NOT IN (SELECT version FROM reporting.dim_version)""")
        counts = {"driver_budget": len(df), "n1_adjustments": len(adjustments)}
    finally:
        con.close()
    return counts


if __name__ == "__main__":
    # Run: python -m helixa_budget.driver_budget   (after drivers and production_plan)
    for name, n in build_driver_budget().items():
        print(f"budget.{name:<15} {n:>5} rows")

    con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
    print("\nLast year's actuals that were NOT copied as they are")
    print(con.sql("""SELECT company_code, cost_center, account, period,
                            ROUND(amount_2026) AS amount_2026, ROUND(amount_used) AS amount_used, reason
                     FROM budget.n1_adjustments ORDER BY ALL"""))
    print("P&L 2027 (driver proposal) vs 2026 actual vs 2026 budget, k EUR, revenue shown positive")
    print(con.sql("""
        WITH b27 AS (SELECT a.reporting_line, SUM(amount_eur) AS v FROM budget.driver_budget
                     JOIN reporting.dim_account a USING (account) GROUP BY 1),
             a26 AS (SELECT a.reporting_line, SUM(amount_eur) AS v FROM reporting.fact_actuals
                     JOIN reporting.dim_account a USING (account)
                     WHERE fiscal_year = 2026 AND dq_status = 'ok' GROUP BY 1),
             b26 AS (SELECT a.reporting_line, SUM(amount_eur) AS v FROM reporting.fact_budget
                     JOIN reporting.dim_account a USING (account) WHERE version = 'BUD2026' GROUP BY 1),
             pl AS (SELECT reporting_line, b27.v AS b27, a26.v AS a26, b26.v AS b26
                    FROM b27 FULL JOIN a26 USING (reporting_line) FULL JOIN b26 USING (reporting_line))
        SELECT reporting_line, ROUND(-b27 / 1000) AS budget_2027, ROUND(-a26 / 1000) AS actual_2026,
               ROUND(-b26 / 1000) AS budget_2026
        FROM pl
        UNION ALL
        SELECT 'RESULT', ROUND(-SUM(b27) / 1000), ROUND(-SUM(a26) / 1000), ROUND(-SUM(b26) / 1000) FROM pl
        ORDER BY reporting_line = 'RESULT', reporting_line"""))
    print("Operating margin by company (result / revenue)")
    print(con.sql("""SELECT company_code, ROUND(-SUM(amount_eur) / 1000) AS profit_k_eur,
                            ROUND(100 * SUM(amount_eur) / SUM(amount_eur) FILTER (WHERE account LIKE '70%'), 1)
                              AS margin_pct
                     FROM budget.driver_budget GROUP BY 1 ORDER BY 1"""))
    con.close()
