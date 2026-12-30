# Phase 7: Power BI cockpit, Excel budget book, AI commentary

Shows everything the project produced to the people who use it: a Power BI cockpit
(budget / actual / variances / reforecast) for management, an Excel budget book as the
controller's working document, and a monthly management comment written by the local AI.
Reads the shared database `../phase2/helixa.duckdb` in read-only mode, so Phases 2 to 6 must have run first.

| Step | Content | Status |
|---|---|---|
| 1 | `helixa_cockpit/export_parquet.py`: the tables Power BI needs, as Parquet files in `powerbi_data/` (star schema + column dictionary) | done |
| 2 | `helixa_cockpit/powerbi_model.py`: the Power BI model as one TMDL script (`powerbi/helixa_model.tmdl`: 22 tables, 28 relationships, 44 measures) + `powerbi/helixa_theme.json`; click-by-click in `powerbi/POWERBI_GUIDE.md` | done |
| 3 | Pages 1-2: Overview + Variance bridge, designed in Power BI Desktop (`powerbi/helixa_cockpit.pbix`); screenshots in `screenshots/` | done |
| 4 | Pages 3-4: Cost centers (actual vs budget per cost center, budget cascade DRV -> FINAL, AI challenger verdicts) + Operations (machine efficiency, scrap, production) | done |
| 5 | `helixa_cockpit/budget_book.py`: Excel budget book 2027 (`reports/budget_book_2027.xlsx`: cover with links, summary + cascade, P&L per company by month, drivers, one sheet per cost center with how each line was built and what the AI challenger said, challenge, reforecast; totals are Excel formulas) | done |
| 6 | `helixa_cockpit/commentary.py`: the monthly management comment written by the local AI (Ollama), every figure checked against the data, rules template as fallback (`reports/commentary_2027_06.md`, `powerbi_data/fact_commentary.parquet`, "Commentary" sheet of the budget book); `helixa_cockpit/run_phase7.py` runs everything | done |

## Run (from the phase7 folder)

If `python` is not found on Windows, make an alias and use it instead
(`Set-Alias py314 "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"`, once per PowerShell window).

```
python -m pip install -r requirements.txt
python -m helixa_cockpit.export_parquet    # step 1: writes powerbi_data/*.parquet
python -m helixa_cockpit.powerbi_model     # step 2: writes powerbi/helixa_model.tmdl + helixa_theme.json
python -m helixa_cockpit.commentary        # step 6: the AI comment of the month (Ollama must be running)
python -m helixa_cockpit.budget_book       # step 5: writes reports/budget_book_2027.xlsx (+ the comment sheet)
python -m pytest tests                     # 56 tests
```

Or all of it in one go (export, model script, comment, budget book):

```
python -m helixa_cockpit.run_phase7                # --rules-only without AI, --refresh to ask the model again
```

Tests build their own temporary database with the Phase 2 to 6 code (rules-only challenger,
no Ollama needed, a fake Ollama for the comment), so they never touch your real `helixa.duckdb`.

## Why Parquet

Power BI Desktop has no DuckDB connector. Parquet keeps the column types (dates, numbers, text),
is small (about 400 KB for everything here) and Power BI reads it natively (Get data > Parquet).
DuckDB writes it in one SQL line: `COPY (SELECT ...) TO 'file.parquet' (FORMAT parquet)`.
The files are committed, so the `.pbix` works for anyone who clones the repo.

## What is in `powerbi_data/`

Star schema: the facts are linked to the dimensions on one key column each.

| Table | Content | Linked on |
|---|---|---|
| `dim_date` | one row per month 2025-2027, `month_status` = history / actual / forecast | `period_key` |
| `dim_company` | FR01 (EUR), US01 (USD) | `company_code` |
| `dim_cost_center` | 19 cost centers, category in words | `cost_center` |
| `dim_account` | accounts, P&L line, `line_order` for sorting, `in_result` | `account` |
| `dim_material` | products and raw materials per plant | `material_key` = material\|plant |
| `dim_work_center` | machine groups, hourly rate, capacity | `work_center` |
| `dim_version` | ACT, BUD2026, BUD2027_DRV/V1/V2/FINAL, RF2027_6P6 in logical order | `version` |
| `dim_variance_type` | the 13 causes, label, bridge step | `variance_type` |
| `fact_pnl` | every P&L line per month and version (actuals with data quality ok only) | all of the above |
| `fact_variance` | actual - budget split into 13 causes per month | date, account, cost center, cause |
| `fact_production` | good parts, scrap, hours (actuals) | date, work center, material |
| `fact_production_plan` | budget 2027 demand, scrap rate, quantity to make | date, material |
| `fact_machine_efficiency` | machine hours actual vs standard (2027) | date, work center |
| `fact_bridge`, `fact_top_causes` | the waterfall and the 10 biggest causes, per company (group = both added up) | `company_code` |
| `fact_reforecast_summary`, `_effects`, `_assumptions` | 6+6 landing and why, per company | `company_code` |
| `fact_budget_cascade`, `fact_challenge` | DRV -> V1 -> V2 -> FINAL, and the AI challenger's verdicts | none |
| `fact_fx_rate` | EUR/USD budget and monthly rates | none |
| `meta` | as-of month (06.2027), versions compared, export time | none |
| `_dictionary.csv` | every table and column explained in plain words | |

**Signs.** SAP stores revenue as negative and costs as positive (`amount_eur`).
`fact_pnl.result_eur` = `-amount_eur`: revenue +, costs -, so a plain SUM is the result.
In the variance tables `amount_eur` is + favourable / - unfavourable.

## The model as code (step 2)

Power BI Desktop's **TMDL view** accepts a text script that creates tables, columns, relationships
and measures in one go. `powerbi_model.py` writes that script from the Parquet files themselves,
so the model always matches the export: no 22 "Get data" dialogs, no relationships drawn by hand,
no measures typed one by one, and the model can be read and diffed in Git. The script was checked with
Microsoft's own TMDL parser (Analysis Services TOM library: 22 tables, 172 columns, 44 measures,
28 relationships, 0 validation errors). See `powerbi/POWERBI_GUIDE.md` for the clicks.


## The AI monthly comment (step 6)

A controller writes a short comment every month: the result vs budget, what drove it, the outlook, what to do.
`commentary.py` lets the local AI write it, without letting it invent anything:

1. **Facts.** Python reads the Phase 6 tables (month and year-to-date result vs budget per company,
   the bridge by driver, the 5 biggest causes with their explanation, the 6+6 landing and the H2 effects)
   and writes them as about 30 short sentences in k EUR. Python does all the arithmetic.
   See them with `python -m helixa_cockpit.commentary --show-facts`.
2. **AI.** Ollama (`qwen3:4b`, the Phase 5 client and settings, temperature 0, local: nothing leaves the PC)
   gets the facts and must answer in a fixed JSON shape: headline, result, drivers, outlook, actions.
3. **Figure check.** Every number in the AI text must be one of the numbers in the facts, rounding allowed
   (`483k` for `483.3k` passes, `500k` does not; product codes, months and years are allowed).
   A wrong figure -> one retry that names it -> if still wrong, the rules template writes the comment
   and the `.md` file says why the AI text was refused. A comment with an invented figure is never published.
4. **Outputs.** `reports/commentary_2027_06.md` (+ `.json` with the facts and the check),
   `powerbi_data/fact_commentary.parquet` (one row per sentence, for a text page in Power BI) and a
   "Commentary" sheet in the budget book. Accepted answers are cached in `llm_cache/` (not committed):
   the same facts give the same comment without asking the model again.

The check is about **numbers only**: the AI could still write a wrong word (for example call a cost
increase "favourable"). That is why the prompt explains the signs, and the comment always says who wrote it.
