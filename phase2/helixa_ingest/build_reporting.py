"""Step 5: build the "reporting" layer (also called "gold"): a star schema.

A star schema is how Power BI likes data:
- FACT tables hold the numbers (amounts, quantities, hours), one row per event.
- DIMENSION tables (dim_...) describe the "who / what / when": company, cost center,
  account, material, period... Facts point to them with a key (e.g. cost_center).
- BRIDGE tables link two dimensions (a product and its components, a product and
  its work centers).

This step is pure SQL: each table is one SELECT on the cleaned layer.
Column names become readable English (RBUKRS -> company_code) for Power BI.

Choice for flagged rows: fact_actuals keeps EVERY cleaned row, with a column
dq_status ('ok' or 'flagged') and dq_rules. Totals then match SAP, and Power BI can
filter out flagged rows or show them. Nothing is "corrected" silently.
"""
import duckdb

from helixa_ingest.load_raw import DEFAULT_DB_PATH

# Account number -> reporting line (P&L structure used in Power BI)
REPORTING_LINE_SQL = """
    CASE
        WHEN SAKNR LIKE '70%'                    THEN 'Revenue'
        WHEN SAKNR IN ('601000', '602100', '603100') THEN 'Material'
        WHEN SAKNR = '611000'                    THEN 'Subcontracting'
        WHEN SAKNR IN ('641000', '645000')       THEN 'Labour'
        WHEN SAKNR = '681100'                    THEN 'Depreciation'
        WHEN SAKNR IN ('666000', '766000')       THEN 'FX result'
        WHEN SAKNR LIKE '9%'                     THEN 'Internal allocation'
        ELSE 'Overheads'
    END
"""

PROGRAMS = [("SL200", "SkyLiner 200", "Single-aisle airliner"),
            ("WB9", "WideBody 9", "Wide-body airliner"),
            ("BJ7", "BizJet 7", "Business jet")]

TABLES = {
    # ------------------------------------------------------------ dimensions
    "dim_company": """
        SELECT BUKRS AS company_code, BUTXT AS company_name, ORT01 AS city,
               LAND1 AS country, WAERS AS currency
        FROM cleaned.t001""",

    "dim_plant": """
        SELECT w.WERKS AS plant, w.NAME1 AS plant_name, w.ORT01 AS city, c.BUKRS AS company_code
        FROM cleaned.t001w w JOIN cleaned.t001 c ON c.LAND1 = w.LAND1""",

    "dim_cost_center": """
        SELECT KOSTL AS cost_center, KTEXT AS cost_center_name, BUKRS AS company_code,
               KOSAR AS category, VERAK AS responsible, DATAB AS valid_from, DATBI AS valid_to
        FROM cleaned.csks_cskt""",

    "dim_account": f"""
        SELECT SAKNR AS account, TXT50 AS account_name, GLACCOUNT_TYPE AS account_type,
               {REPORTING_LINE_SQL} AS reporting_line
        FROM cleaned.ska1_skat""",

    "dim_program": "SELECT * FROM programs",

    "dim_material": """
        SELECT MATNR AS material, BWKEY AS plant, MAKTX AS material_name, MTART AS material_type,
               NULLIF(MATKL, '') AS program, MEINS AS unit,
               STPRS / CAST(PEINH AS DOUBLE) AS standard_price, WAERS AS currency
        FROM cleaned.mara_mbew""",

    "dim_work_center": """
        SELECT ARBPL AS work_center, WERKS AS plant, KTEXT AS work_center_name,
               KOSTL AS cost_center, TARIF AS hourly_rate, WAERS AS currency,
               CAST(ANZMA AS INTEGER) AS machines, KAPAZ AS monthly_capacity_hours
        FROM cleaned.crhd""",

    "dim_supplier": """
        SELECT LIFNR AS supplier, NAME1 AS supplier_name, LAND1 AS country, WAERS AS currency
        FROM cleaned.lfa1""",

    "dim_period": """
        SELECT y * 100 + m AS period_key, y AS fiscal_year, m AS period,
               make_date(y, m, 1) AS month_start, 'Q' || ((m + 2) // 3) AS quarter,
               strftime(make_date(y, m, 1), '%m.%Y') AS label
        FROM range(2025, 2028) t(y), range(1, 13) p(m)""",

    "dim_version": """
        SELECT * FROM (VALUES
            ('ACT',        'Actuals (SAP)',               'actual'),
            ('BUD2026',    'Budget 2026',                 'budget'),
            ('BUD2027_V1', 'Budget 2027, first draft',    'budget'),
            ('BUD2027_V2', 'Budget 2027, after challenge','budget'),
            ('BUD2027_FINAL', 'Budget 2027, approved',    'budget'),
            ('RF',         'Reforecast',                  'forecast')
        ) v(version, version_name, version_type)""",

    # ------------------------------------------------------------ bridges
    "bridge_bom": """
        SELECT MATNR AS parent_material, WERKS AS plant, IDNRK AS component,
               MENGE / BMENG AS quantity_per_unit, MEINS AS unit
        FROM cleaned.stko_stpo""",

    "bridge_routing": """
        SELECT MATNR AS material, WERKS AS plant, VORNR AS operation, ARBPL AS work_center,
               VGW01 / BMSCH AS standard_hours_per_unit
        FROM cleaned.plko_plpo""",

    # ------------------------------------------------------------ facts
    "fact_actuals": """
        SELECT 'ACT' AS version, RBUKRS AS company_code,
               GJAHR * 100 + POPER_REPORT AS period_key, GJAHR AS fiscal_year,
               POPER_REPORT AS period, BUDAT AS posting_date,
               RACCT AS account, RCNTR AS cost_center, NULLIF(MATNR, '') AS material,
               NULLIF(WERKS, '') AS plant, LIFNR AS supplier, AUFNR AS production_order,
               BELNR AS document, DOCLN AS line, NULLIF(XBLNR, '') AS invoice_reference,
               HSL AS amount_local, RHCUR AS local_currency, KSL AS amount_eur,
               MSL AS quantity, NULLIF(RUNIT, '') AS unit, SGTXT AS text,
               CASE WHEN dq_rules IS NULL THEN 'ok' ELSE 'flagged' END AS dq_status, dq_rules
        FROM cleaned.acdoca""",

    "fact_budget": """
        SELECT CATEGORY AS version, RBUKRS AS company_code, GJAHR * 100 + POPER AS period_key,
               GJAHR AS fiscal_year, POPER AS period, RACCT AS account, RCNTR AS cost_center,
               NULLIF(MATNR, '') AS material, NULLIF(WERKS, '') AS plant,
               HSL AS amount_local, RHCUR AS local_currency, KSL AS amount_eur,
               MSL AS quantity, NULLIF(RUNIT, '') AS unit
        FROM cleaned.acdocp""",

    "fact_production": """
        SELECT a.AUFNR AS production_order, a.MATNR AS material, a.WERKS AS plant,
               a.VORNR AS operation, a.ARBPL AS work_center,
               year(a.BUDAT) * 100 + month(a.BUDAT) AS period_key, a.BUDAT AS confirmation_date,
               a.LMNGA AS good_quantity, a.XMNGA AS scrap_quantity, a.ISM01 AS actual_hours,
               (a.LMNGA + a.XMNGA) * r.standard_hours_per_unit AS standard_hours,
               CASE WHEN a.dq_rules IS NULL THEN 'ok' ELSE 'flagged' END AS dq_status, a.dq_rules
        FROM cleaned.afko_afru a
        LEFT JOIN reporting.bridge_routing r
               ON r.material = a.MATNR AND r.plant = a.WERKS AND r.operation = a.VORNR""",

    "fact_stock_movement": """
        SELECT MBLNR AS material_document, ZEILE AS line, BWART AS movement_type,
               CASE BWART WHEN '101' THEN 'Goods receipt' WHEN '261' THEN 'Issue to order'
                          ELSE BWART END AS movement_name,
               MATNR AS material, WERKS AS plant,
               year(BUDAT) * 100 + month(BUDAT) AS period_key, BUDAT AS posting_date,
               CASE WHEN SHKZG = 'H' THEN -MENGE ELSE MENGE END AS quantity, MEINS AS unit,
               CASE WHEN SHKZG = 'H' THEN -DMBTR ELSE DMBTR END AS value_local, WAERS AS currency,
               AUFNR AS production_order, LIFNR AS supplier,
               CASE WHEN dq_rules IS NULL THEN 'ok' ELSE 'flagged' END AS dq_status, dq_rules
        FROM cleaned.matdoc""",

    "fact_fx_rate": """
        SELECT CASE KURST WHEN 'M' THEN 'average' WHEN 'C' THEN 'closing'
                          WHEN 'P' THEN 'budget' END AS rate_type,
               year(VALID_FROM) * 100 + month(VALID_FROM) AS period_key, VALID_FROM AS rate_date,
               FCURR AS from_currency, TCURR AS to_currency, UKURS AS rate
        FROM cleaned.tcurr""",
}


def build_reporting(db_path=DEFAULT_DB_PATH):
    """Create schema 'reporting' with all dim_, bridge_ and fact_ tables. Returns row counts."""
    con = duckdb.connect(str(db_path))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS reporting")
        con.execute("CREATE OR REPLACE TEMP TABLE programs (program VARCHAR, program_name VARCHAR, description VARCHAR)")
        con.executemany("INSERT INTO programs VALUES (?, ?, ?)", PROGRAMS)
        counts = {}
        for name, select in TABLES.items():      # order matters: bridges before facts
            con.execute(f"CREATE OR REPLACE TABLE reporting.{name} AS {select}")
            counts[name] = con.execute(f"SELECT COUNT(*) FROM reporting.{name}").fetchone()[0]
    finally:
        con.close()
    return counts


if __name__ == "__main__":
    # Run: python -m helixa_ingest.build_reporting  (after load_raw and build_cleaned)
    for name, n in build_reporting().items():
        print(f"reporting.{name:<20} {n:>6} rows")

    con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
    print("\nFirst look: 2026 P&L by reporting line, actuals vs budget (k EUR, clean rows only)")
    print(con.sql("""
        WITH act AS (
            SELECT a.reporting_line, SUM(f.amount_eur) AS actual
            FROM reporting.fact_actuals f JOIN reporting.dim_account a USING (account)
            WHERE f.fiscal_year = 2026 AND f.dq_status = 'ok' GROUP BY ALL),
        bud AS (
            SELECT a.reporting_line, SUM(f.amount_eur) AS budget
            FROM reporting.fact_budget f JOIN reporting.dim_account a USING (account)
            WHERE f.version = 'BUD2026' GROUP BY ALL)
        SELECT reporting_line,
               ROUND(-actual / 1000) AS actual_k_eur,     -- minus sign: show revenue as positive
               ROUND(-budget / 1000) AS budget_k_eur,
               ROUND((budget - actual) / 1000) AS variance_k_eur  -- + = better than budget
        FROM act FULL JOIN bud USING (reporting_line)
        ORDER BY reporting_line
    """))
    con.close()
