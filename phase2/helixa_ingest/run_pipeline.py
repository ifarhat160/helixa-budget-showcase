"""Run the whole Phase 2 pipeline with one command:

    python -m helixa_ingest.run_pipeline

raw (step 2) -> quality checks + cleaned (steps 3-4) -> reporting (step 5) -> report (step 6)
"""
from helixa_ingest.build_cleaned import build_cleaned
from helixa_ingest.build_reporting import build_reporting
from helixa_ingest.dq_report import build_report
from helixa_ingest.load_raw import DEFAULT_DB_PATH, load_raw


def run(db_path=DEFAULT_DB_PATH):
    print("1/4 Loading raw layer ...")
    raw = load_raw(db_path=db_path)
    print(f"    {len(raw)} tables, {sum(raw.values()):,} rows")
    print("2/4 Quality checks + cleaned layer ...")
    cleaned = build_cleaned(db_path=db_path)
    print(f"    {cleaned['dq_issues']} issues written to cleaned.dq_issues")
    print("3/4 Reporting layer ...")
    reporting = build_reporting(db_path=db_path)
    print(f"    {len(reporting)} tables")
    print("4/4 Data quality report ...")
    path, _, man = build_report(db_path=db_path)
    if man is not None:
        print(f"    planted anomalies caught: {(man['caught'] == 'yes').sum()} / {len(man)}")
    print(f"\nDone. Database: {db_path}\nReport:   {path}")


if __name__ == "__main__":
    run()
