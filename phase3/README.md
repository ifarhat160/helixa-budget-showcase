# Phase 3: driver-based 2027 budget

Builds the 2027 budget from business drivers (sales volumes, bills of materials,
routings, hourly rates, headcount, parameters) and generates one Excel budget
template per cost center (19). Reads and writes the Phase 2 database
`../phase2/helixa.duckdb`, so run the Phase 2 pipeline first.

| Step | Content | Status |
|---|---|---|
| 1 | `helixa_budget/drivers.py`: load the 3 driver files into schema `drivers`, check them against master data | done |
| 2 | `helixa_budget/production_plan.py`: volumes + scrap, BOM explosion (material needs), routing hours per work center, capacity check (schema `budget`) | done |
| 3 | `helixa_budget/driver_budget.py`: budget in money per company, month, cost center and account: driver lines (revenue, material, consumables, energy, subcontracting, payroll, activity) + normalised N-1 lines; version `BUD2027_DRV` | done |
| 4 | `helixa_budget/excel_templates.py`: 19 workbooks in `templates/` (driver lines locked, N-1 proposals and 3 new lines open, Drivers + Actual 2026 sheets, hidden `_meta`) + `_distribution_list.csv` | done |
| 5 | `helixa_budget/budget_summary.py` (html summary in `reports/`, with points to challenge) + `helixa_budget/run_budget.py` (one command for steps 1 to 5) | done |

## Run (from the phase3 folder)

If `python` is not found on Windows, make an alias and use it instead
(`Set-Alias py314 "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"`, once per PowerShell window).

```
python -m pip install -r requirements.txt
python -m helixa_budget.run_budget         # everything: drivers -> plan -> budget -> templates -> summary
python -m pytest tests                     # 38 tests
```

Or one step at a time:

```
python -m helixa_budget.drivers            # step 1
python -m helixa_budget.production_plan    # step 2
python -m helixa_budget.driver_budget      # step 3
python -m helixa_budget.excel_templates    # step 4
python -m helixa_budget.budget_summary     # step 5
```

Tests build their own temporary database with the Phase 2 code, so they never touch your real `helixa.duckdb`.

## Outputs

| Where | Content |
|---|---|
| `../phase2/helixa.duckdb`, schema `drivers` | sales_volume, headcount, parameters |
| `../phase2/helixa.duckdb`, schema `budget` | production_plan, material_requirements, machine_hours, capacity_check, driver_budget (version `BUD2027_DRV`), n1_adjustments |
| `templates/` | 19 budget templates + `_distribution_list.csv` (for the Phase 4 robot) |
| `reports/budget_2027_summary.html` | KPIs, P&L 2027 vs 2026, cost per cost center, capacity, N-1 adjustments, points to challenge |
