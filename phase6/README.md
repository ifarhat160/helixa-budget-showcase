# Phase 6: variance engine and reforecast

Compares 2027 actuals with the final 2027 budget, splits every gap into its causes
(price, quantity, yield, hourly rate, efficiency, spending, FX) and builds a 6+6 reforecast.
Reads and writes the shared database `../phase2/helixa.duckdb`, so Phases 2 to 5 must have run first.

| Step | Content | Status |
|---|---|---|
| 1 | `helixa_variance/budget_final.py`: BUD2027_V2 (V1 + challenge outcome) and BUD2027_FINAL, the cascade DRV -> V1 -> V2 -> FINAL, the standards behind the budget (quantity x unit price) | done |
| 2 | `helixa_variance/simulate_2027.py`: 2027 actuals January to June as SAP files (Phase 1 simulator, 2027 budget values, 9 planted business events + hidden answer key); `helixa_variance/load_2027.py`: loads them through the Phase 2 pipeline | done |
| 3 | `helixa_variance/variance.py`: every gap split into 13 causes (revenue volume / mix / price, cost volume, material yield / usage / price, efficiency, stock timing, headcount, labour rate, spending, FX); pieces add up exactly; machine efficiency per work center | done |
| 4 | `helixa_variance/bridge.py`: budget -> actual bridge (FR01, US01, GROUP) + top 10 causes in plain words; `helixa_variance/evaluate.py`: score vs the answer key (9/9 events found, 0 unexplained material variances) | done |
| 5 | `helixa_variance/reforecast.py`: 6+6 latest estimate, version RF2027_6P6 (actual Jan-Jun + forecast Jul-Dec re-driven by what lasts; one-offs not repeated; H2 at the June closing rate) | done |
| 6 | `helixa_variance/variance_report.py`: html report + Excel pack in `reports/`; `helixa_variance/run_phase6.py`: steps 1 to 6 in one command | done |

## Run (from the phase6 folder)

If `python` is not found on Windows, make an alias and use it instead
(`Set-Alias py314 "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"`, once per PowerShell window).

```
python -m pip install -r requirements.txt
python -m helixa_variance.run_phase6       # everything: steps 1 to 6 (about 10 seconds)
python -m pytest tests                     # 39 tests
```

Or one step at a time:

```
python -m helixa_variance.budget_final     # step 1
python -m helixa_variance.simulate_2027    # step 2a: writes sap_exports_2027/
python -m helixa_variance.load_2027        # step 2b: 2027 actuals into the database
python -m helixa_variance.variance         # step 3: the variance tables
python -m helixa_variance.bridge           # step 4a: bridge + top causes
python -m helixa_variance.evaluate         # step 4b: score vs the answer key (reports/)
python -m helixa_variance.reforecast       # step 5: 6+6 reforecast
python -m helixa_variance.variance_report  # step 6: html + Excel
```

Tests build their own temporary database with the Phase 2 to 5 code (rules-only challenger,
no Ollama needed), so they never touch your real `helixa.duckdb`.

## Outputs

| Where | Content |
|---|---|
| `budget.budget_v2` | BUD2027_V2: V1 with the 12 challenged lines set to the accepted amount (`challenge_line_id` says which) |
| `budget.budget_final` | BUD2027_FINAL: same figures, the approved reference for variances and reforecast |
| `budget.budget_cascade` | revenue, costs, result in k EUR per version DRV -> V1 -> V2 -> FINAL |
| `budget.final_standards` | per month: sales units, kg of material, machine hours per work center, FTE, kWh ... with their unit price |
| `reporting.fact_budget` | + the four 2027 versions, next to BUD2026 (for Power BI in Phase 7) |
| `sap_exports_2027/` | ACDOCA, AFKO_AFRU, MATDOC (January to June 2027) and TCURR_2027 in SE16N format |
| `sap_exports_2027/_manifest/answer_key_2027.csv` | the 9 planted events and their impact. The engine never reads it (a test checks); only `evaluate.py` (step 4) will |
| `reporting.fact_actuals`, `fact_production`, `fact_stock_movement`, `fact_fx_rate` | + the 2027 rows (version ACT). Re-run `load_2027` after re-running the Phase 2 pipeline |

| `variance.variance_detail` | one row per month x company x account x cost center / product / material x cause; `amount_eur` = effect on the result (+ favourable, - unfavourable) |
| `variance.reconciliation` | per company and month: budget result, actual result, sum of the variances, difference (always 0) |
| `variance.bridge` | budget result -> 10 steps -> actual result, per company and GROUP (for the Power BI waterfall) |
| `variance.top_causes` | the 10 biggest causes year to date, with one sentence each (units, prices, FTE) |
| `reports/variance_scorecard.csv` | each planted event: expected vs engine amount, error %, rank, found yes/no |
| `reports/variance_unexplained.csv` | material variances (>= 30,000 EUR) that no event explains (empty = good) |
| `reports/variance_report_2027_06.html` | the controller's page: key figures, waterfall, top causes, monthly budget vs actual + forecast, causes, machine efficiency, reforecast, score |
| `reports/variance_pack_2027_06.xlsx` | the same tables, one sheet each (Detail = every variance line), with filters |
| `budget.reforecast` | version RF2027_6P6: actuals January-June + forecast July-December (column `basis` = the factors used) |
| `variance.reforecast_assumptions` | what H1 taught us: driver, scope, budget value, latest value, factor, why (one-offs listed as NOT repeated) |
| `variance.reforecast_effects` | effect of each assumption on the H2 result vs budget, per company |
| `variance.reforecast_summary` | per company and GROUP: budget, actual H1, forecast H2, full-year landing, gap |
| `variance.machine_efficiency` | per work center and month: actual / standard / flexed hours, efficiency % and value at the 2027 activity rate (operational view, not in the result) |

## How the gap is split (step 3)

All effects other than FX are converted at the budget rate 1.15; FX = the actual result at the monthly rate minus the same result at 1.15.

| Cause | Formula (cost effects are shown with the opposite sign: + = favourable) |
|---|---|
| revenue_volume | (actual total units x budget mix - budget units) x budget price |
| revenue_mix | (actual units - actual total units x budget mix) x budget price |
| sales_price | (actual price - budget price) x actual units |
| cost_volume | variable cost standards x (actual output - budget output) |
| material_yield | kg and machine hours for the parts scrapped above the 3% budget scrap |
| material_usage | kg used vs bill of materials; tools, chemicals, kWh per machine hour vs standard |
| efficiency | (actual hours - standard hours) x budget tools + energy cost per hour |
| material_price | (actual price - budget price) x quantity bought |
| stock_timing | bought but not consumed yet, valued at (budget price - SAP standard) |
| headcount | (actual FTE - budget FTE) x budget cost per FTE |
| labour_rate | the rest of the payroll gap: cost per FTE above / below budget |
| spending | lines without a driver: actual - budget |
| fx | US01: actual result in EUR at the monthly rate - at the budget rate |

## How the engine is graded (step 4)

An event is found when the engine's amount, in the event's months, has the right sign, is within 15% of the
answer key and is the biggest object of that cause in its company. Volume and mix are read together for a
product. 15% and not 10%: the engine measures the whole variance, the key only the event; the simulation's
normal noise (+/- 5% on volumes and machine hours) adds up to about 10% over a few months
(US-5AX efficiency: 10.7% off). Then every variance of 30,000 EUR or more must be explained by an event
or a direct consequence of one (volume effect on costs, FX on costs).

## Reforecast rules (step 5)

Each July-December line of the FINAL budget is multiplied by what H1 showed, only when the change is bigger than noise:
sales volume (Q2 units, > 5%), selling price (Q2, > 1%), scrap rate (H1, > 1 point), machine efficiency (Q2 hours vs standard,
> 3%), material price (Q2, > 1%), headcount (June FTE), labour rate (H1 cost per FTE, > 0.5%), other spending (H1 run rate
without one-off months, > 10%). A month above 2 x its budget is a one-off and is not repeated. US01 is converted at the June
closing rate.

## The 9 business events planted in 2027

| Event | What happens | Variance it should show |
|---|---|---|
| E27-01 | BizJet 7 rate cut goes on: HX-1101 sells 20% below the driver (US) | revenue volume |
| E27-02 | 4% price concession on HX-1002 from March (FR) | sales price |
| E27-03 | aluminium 7050 plate +8% from February (both plants) | material price |
| E27-04 | Inconel scrap 8% instead of 3% on HX-1003 (FR) | material yield |
| E27-05 | US 5-axis cycle time +15%, April to June | efficiency |
| E27-06 | French wage agreement +4% instead of 2.5% | labour rate |
| E27-07 | 2 temporary operators on 410100 from March (FR) | headcount |
| E27-08 | spindle replacement, one-off 60,000 EUR in May (FR, 420100) | spending |
| E27-09 | USD weaker: EUR/USD 1.16 to 1.215 instead of 1.15 | FX |

Assumption: every manager accepts the controller's proposal after the challenge
(a real campaign would have one more round of answers before approval).
