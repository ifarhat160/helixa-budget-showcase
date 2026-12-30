"""Step 1: load the 2027 budget drivers into DuckDB (schema "drivers") and check them.

What is a driver? A business number that "drives" costs:
- sales volume per product and month  -> how many parts we make
- headcount (FTE) per cost center     -> salaries
- parameters (price increases, salary, energy price, FX rate...)

SAP does not hold these numbers: controllers get them from sales, HR and purchasing.
In this project they sit in phase0/reference-data as drv_*.csv files.

This step:
1. reads the 3 driver files,
2. renames the SAP columns to readable English (like the Phase 2 reporting layer),
3. writes them to drivers.sales_volume, drivers.headcount, drivers.parameters,
4. checks them against the master data already in the database
   (every product known? every cost center has a headcount? 12 months?).
   A budget built on a broken driver is wrong everywhere, so we check first.
"""
import duckdb
import pandas as pd

from helixa_budget.paths import DEFAULT_DB_PATH, DEFAULT_DRIVER_DIR

BUDGET_YEAR = 2027


def read_drivers(driver_dir=DEFAULT_DRIVER_DIR):
    """Read the 3 driver files. Returns {table name: DataFrame} with English column names."""
    # dtype=str for codes: keeps "001" and "410100" as text, exactly like SAP
    sales = pd.read_csv(driver_dir / "drv_sales_volume_2027.csv",
                        dtype={"POPER": str, "WERKS": str, "MATNR": str})
    sales = pd.DataFrame({
        "fiscal_year": sales["GJAHR"].astype(int),
        "period": sales["POPER"].astype(int),             # "001" -> 1
        "plant": sales["WERKS"],
        "material": sales["MATNR"],
        "quantity": sales["QTY"].astype(float),
        "unit": sales["MEINS"],
    })
    sales["period_key"] = sales["fiscal_year"] * 100 + sales["period"]   # 202701, like Phase 2

    hc = pd.read_csv(driver_dir / "drv_headcount_2027.csv", dtype={"KOSTL": str, "BUKRS": str})
    headcount = pd.DataFrame({
        "fiscal_year": hc["GJAHR"].astype(int),
        "cost_center": hc["KOSTL"],
        "company_code": hc["BUKRS"],
        "fte": hc["FTE"].astype(float),
    })

    par = pd.read_csv(driver_dir / "drv_parameters.csv")
    parameters = pd.DataFrame({
        "scope": par["SCOPE"],              # FR01, US01 or ALL
        "driver": par["DRIVER"],
        "value": par["VALUE"].astype(float),
        "unit": par["UNIT"],
        "feeds": par["FEEDS"],              # which account / variance it feeds
    })
    return {"sales_volume": sales, "headcount": headcount, "parameters": parameters}


def check_drivers(con):
    """Compare the drivers with the master data. Returns a list of problems (empty = all good)."""
    problems = []

    def rows(sql):
        return con.execute(sql).fetchall()

    # 1. every product in the sales plan exists in the material master, for that plant
    for mat, plant in rows("""
            SELECT DISTINCT s.material, s.plant FROM drivers.sales_volume s
            ANTI JOIN reporting.dim_material m USING (material, plant)"""):
        problems.append(f"sales_volume: product {mat} unknown in plant {plant}")

    # 2. every product has exactly 12 months, no negative volume
    for mat, n in rows("""SELECT material, COUNT(DISTINCT period) FROM drivers.sales_volume
                          GROUP BY material HAVING COUNT(DISTINCT period) <> 12"""):
        problems.append(f"sales_volume: {mat} has {n} months instead of 12")
    for (mat,) in rows("SELECT DISTINCT material FROM drivers.sales_volume WHERE quantity < 0"):
        problems.append(f"sales_volume: negative volume for {mat}")

    # 3. every product sold has a bill of materials and a routing (else no cost!)
    for (mat,) in rows("""SELECT DISTINCT material FROM drivers.sales_volume
                          WHERE material NOT IN (SELECT parent_material FROM reporting.bridge_bom)"""):
        problems.append(f"sales_volume: {mat} has no bill of materials")
    for (mat,) in rows("""SELECT DISTINCT material FROM drivers.sales_volume
                          WHERE material NOT IN (SELECT material FROM reporting.bridge_routing)"""):
        problems.append(f"sales_volume: {mat} has no routing")

    # 4. headcount: one line per cost center, cost center known and in the right company
    for cc, comp in rows("""SELECT h.cost_center, h.company_code FROM drivers.headcount h
                            LEFT JOIN reporting.dim_cost_center c USING (cost_center)
                            WHERE c.cost_center IS NULL OR c.company_code <> h.company_code"""):
        problems.append(f"headcount: cost center {cc} unknown or not in company {comp}")
    for (cc,) in rows("""SELECT cost_center FROM reporting.dim_cost_center
                         WHERE cost_center NOT IN (SELECT cost_center FROM drivers.headcount)"""):
        problems.append(f"headcount: cost center {cc} has no headcount line")
    for (cc,) in rows("""SELECT cost_center FROM drivers.headcount
                         GROUP BY cost_center HAVING COUNT(*) > 1"""):
        problems.append(f"headcount: cost center {cc} appears twice")

    # 5. parameters the budget needs, for each company (or ALL)
    needed = ["material_price_increase_2027", "hourly_rate_increase_2027", "scrap_rate",
              "average_gross_salary", "social_charge_rate", "energy_kwh_per_machine_hour",
              "energy_price", "fixed_cost_inflation_2027", "budget_rate_EURUSD_2027"]
    for comp in ("FR01", "US01"):
        for drv in needed:
            found = rows(f"""SELECT COUNT(*) FROM drivers.parameters
                             WHERE driver = '{drv}' AND scope IN ('{comp}', 'ALL')""")[0][0]
            if found == 0:
                problems.append(f"parameters: {drv} missing for {comp}")
    return problems


def load_drivers(db_path=DEFAULT_DB_PATH, driver_dir=DEFAULT_DRIVER_DIR):
    """Write the drivers to schema 'drivers' and check them.

    Returns (row counts, problems). Needs the Phase 2 reporting layer in the database.
    """
    tables = read_drivers(driver_dir)
    con = duckdb.connect(str(db_path))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS drivers")
        counts = {}
        for name, df in tables.items():
            con.execute(f"CREATE OR REPLACE TABLE drivers.{name} AS SELECT * FROM df")
            counts[name] = len(df)
        problems = check_drivers(con)
    finally:
        con.close()
    return counts, problems


def get_parameter(con, driver, company_code):
    """One parameter value: the company's own value wins over the 'ALL' value."""
    row = con.execute("""
        SELECT value FROM drivers.parameters
        WHERE driver = ? AND scope IN (?, 'ALL')
        ORDER BY scope = 'ALL'          -- FALSE (company line) sorts before TRUE (ALL)
        LIMIT 1""", [driver, company_code]).fetchone()
    if row is None:
        raise KeyError(f"parameter {driver} missing for {company_code}")
    return row[0]


if __name__ == "__main__":
    # Run: python -m helixa_budget.drivers   (after the Phase 2 pipeline)
    counts, problems = load_drivers()
    for name, n in counts.items():
        print(f"drivers.{name:<13} {n:>4} rows")
    print("\nDriver check:", "OK, no problem found" if not problems else f"{len(problems)} problem(s)")
    for p in problems:
        print("  -", p)

    con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
    print("\n2027 sales plan vs 2026 actual volumes (units)")
    print(con.sql("""
        WITH plan AS (SELECT material, SUM(quantity) AS plan_2027
                      FROM drivers.sales_volume GROUP BY material),
             act AS (SELECT material, -SUM(quantity) AS actual_2026
                     FROM reporting.fact_actuals
                     WHERE account = '701000' AND fiscal_year = 2026 AND dq_status = 'ok'
                     GROUP BY material)
        SELECT material, plan_2027, actual_2026,
               ROUND(100 * (plan_2027 / actual_2026 - 1), 1) AS change_pct
        FROM plan LEFT JOIN act USING (material) ORDER BY material"""))
    print("Headcount 2027 (FTE) by company")
    print(con.sql("SELECT company_code, SUM(fte) AS fte FROM drivers.headcount GROUP BY 1 ORDER BY 1"))
    con.close()
