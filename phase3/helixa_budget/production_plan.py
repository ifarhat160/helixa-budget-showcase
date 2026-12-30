"""Step 2: turn the 2027 sales plan into a production plan.

From "how many parts do we SELL" to "what do we NEED to make them":

    sales volume (driver)
      -> + scrap: we must start more parts than we sell (3% are scrapped)
      -> bill of materials (BOM): kg of titanium, aluminium... per part
      -> routing: machine hours per part and per work center
      -> capacity check: do the machines have enough hours?

Multi-level BOM: HX-1004 (hinge assembly) contains 2 x HX-2001 (hinge arm), a
semi-finished part that we also MAKE ourselves. So HX-2001 gets its own
production line, its own material (aluminium 2024) and its own machine hours.
This is called a "BOM explosion": we open each part until only bought
materials are left.

Results, in schema "budget" of helixa.duckdb:
    budget.production_plan        parts to make per plant, material and month
    budget.material_requirements  kg / units of bought material per month
    budget.machine_hours          hours per work center (and its cost center) per month
    budget.capacity_check         hours needed vs machine capacity, with a status
"""
import duckdb
import pandas as pd

from helixa_budget.drivers import get_parameter
from helixa_budget.paths import DEFAULT_DB_PATH

# Machines are never 100% available (set-up, breakdowns, maintenance).
# Phase 0 work center data uses a target efficiency of 80% (CRHD_work_centers.csv).
TARGET_LOAD = 0.80

PLANT_COMPANY = {"FR10": "FR01", "US10": "US01"}


def explode(sales, bom, made_in_house):
    """BOM explosion: returns one row per (period, plant, material) with its demand.

    sales          DataFrame period_key, plant, material, quantity (the sales plan)
    bom            DataFrame parent_material, plant, component, quantity_per_unit
    made_in_house  set of materials that have a routing (we make them)

    Level 0 = sold products. Level 1 = parts made in house that go into level 0, etc.
    """
    level = sales[["period_key", "plant", "material", "quantity"]].copy()
    level["level"] = 0
    all_levels = [level]
    while True:
        # join each part with its components ("open the box")
        nxt = level.merge(bom, left_on=["plant", "material"],
                          right_on=["plant", "parent_material"])
        nxt = nxt[nxt["component"].isin(made_in_house)]      # keep only parts we make
        if nxt.empty:
            break                                            # only bought material left
        level = pd.DataFrame({
            "period_key": nxt["period_key"],
            "plant": nxt["plant"],
            "material": nxt["component"],
            "quantity": nxt["quantity"] * nxt["quantity_per_unit"],
            "level": nxt["level"] + 1,
        })
        all_levels.append(level)
    out = pd.concat(all_levels, ignore_index=True)
    # the same part could come from 2 parents: add them up
    return out.groupby(["period_key", "plant", "material", "level"], as_index=False)["quantity"].sum()


def build_production_plan(db_path=DEFAULT_DB_PATH):
    """Create the 4 budget tables. Returns {table: row count}. Needs step 1 (drivers)."""
    con = duckdb.connect(str(db_path))
    try:
        sales = con.sql("SELECT period_key, plant, material, quantity FROM drivers.sales_volume").df()
        bom = con.sql("SELECT parent_material, plant, component, quantity_per_unit FROM reporting.bridge_bom").df()
        made = set(con.sql("SELECT DISTINCT material FROM reporting.bridge_routing").df()["material"])

        plan = explode(sales, bom, made)
        plan = plan.rename(columns={"quantity": "demand_qty"})
        plan["scrap_rate"] = [get_parameter(con, "scrap_rate", PLANT_COMPANY[p]) for p in plan["plant"]]
        plan["production_qty"] = plan["demand_qty"] * (1 + plan["scrap_rate"])   # parts to START

        con.execute("CREATE SCHEMA IF NOT EXISTS budget")
        con.execute("""
            CREATE OR REPLACE TABLE budget.production_plan AS
            SELECT p.period_key, p.period_key // 100 AS fiscal_year, p.period_key % 100 AS period,
                   p.plant, p.material, m.material_type, p.level,
                   p.demand_qty, p.scrap_rate, p.production_qty
            FROM plan p
            JOIN reporting.dim_material m USING (material, plant)
            ORDER BY p.plant, p.material, p.period_key""")

        # Bought material = BOM components that we do NOT make (raw material, kits)
        con.execute("""
            CREATE OR REPLACE TABLE budget.material_requirements AS
            SELECT p.period_key, p.plant, b.component AS material, p.material AS for_material,
                   p.production_qty * b.quantity_per_unit AS quantity, b.unit
            FROM budget.production_plan p
            JOIN reporting.bridge_bom b ON b.parent_material = p.material AND b.plant = p.plant
            WHERE b.component NOT IN (SELECT material FROM reporting.bridge_routing)
            ORDER BY p.plant, material, p.period_key""")

        # Machine hours = parts to start x standard hours of each operation
        con.execute("""
            CREATE OR REPLACE TABLE budget.machine_hours AS
            SELECT p.period_key, p.plant, p.material, r.operation, r.work_center, w.cost_center,
                   p.production_qty * r.standard_hours_per_unit AS hours
            FROM budget.production_plan p
            JOIN reporting.bridge_routing r USING (material, plant)
            JOIN reporting.dim_work_center w USING (work_center, plant)
            ORDER BY p.plant, r.work_center, p.period_key""")

        con.execute(f"""
            CREATE OR REPLACE TABLE budget.capacity_check AS
            SELECT h.period_key, h.plant, h.work_center, w.cost_center,
                   SUM(h.hours) AS hours_needed,
                   w.monthly_capacity_hours AS capacity_hours,
                   SUM(h.hours) / w.monthly_capacity_hours AS load,
                   CASE WHEN SUM(h.hours) > w.monthly_capacity_hours THEN 'over capacity'
                        WHEN SUM(h.hours) > {TARGET_LOAD} * w.monthly_capacity_hours THEN 'tight'
                        ELSE 'ok' END AS status
            FROM budget.machine_hours h
            JOIN reporting.dim_work_center w USING (work_center, plant)
            GROUP BY h.period_key, h.plant, h.work_center, w.cost_center, w.monthly_capacity_hours
            ORDER BY h.plant, h.work_center, h.period_key""")

        counts = {t: con.execute(f"SELECT COUNT(*) FROM budget.{t}").fetchone()[0]
                  for t in ("production_plan", "material_requirements", "machine_hours", "capacity_check")}
    finally:
        con.close()
    return counts


if __name__ == "__main__":
    # Run: python -m helixa_budget.production_plan   (after python -m helixa_budget.drivers)
    for name, n in build_production_plan().items():
        print(f"budget.{name:<22} {n:>4} rows")

    con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
    print("\nParts to make in 2027 (sales + scrap; HX-2001 comes from the HX-1004 BOM)")
    print(con.sql("""SELECT plant, material, level, ROUND(SUM(demand_qty)) AS demand,
                            ROUND(SUM(production_qty)) AS to_produce
                     FROM budget.production_plan GROUP BY ALL ORDER BY plant, material"""))
    print("Bought material needed in 2027")
    print(con.sql("""SELECT plant, material, unit, ROUND(SUM(quantity)) AS quantity
                     FROM budget.material_requirements GROUP BY ALL ORDER BY plant, material"""))
    print(f"Capacity check: average and peak load per work center (target max {TARGET_LOAD:.0%})")
    print(con.sql("""SELECT work_center, cost_center, ROUND(SUM(hours_needed)) AS hours_2027,
                            ROUND(100 * AVG(load)) AS avg_load_pct, ROUND(100 * MAX(load)) AS peak_load_pct,
                            COUNT(*) FILTER (WHERE status <> 'ok') AS months_tight_or_over
                     FROM budget.capacity_check GROUP BY ALL ORDER BY work_center"""))
    con.close()
