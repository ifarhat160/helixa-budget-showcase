"""Step 2 tests: production plan, material needs, machine hours, capacity."""
import duckdb
import pandas as pd
import pytest

from helixa_budget.drivers import load_drivers
from helixa_budget.production_plan import build_production_plan, explode


@pytest.fixture(scope="module")
def con(phase2_db):
    load_drivers(db_path=phase2_db)
    counts = build_production_plan(db_path=phase2_db)
    assert all(n > 0 for n in counts.values())
    con = duckdb.connect(str(phase2_db), read_only=True)
    yield con
    con.close()


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def test_explode_opens_a_two_level_bom():
    """Toy example: 10 assemblies A, each holds 2 arms B (made in house) and 1 kit K (bought)."""
    sales = pd.DataFrame({"period_key": [202701], "plant": ["P1"], "material": ["A"], "quantity": [10.0]})
    bom = pd.DataFrame({"parent_material": ["A", "A", "B"], "plant": ["P1"] * 3,
                        "component": ["B", "K", "RAW"], "quantity_per_unit": [2.0, 1.0, 4.5]})
    out = explode(sales, bom, made_in_house={"A", "B"})
    assert dict(zip(out["material"], out["quantity"])) == {"A": 10.0, "B": 20.0}
    assert dict(zip(out["material"], out["level"])) == {"A": 0, "B": 1}


def test_production_is_sales_plus_scrap(con):
    sold = one(con, "SELECT SUM(quantity) FROM drivers.sales_volume WHERE material = 'HX-1001'")
    made = one(con, "SELECT SUM(production_qty) FROM budget.production_plan WHERE material = 'HX-1001'")
    assert made == pytest.approx(sold * 1.03)


def test_hinge_arms_are_two_per_hinge_assembly(con):
    arms = one(con, "SELECT SUM(demand_qty) FROM budget.production_plan WHERE material = 'HX-2001'")
    hinges = one(con, "SELECT SUM(demand_qty) FROM budget.production_plan WHERE material = 'HX-1004'")
    assert arms == 2 * hinges


def test_titanium_need(con):
    """FR10 titanium = HX-1001 parts to make x 9 kg."""
    kg = one(con, """SELECT SUM(quantity) FROM budget.material_requirements
                     WHERE plant = 'FR10' AND material = 'RM-TI64-BAR'""")
    made = one(con, "SELECT SUM(production_qty) FROM budget.production_plan WHERE material = 'HX-1001'")
    assert kg == pytest.approx(made * 9.0)


def test_only_bought_material_in_requirements(con):
    """Semi-finished HX-2001 is made, not bought: it must not appear as a purchase need."""
    assert one(con, "SELECT COUNT(*) FROM budget.material_requirements WHERE material LIKE 'HX-%'") == 0


def test_hours_match_routing(con):
    """HX-1001 needs 3.5 + 0.3 + 0.4 + 0.5 = 4.7 hours per part started."""
    hours = one(con, "SELECT SUM(hours) FROM budget.machine_hours WHERE material = 'HX-1001'")
    made = one(con, "SELECT SUM(production_qty) FROM budget.production_plan WHERE material = 'HX-1001'")
    assert hours == pytest.approx(made * 4.7)


def test_every_hour_lands_on_a_cost_center(con):
    assert one(con, "SELECT COUNT(*) FROM budget.machine_hours WHERE cost_center IS NULL") == 0


def test_capacity_check_has_12_months_per_work_center_and_no_overload(con):
    assert one(con, "SELECT COUNT(*) FROM budget.capacity_check") == 10 * 12
    assert one(con, "SELECT COUNT(*) FROM budget.capacity_check WHERE status = 'over capacity'") == 0
