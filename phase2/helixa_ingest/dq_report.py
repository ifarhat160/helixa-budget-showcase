"""Step 6: the data quality report.

Writes ONE html file (reports/dq_report.html) that you open in your browser.
It answers the questions a controller asks before trusting the numbers:
1. Did everything load?           rows per table in raw / cleaned / reporting
2. How many problems, how bad?    issues by severity and by rule
3. How much money is at stake?    EUR amount of the flagged ACDOCA rows, per rule
4. Which rows exactly?            the full list, with what the pipeline did
5. Did we catch the planted ones? comparison with the simulator's manifest

The report is built from DuckDB with SQL, then turned into HTML with pandas.
"""
import html
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

from helixa_ingest.load_raw import DEFAULT_DB_PATH
from helixa_ingest.sap_reader import DEFAULT_EXPORT_DIR

DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "dq_report.html"

CSS = """
body { font-family: Segoe UI, Arial, sans-serif; margin: 32px; color: #222; max-width: 1100px; }
h1 { margin-bottom: 4px; } .sub { color: #666; margin-top: 0; }
.kpis { display: flex; gap: 16px; margin: 24px 0; }
.kpi { border: 1px solid #ddd; border-radius: 8px; padding: 12px 20px; min-width: 150px; }
.kpi b { display: block; font-size: 28px; }
table { border-collapse: collapse; margin: 8px 0 24px; font-size: 13px; }
th, td { border-bottom: 1px solid #e5e5e5; padding: 5px 10px; text-align: left; }
th { background: #f4f4f4; } td.num { text-align: right; }
.high { color: #b00020; font-weight: 600; } .medium { color: #b26a00; } .info { color: #555; }
"""


def table_html(df: pd.DataFrame) -> str:
    """DataFrame -> html table, numbers right-aligned, severity coloured."""
    out = ["<table><tr>" + "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns) + "</tr>"]
    for row in df.itertuples(index=False):
        cells = []
        for col, value in zip(df.columns, row):
            if isinstance(value, float) and pd.isna(value):
                cells.append("<td></td>")
            elif isinstance(value, float):
                cells.append(f'<td class="num">{value:,.2f}</td>')
            elif isinstance(value, int):
                cells.append(f'<td class="num">{value:,}</td>')
            else:
                text = "" if value is None or value is pd.NA else html.escape(str(value))
                css = f' class="{text}"' if col == "severity" else ""
                cells.append(f"<td{css}>{text}</td>")
        out.append("<tr>" + "".join(cells) + "</tr>")
    return "\n".join(out) + "</table>"


def collect(con):
    """Run the SQL queries the report needs. Returns a dict of DataFrames / numbers."""
    q = lambda sql: con.execute(sql).df()
    data = {}
    # exact row count of every raw and cleaned table
    tables = con.execute("""SELECT schema_name, table_name FROM duckdb_tables()
                            WHERE schema_name IN ('raw', 'cleaned')""").fetchall()
    counts = pd.DataFrame(
        [(t, s, con.execute(f"SELECT COUNT(*) FROM {s}.{t}").fetchone()[0]) for s, t in tables],
        columns=["table", "layer", "rows"])
    data["layers"] = (counts.pivot(index="table", columns="layer", values="rows")
                      .reindex(columns=["raw", "cleaned"]).dropna().astype(int).reset_index())
    data["layers"]["removed"] = data["layers"]["raw"] - data["layers"]["cleaned"]

    data["by_severity"] = q("""
        SELECT severity, COUNT(*) AS issues FROM cleaned.dq_issues
        GROUP BY severity ORDER BY CASE severity WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END""")

    # EUR at stake: flagged actuals rows, per rule (a row can break 2 rules: counted in each)
    data["by_rule"] = q("""
        WITH rule_list AS (
            SELECT rule, severity, ANY_VALUE("table") AS "table", ANY_VALUE(message) AS meaning,
                   ANY_VALUE(action) AS action, COUNT(*) AS issues
            FROM cleaned.dq_issues GROUP BY rule, severity),
        money AS (
            SELECT TRIM(r.rule) AS rule, SUM(ABS(f.amount_eur)) AS eur_at_stake
            FROM reporting.fact_actuals f, UNNEST(string_split(f.dq_rules, ',')) AS r(rule)
            WHERE f.dq_status = 'flagged' GROUP BY 1)
        SELECT l.severity, l.rule, l."table", l.issues,
               CASE WHEN l."table" = 'ACDOCA'                 -- money only exists in the journal
                    THEN ROUND(COALESCE(m.eur_at_stake, 0), 2) END AS eur_at_stake,
               l.meaning, l.action
        FROM rule_list l LEFT JOIN money m USING (rule)
        ORDER BY CASE l.severity WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                 eur_at_stake DESC NULLS LAST""")

    data["details"] = q("""
        SELECT severity, rule, "table", record_key, field, value, action
        FROM cleaned.dq_issues ORDER BY "table", rule, record_key""")

    data["share"] = con.execute("""
        SELECT SUM(ABS(amount_eur)) FILTER (WHERE dq_status = 'flagged') / SUM(ABS(amount_eur)),
               COUNT(*) FILTER (WHERE dq_status = 'flagged'), COUNT(*)
        FROM reporting.fact_actuals""").fetchone()
    return data


def manifest_check(details, export_dir=DEFAULT_EXPORT_DIR):
    """Compare with the simulator's list of planted errors (only exists for simulated data)."""
    path = Path(export_dir) / "_manifest" / "anomalies.csv"
    if not path.exists():
        return None
    man = pd.read_csv(path, dtype=str, keep_default_na=False)
    found = set(zip(details["rule"], details["table"], details["record_key"]))
    man["caught"] = [("yes" if (c, t, k) in found else "NO")
                     for c, t, k in zip(man["category"], man["table"], man["record_key"])]
    return man[["anomaly_id", "category", "table", "description", "caught"]]


def build_report(db_path=DEFAULT_DB_PATH, report_path=DEFAULT_REPORT_PATH):
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        data = collect(con)
    finally:
        con.close()
    man = manifest_check(data["details"])
    share, flagged_rows, all_rows = data["share"]
    n_issues = int(data["by_severity"]["issues"].sum())
    n_high = int(data["by_severity"].set_index("severity")["issues"].get("high", 0))

    parts = [
        f"<html><head><meta charset='utf-8'><title>Helixa data quality report</title>"
        f"<style>{CSS}</style></head><body>",
        "<h1>Helixa Aerospace: data quality report</h1>",
        f"<p class='sub'>SAP exports 01.2025 to 12.2026, FR01 and US01. "
        f"Generated {datetime.now():%d.%m.%Y %H:%M}.</p>",
        "<div class='kpis'>",
        f"<div class='kpi'><b>{n_issues}</b>issues found</div>",
        f"<div class='kpi'><b>{n_high}</b>high severity</div>",
        f"<div class='kpi'><b>{flagged_rows} / {all_rows:,}</b>actuals rows flagged</div>",
        f"<div class='kpi'><b>{share:.2%}</b>of actuals volume (|EUR|) flagged</div>",
    ]
    if man is not None:
        parts.append(f"<div class='kpi'><b>{(man['caught'] == 'yes').sum()} / {len(man)}</b>"
                     "planted anomalies caught</div>")
    parts += [
        "</div>",
        "<h2>1. Issues by rule</h2>",
        "<p>EUR at stake = sum of the absolute EUR amounts of the flagged actuals rows. "
        "Rows that were removed (exact duplicates) are no longer in the actuals, so they show 0. "
        "Rules on other tables (production, stock, FX rates) have no EUR amount: left empty.</p>",
        table_html(data["by_rule"]),
        "<h2>2. Did everything load?</h2>",
        "<p>Rows per table. Only exact duplicate rows are removed between raw and cleaned.</p>",
        table_html(data["layers"]),
        "<h2>3. All issues</h2>",
        table_html(data["details"]),
    ]
    if man is not None:
        parts += ["<h2>4. Check against the simulator's planted anomalies</h2>", table_html(man)]
    parts.append("</body></html>")

    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(parts), encoding="utf-8")
    return report_path, data, man


if __name__ == "__main__":
    # Run: python -m helixa_ingest.dq_report  (after load_raw, build_cleaned, build_reporting)
    path, data, man = build_report()
    print(data["by_rule"][["severity", "rule", "issues", "eur_at_stake"]].to_string(index=False))
    if man is not None:
        print(f"\nPlanted anomalies caught: {(man['caught'] == 'yes').sum()} / {len(man)}")
    print(f"\nReport written: {path}")
    print("Open it by double-clicking the file, or run:  start reports\\dq_report.html")
