# Phase 2: ingesting the SAP exports into DuckDB

Reads the files in `../phase1/sap_exports`, cleans them, detects the 27 planted anomalies
and loads them into DuckDB (raw -> cleaned -> reporting). Built step by step.

| Step | Content | Status |
|---|---|---|
| 1 | `helixa_ingest/sap_reader.py`: read an SAP export, convert dates / amounts / leading zeros | done |
| 2 | `helixa_ingest/load_raw.py`: raw (bronze) layer in DuckDB, `helixa.duckdb` | done |
| 3 | `helixa_ingest/prepare.py` (typed tables) + `helixa_ingest/quality_rules.py` (pandera rules): finds the 27 anomalies, no false alarms | done |
| 4 | `helixa_ingest/build_cleaned.py`: cleaned (silver) layer + `cleaned.dq_issues` (duplicates removed, other issues flagged in `dq_rules`) | done |
| 5 | `helixa_ingest/build_reporting.py`: reporting (gold) star schema in SQL: 10 dim_, 2 bridge_, 5 fact_ tables; flagged rows kept with `dq_status` | done |
| 6 | `helixa_ingest/dq_report.py`: html data quality report in `reports/dq_report.html`; `helixa_ingest/run_pipeline.py` runs steps 2 to 6 in one command | done |

## Run (from the phase2 folder)

If `python` is not found on Windows, make an alias and use it instead
(`Set-Alias py314 "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"`, once per PowerShell window).

```
python -m pip install -r requirements.txt
python -m helixa_ingest.run_pipeline      # everything: raw -> cleaned -> reporting -> report
python -m pytest tests                    # 58 tests
```

Or one step at a time:

```
python -m helixa_ingest.sap_reader        # step 1 demo
python -m helixa_ingest.load_raw          # step 2
python -m helixa_ingest.quality_rules     # step 3 (prints the issues)
python -m helixa_ingest.build_cleaned     # step 4
python -m helixa_ingest.build_reporting   # step 5
python -m helixa_ingest.dq_report         # step 6
```

## Database layers (`helixa.duckdb`)

| Schema | Content |
|---|---|
| `raw` | exact copy of the 14 SAP files, all text, + `_source_file`, `_row_number`, `_loaded_at` |
| `cleaned` | typed, leading zeros removed, exact duplicates removed, other issues flagged in `dq_rules`; `dq_issues` lists all 27 issues |
| `reporting` | star schema for Power BI: `dim_*`, `bridge_bom`, `bridge_routing`, `fact_actuals`, `fact_budget`, `fact_production`, `fact_stock_movement`, `fact_fx_rate` |

Flagged rows stay in `fact_actuals` with `dq_status = 'flagged'`: totals match SAP, and the report filters can exclude them.
