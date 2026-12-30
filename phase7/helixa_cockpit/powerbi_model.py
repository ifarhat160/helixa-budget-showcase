"""Step 2: the Power BI semantic model as code (one TMDL script) + the colour theme.

    python -m helixa_cockpit.powerbi_model

Instead of 22 "Get data" dialogs, 30 relationships drawn by hand and 30 measures typed
one by one, this script writes ONE text file that Power BI Desktop applies in one go
(TMDL view > paste > Apply):

    powerbi/helixa_model.tmdl    - parameter DataFolder (where the Parquet files are)
                                 - 22 tables: their columns, types, formats, descriptions,
                                   sort orders, and the Power Query step that reads the Parquet file
                                 - the relationships (facts -> dimensions, many-to-one, single direction)
                                 - the DAX measures, in display folders
    powerbi/helixa_theme.json    - colours: blue favourable / red unfavourable / gray totals,
                                   the same as the Phase 6 html report

The columns are read from the Parquet files of step 1, so run export_parquet first.
TMDL (Tabular Model Definition Language) is the text format Power BI itself uses to
save a model in a .pbip project: it can be read, diffed and versioned in Git.
"""
import json
import sys
from pathlib import Path

import duckdb

from helixa_cockpit.export_parquet import BUDGET_VERSION, FISCAL_YEAR, FORECAST_VERSION, TABLE_DESCRIPTIONS
from helixa_cockpit.paths import POWERBI_DATA_DIR, POWERBI_DIR

TAB = "\t"

# DuckDB type in the Parquet file -> Power BI data type
DATA_TYPES = {"VARCHAR": "string", "BIGINT": "int64", "INTEGER": "int64", "DOUBLE": "double",
              "DATE": "dateTime", "TIMESTAMP": "dateTime", "BOOLEAN": "boolean"}

# facts -> dimensions (many-to-one). Every fact column listed here is hidden: use the dimension instead.
RELATIONSHIPS = [
    ("fact_pnl", "period_key", "dim_date", "period_key"),
    ("fact_pnl", "company_code", "dim_company", "company_code"),
    ("fact_pnl", "cost_center", "dim_cost_center", "cost_center"),
    ("fact_pnl", "account", "dim_account", "account"),
    ("fact_pnl", "material_key", "dim_material", "material_key"),
    ("fact_pnl", "version", "dim_version", "version"),
    ("fact_variance", "period_key", "dim_date", "period_key"),
    ("fact_variance", "company_code", "dim_company", "company_code"),
    ("fact_variance", "cost_center", "dim_cost_center", "cost_center"),
    ("fact_variance", "account", "dim_account", "account"),
    ("fact_variance", "variance_type", "dim_variance_type", "variance_type"),
    ("fact_production", "period_key", "dim_date", "period_key"),
    ("fact_production", "work_center", "dim_work_center", "work_center"),
    ("fact_production", "material_key", "dim_material", "material_key"),
    ("fact_production_plan", "period_key", "dim_date", "period_key"),
    ("fact_production_plan", "material_key", "dim_material", "material_key"),
    ("fact_machine_efficiency", "period_key", "dim_date", "period_key"),
    ("fact_machine_efficiency", "company_code", "dim_company", "company_code"),
    ("fact_machine_efficiency", "work_center", "dim_work_center", "work_center"),
    ("fact_challenge", "company_code", "dim_company", "company_code"),
    ("fact_challenge", "cost_center", "dim_cost_center", "cost_center"),
    ("fact_challenge", "account", "dim_account", "account"),
    ("fact_fx_rate", "period_key", "dim_date", "period_key"),
    ("fact_bridge", "company_code", "dim_company", "company_code"),
    ("fact_top_causes", "company_code", "dim_company", "company_code"),
    ("fact_reforecast_summary", "company_code", "dim_company", "company_code"),
    ("fact_reforecast_effects", "company_code", "dim_company", "company_code"),
    ("fact_reforecast_assumptions", "company_code", "dim_company", "company_code"),
]

# column -> sort by column (so months, P&L lines and versions are not sorted alphabetically)
SORT_BY = {
    ("dim_date", "month_name"): "period_key",
    ("dim_date", "month_short"): "period",
    ("dim_date", "period_label"): "period_key",
    ("dim_account", "reporting_line"): "line_order",
    ("dim_version", "version"): "sort_order",
    ("dim_version", "version_name"): "sort_order",
    ("dim_variance_type", "bridge_step"): "step_order",
    ("fact_bridge", "step"): "step_order",
}

# numbers that must never be added up (rates, factors, prices, keys)
NO_SUM = {"period_key", "fiscal_year", "period", "line_order", "sort_order", "step_order", "rank",
          "standard_price", "hourly_rate", "machines", "monthly_capacity_hours", "rate_2027", "efficiency_pct",
          "scrap_rate", "factor", "budget_value", "latest_value", "rate", "as_of_period"}
FORMATS = {"efficiency_pct": "0.0", "scrap_rate": "0.0%", "factor": "0.000", "rate": "0.0000",
           "budget_value": "#,##0.00", "latest_value": "#,##0.00", "standard_price": "#,##0.00",
           "hourly_rate": "#,##0.00", "rate_2027": "#,##0.00", "quantity": "#,##0.0"}

EUR, PCT = "#,##0", "0.0%"
YTD = "KEEPFILTERS ( dim_date[is_ytd] = TRUE () )"

# (display folder, name, DAX, format, description). Hosted in fact_pnl. Results: + income, - cost.
MEASURES = [
    ("1 P&L", "Actual", "CALCULATE ( SUM ( fact_pnl[result_eur] ), dim_version[version] = \"ACT\" )", EUR,
     "Actual result in EUR (revenue +, costs -). Put a P&L line or an account on rows to see that line."),
    ("1 P&L", "Budget", f"CALCULATE ( SUM ( fact_pnl[result_eur] ), dim_version[version] = \"{BUDGET_VERSION}\" )",
     EUR, f"Approved budget {BUDGET_VERSION}, EUR."),
    ("1 P&L", "Reforecast", f"CALCULATE ( SUM ( fact_pnl[result_eur] ), dim_version[version] = \"{FORECAST_VERSION}\" )",
     EUR, f"6+6 reforecast {FORECAST_VERSION}: actual January-June + forecast July-December, EUR."),
    ("1 P&L", "Budget 2026", "CALCULATE ( SUM ( fact_pnl[result_eur] ), dim_version[version] = \"BUD2026\" )", EUR,
     "Budget 2026, EUR."),
    ("1 P&L", "Version amount", "SUM ( fact_pnl[result_eur] )", EUR,
     "Any version: use with dim_version on columns or in a slicer."),
    ("1 P&L", "Forecast", f"CALCULATE ( [Reforecast], KEEPFILTERS ( dim_date[month_status] = \"forecast\" ) )", EUR,
     "Reforecast of the months still to come only (for a dashed line next to the actuals)."),
    ("2 Year to date", "Actual YTD", f"CALCULATE ( [Actual], {YTD} )", EUR, "Actual of the closed 2027 months."),
    ("2 Year to date", "Budget YTD", f"CALCULATE ( [Budget], {YTD} )", EUR, "Budget of the same months."),
    ("2 Year to date", "Var YTD", "[Actual YTD] - [Budget YTD]", EUR,
     "Actual - budget year to date: + favourable, - unfavourable (works for revenue and costs)."),
    ("2 Year to date", "Var YTD %", "DIVIDE ( [Var YTD], ABS ( [Budget YTD] ) )", PCT, "Var YTD / budget YTD."),
    ("2 Year to date", "Actual 2026 same months",
     f"VAR last_month = MAX ( meta[as_of_period] ) - {FISCAL_YEAR * 100} RETURN "
     f"CALCULATE ( [Actual], dim_date[fiscal_year] = {FISCAL_YEAR - 1}, dim_date[period] <= last_month )", EUR,
     "Actual of the same months one year earlier."),
    ("3 Full year", "Budget FY", f"CALCULATE ( [Budget], dim_date[fiscal_year] = {FISCAL_YEAR} )", EUR,
     "Budget of the whole year."),
    ("3 Full year", "Landing FY", f"CALCULATE ( [Reforecast], dim_date[fiscal_year] = {FISCAL_YEAR} )", EUR,
     "Full-year landing: actual H1 + forecast H2."),
    ("3 Full year", "Landing vs Budget", "[Landing FY] - [Budget FY]", EUR, "Landing - budget, full year."),
    ("3 Full year", "Landing vs Budget %", "DIVIDE ( [Landing vs Budget], ABS ( [Budget FY] ) )", PCT,
     "Landing vs budget in % of the budget."),
    ("4 Revenue", "Revenue Actual YTD",
     "CALCULATE ( [Actual YTD], dim_account[reporting_line] = \"Revenue\" )", EUR, "Revenue, actual year to date."),
    ("4 Revenue", "Revenue Budget YTD",
     "CALCULATE ( [Budget YTD], dim_account[reporting_line] = \"Revenue\" )", EUR, "Revenue, budget year to date."),
    ("4 Revenue", "Revenue Landing FY",
     "CALCULATE ( [Landing FY], dim_account[reporting_line] = \"Revenue\" )", EUR, "Revenue, full-year landing."),
    ("4 Revenue", "Return on sales YTD", "DIVIDE ( [Actual YTD], [Revenue Actual YTD] )", PCT,
     "Result / revenue, actual year to date."),
    ("5 Variances", "Variance", "SUM ( fact_variance[amount_eur] )", EUR,
     "Variance causes (Phase 6): + favourable, - unfavourable. Add up to Var YTD."),
    ("5 Variances", "Favourable", "CALCULATE ( [Variance], KEEPFILTERS ( fact_variance[amount_eur] > 0 ) )", EUR,
     "Favourable variance lines only."),
    ("5 Variances", "Unfavourable", "CALCULATE ( [Variance], KEEPFILTERS ( fact_variance[amount_eur] < 0 ) )", EUR,
     "Unfavourable variance lines only."),
    ("5 Variances", "Bridge amount", "SUM ( fact_bridge[amount_eur] )", EUR,
     "Bridge step amount, year to date (both companies added up unless a company is selected)."),
    ("5 Variances", "Variance share", "DIVIDE ( [Variance], CALCULATE ( [Variance], ALL ( dim_variance_type ) ) )", PCT,
     "Share of a cause in the total variance."),
    ("6 Budget cycle", "Budget DRV", "CALCULATE ( SUM ( fact_pnl[result_eur] ), dim_version[version] = \"BUD2027_DRV\" )",
     EUR, "Driver-based proposal (Phase 3)."),
    ("6 Budget cycle", "Budget V1", "CALCULATE ( SUM ( fact_pnl[result_eur] ), dim_version[version] = \"BUD2027_V1\" )",
     EUR, "Managers' first draft (Phase 4)."),
    ("6 Budget cycle", "Budget V2", "CALCULATE ( SUM ( fact_pnl[result_eur] ), dim_version[version] = \"BUD2027_V2\" )",
     EUR, "After the AI challenge (Phases 5-6)."),
    ("6 Budget cycle", "Challenged lines",
     "CALCULATE ( COUNTROWS ( fact_challenge ), fact_challenge[verdict] = \"challenge\" )", "0",
     "Budget lines the AI challenger questioned."),
    ("6 Budget cycle", "Lines reviewed", "COUNTROWS ( fact_challenge )", "0", "Changed budget lines reviewed."),
    ("7 Operations", "Good parts", "SUM ( fact_production[good_quantity] )", "#,##0", "Good parts confirmed."),
    ("7 Operations", "Scrap parts", "SUM ( fact_production[scrap_quantity] )", "#,##0", "Scrapped parts."),
    ("7 Operations", "Scrap rate", "DIVIDE ( [Scrap parts], [Good parts] + [Scrap parts] )", PCT,
     "Scrap / (good + scrap)."),
    ("7 Operations", "Budget scrap rate",
     "DIVIDE ( SUM ( fact_production_plan[production_qty] ) - SUM ( fact_production_plan[demand_qty] ), "
     "SUM ( fact_production_plan[production_qty] ) )", PCT, "Scrap rate in the 2027 production plan."),
    ("7 Operations", "Machine hours", "SUM ( fact_machine_efficiency[actual_hours] )", "#,##0", "Machine hours booked."),
    ("7 Operations", "Standard hours", "SUM ( fact_machine_efficiency[std_hours] )", "#,##0",
     "Standard hours for the parts made."),
    ("7 Operations", "Efficiency %",
     "DIVIDE ( SUM ( fact_machine_efficiency[std_hours] ), SUM ( fact_machine_efficiency[actual_hours] ) )", PCT,
     "Standard / actual hours: 100% = on standard, below = slower."),
    ("7 Operations", "Efficiency value", "SUM ( fact_machine_efficiency[efficiency_value_eur] )", EUR,
     "Hours lost or saved x activity rate, EUR (operational view, not in the result)."),
    ("8 Labels", "As of", "\"Actuals to \" & SELECTEDVALUE ( meta[as_of_label] )", None,
     "Title text: the last closed month."),
]

THEME = {
    "name": "Helixa cockpit",
    "dataColors": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
    "good": "#257de0", "bad": "#ec4647", "neutral": "#8a8a8a",
    "maximum": "#257de0", "center": "#efefef", "minimum": "#ec4647",
    "background": "#ffffff", "foreground": "#191919", "tableAccent": "#257de0",
    "textClasses": {
        "title": {"fontFace": "Segoe UI Semibold", "fontSize": 12, "color": "#191919"},
        "label": {"fontFace": "Segoe UI", "fontSize": 10, "color": "#666666"},
        "callout": {"fontFace": "Segoe UI Semibold", "fontSize": 24, "color": "#191919"},
    },
    "visualStyles": {
        "waterfallChart": {"*": {"sentimentColors": [{
            "increaseFill": {"solid": {"color": "#257de0"}},
            "decreaseFill": {"solid": {"color": "#ec4647"}},
            "totalFill": {"solid": {"color": "#8a8a8a"}},
        }]}},
        "page": {"*": {"background": [{"color": {"solid": {"color": "#f7f7f7"}}, "transparency": 0}]}},
    },
}


def _name(text):
    """TMDL object name: quoted when it has spaces or symbols."""
    return text if text.replace("_", "").isalnum() else "'" + text.replace("'", "''") + "'"


def read_schema(data_dir):
    """table -> [(column, duckdb type)] read from the Parquet files, in TABLE_DESCRIPTIONS order."""
    schema = {}
    with duckdb.connect() as con:
        for table in TABLE_DESCRIPTIONS:
            path = Path(data_dir) / f"{table}.parquet"
            if not path.exists():
                raise FileNotFoundError(f"{path} not found. Run step 1 first: python -m helixa_cockpit.export_parquet")
            rows = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')").fetchall()
            schema[table] = [(r[0], r[1]) for r in rows]
    return schema


def _column_descriptions(data_dir):
    dictionary = Path(data_dir) / "_dictionary.csv"
    if not dictionary.exists():
        return {}
    import pandas as pd
    d = pd.read_csv(dictionary, encoding="utf-8-sig").fillna("")
    return {(r.table, r.column): r.description for r in d.itertuples()}


def build_script(schema, data_folder, descriptions=None):
    """The whole model as one TMDL createOrReplace script (text)."""
    descriptions = descriptions or {}
    hidden = {(f, c) for f, c, _, _ in RELATIONSHIPS}
    folder = str(data_folder).replace('"', '""')
    out = ["createOrReplace", "",
           f"{TAB}/// Folder with the Parquet files of step 1 (Home > Transform data > Edit parameters to change it)",
           f'{TAB}expression DataFolder = "{folder}" meta [IsParameterQuery=true, Type="Text", '
           f'IsParameterQueryRequired=true]',
           f"{TAB}{TAB}annotation PBI_ResultType = Text", ""]
    for table, columns in schema.items():
        out += [f"{TAB}/// {TABLE_DESCRIPTIONS[table]}", f"{TAB}table {table}", ""]
        if table == "fact_pnl":
            for folder_name, name, dax, fmt, text in MEASURES:
                out += [f"{TAB}{TAB}/// {text}", f"{TAB}{TAB}measure {_name(name)} = {dax}"]
                if fmt:
                    out.append(f"{TAB}{TAB}{TAB}formatString: {fmt}")
                out += [f"{TAB}{TAB}{TAB}displayFolder: {folder_name}", ""]
        for column, dtype in columns:
            if dtype not in DATA_TYPES:
                raise ValueError(f"{table}.{column}: type {dtype} not supported by the model")
            text = descriptions.get((table, column), "")
            if text:
                out.append(f"{TAB}{TAB}/// {text}")
            out += [f"{TAB}{TAB}column {column}", f"{TAB}{TAB}{TAB}dataType: {DATA_TYPES[dtype]}"]
            if column in FORMATS:
                out.append(f"{TAB}{TAB}{TAB}formatString: {FORMATS[column]}")
            elif dtype == "DOUBLE":
                out.append(f"{TAB}{TAB}{TAB}formatString: #,##0")
            summarize = "sum" if dtype == "DOUBLE" and column not in NO_SUM else "none"
            out.append(f"{TAB}{TAB}{TAB}summarizeBy: {summarize}")
            if (table, column) in hidden:
                out.append(f"{TAB}{TAB}{TAB}isHidden")
            if (table, column) in SORT_BY:
                out.append(f"{TAB}{TAB}{TAB}sortByColumn: {SORT_BY[(table, column)]}")
            out += [f"{TAB}{TAB}{TAB}sourceColumn: {column}", ""]
        out += [f"{TAB}{TAB}partition {table} = m", f"{TAB}{TAB}{TAB}mode: import", f"{TAB}{TAB}{TAB}source =",
                f"{TAB}{TAB}{TAB}{TAB}{TAB}let",
                f'{TAB}{TAB}{TAB}{TAB}{TAB}    Source = Parquet.Document(File.Contents(DataFolder & "\\{table}.parquet"))',
                f"{TAB}{TAB}{TAB}{TAB}{TAB}in", f"{TAB}{TAB}{TAB}{TAB}{TAB}    Source", ""]
    for fact, fcol, dim, dcol in RELATIONSHIPS:
        out += [f"{TAB}relationship {fact}_{fcol}_{dim}", f"{TAB}{TAB}fromColumn: {fact}.{fcol}",
                f"{TAB}{TAB}toColumn: {dim}.{dcol}", ""]
    return "\n".join(out)


def build(data_dir=POWERBI_DATA_DIR, out_dir=POWERBI_DIR):
    """Write helixa_model.tmdl and helixa_theme.json. Returns (tmdl path, theme path, schema)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    schema = read_schema(data_dir)
    script = build_script(schema, Path(data_dir).resolve(), _column_descriptions(data_dir))
    tmdl = out_dir / "helixa_model.tmdl"
    tmdl.write_text(script, encoding="utf-8")
    theme = out_dir / "helixa_theme.json"
    theme.write_text(json.dumps(THEME, indent=2), encoding="utf-8")
    return tmdl, theme, schema


if __name__ == "__main__":
    try:
        tmdl, theme, schema = build()
    except FileNotFoundError as problem:
        print(problem)
        sys.exit(1)
    columns = sum(len(c) for c in schema.values())
    print(f"{len(schema)} tables, {columns} columns, {len(RELATIONSHIPS)} relationships, {len(MEASURES)} measures")
    print(f"Model script: {tmdl}")
    print(f"Theme:        {theme}")
    print("Next: Power BI Desktop > TMDL view > paste the script > Apply > Home > Refresh.")
