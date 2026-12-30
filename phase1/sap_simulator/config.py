"""Simulation assumptions.

Everything here is a modelling choice, not reference data. Lines marked (G) are
guesses that can be tuned without touching the generator code.
"""
from datetime import date

SEED = 20251
START = date(2025, 1, 1)          # first actual period 01.2025
MONTHS = 24                       # last actual period 12.2026
PLAN_YEAR = 2026                  # ACDOCP version BUD2026 (plan N-1)
PLAN_CATEGORY = "BUD2026"

# Base monthly sales volume per finished product (reference-data.md section 3).
BASE_VOLUME = {"HX-1001": 140, "HX-1002": 400, "HX-1003": 60, "HX-1004": 90,
               "HX-1101": 250, "HX-1102": 300}

# Volume level per year vs base (G): ramp-up of the SL200 programme in 2026.
YEAR_LEVEL = {2025: 0.95, 2026: 1.00}

# Seasonality per plant (G), same shape as drv_sales_volume_2027.csv.
SEASONALITY = {
    "FR10": {8: 0.57, 12: 0.80},
    "US10": {7: 0.88, 12: 0.83},
}
VOLUME_NOISE = 0.08               # +/- monthly noise on volumes (G)

SELLING_PRICE_INCREASE_2026 = 0.02  # (G)

# ---- Business events (not errors): stories the variance engine should find ----
# Each one is also written to sap_exports/_manifest/business_events.csv.
EVENTS = [
    dict(event_id="EV01", start="2026-04", end="2026-12", scope="RM-TI64-BAR",
         effect="purchase price +9% (titanium surcharge)", kind="price",
         material="RM-TI64-BAR", factor=1.09),
    dict(event_id="EV02", start="2026-07", end="2026-10", scope="FR-5AX",
         effect="cycle time +12% (spindle wear before overhaul)", kind="efficiency",
         work_center="FR-5AX", factor=1.12),
    dict(event_id="EV03", start="2026-10", end="2026-10", scope="420100",
         effect="5-axis spindle overhaul, one-off 85,000 EUR on 615200", kind="one_off",
         kostl="420100", account="615200", amount=85000.0),
    dict(event_id="EV04", start="2026-01", end="2026-12", scope="HX-1003",
         effect="Inconel scrap rate 7% instead of 3%", kind="scrap",
         material="HX-1003", scrap=0.07),
    dict(event_id="EV05", start="2026-05", end="2026-12", scope="HX-1101",
         effect="BJ7 demand -20% (customer rate cut)", kind="volume",
         material="HX-1101", factor=0.80),
    dict(event_id="EV06", start="2026-03", end="2026-12", scope="US01",
         effect="2 extra FTE hired in 510100 (not in budget)", kind="headcount",
         kostl="510100", fte=2),
]

SCRAP_RATE = 0.03                 # drv_parameters.csv
EFFICIENCY_NOISE = 0.05           # +/- on actual hours vs routing (G)
CONSUMPTION_NOISE = 0.03          # +/- on component issue vs BOM (G)

# Headcount 2025-2026 = 2027 driver minus this many FTE per company (G)
HEADCOUNT_DELTA = {2025: {"FR01": -4, "US01": -3}, 2026: {"FR01": -2, "US01": -2}}
SALARY_INDEX = {2025: 0.95, 2026: 0.98}   # vs 2027 driver salary (G)

# Monthly fixed costs in local currency per (company, cost center, account) (G)
FIXED_COSTS = {
    ("FR01", "490100", "613200"): 30000, ("US01", "590100", "613200"): 20000,
    ("FR01", "420100", "615200"): 21000, ("US01", "520100", "615200"): 14000,
    ("FR01", "490200", "622600"): 6500,  ("US01", "590100", "622600"): 5000,
    ("FR01", "490100", "625100"): 2500,  ("US01", "590100", "625100"): 3000,
    ("FR01", "420300", "625100"): 1200,
    ("FR01", "490400", "626000"): 14000, ("US01", "590100", "626000"): 8000,
    ("FR01", "420300", "606300"): 1800,  ("US01", "520100", "606300"): 1200,
    ("FR01", "430100", "606300"): 900,
}
FIXED_NOISE = 0.12
# Depreciation per production cost center, monthly (G)
DEPRECIATION = {"410100": 38000, "410200": 11000, "410300": 6000, "410400": 2000,
                "420200": 3000, "510100": 25000, "510200": 9000, "510300": 4500,
                "520200": 2500}
SUBCONTRACT_PER_UNIT = {"HX-1001": 28.0, "HX-1003": 45.0}   # heat treatment / NDT, EUR (G)
TOOLS_PER_MACHINE_HOUR = 2.2      # CS-TOOLS units consumed per 100 h -> see generate (G)
CHEM_LITRES_PER_SURF_HOUR = 1.5   # (G)
# Overhead assessment (944000): service cost centers assessed to production by hours (G)
ASSESSMENT_SENDERS = {"FR01": ["420100", "420300"], "US01": ["520100"]}
