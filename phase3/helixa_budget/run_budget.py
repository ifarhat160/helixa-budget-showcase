"""Step 5b: run the whole Phase 3 with one command:

    python -m helixa_budget.run_budget

drivers (step 1) -> production plan (step 2) -> budget in money (step 3)
-> Excel templates (step 4) -> summary report (step 5)
Needs the Phase 2 database: run python -m helixa_ingest.run_pipeline in phase2 first.
"""
from helixa_budget.budget_summary import DEFAULT_REPORT_PATH, build_summary
from helixa_budget.driver_budget import build_driver_budget
from helixa_budget.drivers import load_drivers
from helixa_budget.excel_templates import DEFAULT_OUT_DIR, build_templates
from helixa_budget.paths import DEFAULT_DB_PATH
from helixa_budget.production_plan import build_production_plan


def run(db_path=DEFAULT_DB_PATH, out_dir=DEFAULT_OUT_DIR, report_path=DEFAULT_REPORT_PATH):
    if not db_path.exists():
        raise SystemExit(f"Database not found: {db_path}\nRun the Phase 2 pipeline first.")
    print("1/5 Drivers ...")
    _, problems = load_drivers(db_path=db_path)
    if problems:                                   # never build a budget on broken drivers
        raise SystemExit("Driver problems, budget not built:\n  - " + "\n  - ".join(problems))
    print("    OK, no problem found")
    print("2/5 Production plan ...")
    plan = build_production_plan(db_path=db_path)
    print(f"    {plan['machine_hours']} machine-hour lines")
    print("3/5 Budget in money ...")
    bud = build_driver_budget(db_path=db_path)
    print(f"    {bud['driver_budget']} budget lines, {bud['n1_adjustments']} N-1 adjustments")
    print("4/5 Excel templates ...")
    dist = build_templates(db_path=db_path, out_dir=out_dir)
    print(f"    {len(dist)} files in {out_dir}")
    print("5/5 Summary ...")
    path, d = build_summary(db_path=db_path, report_path=report_path)
    k = d["kpi"]
    print(f"    profit {k['profit'] / 1e6:,.2f} M EUR ({k['profit'] / k['revenue']:.1%}), "
          f"{len(d['watch'])} points to challenge")
    print(f"\nDone. Report: {path}")
    return d


if __name__ == "__main__":
    run()
