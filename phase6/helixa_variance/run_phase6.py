"""Step 6b: the whole Phase 6 in one command.

    python -m helixa_variance.run_phase6

    1/7 budget_final     BUD2027_V2 + BUD2027_FINAL from V1 and the challenge (step 1)
    2/7 simulate_2027    2027 actuals January-June as SAP files + answer key  (step 2a)
    3/7 load_2027        through the Phase 2 pipeline into the database       (step 2b)
    4/7 variance         13 causes per month, company, account               (step 3)
    5/7 bridge           waterfall + top causes                              (step 4a)
    6/7 evaluate         score vs the answer key (skipped if it is missing)  (step 4b)
    7/7 reforecast       6+6 latest estimate RF2027_6P6                      (step 5)
        + report         html + Excel in reports/                            (step 6a)

Needs Phases 2 to 5 done first (budget.challenge_findings in ../phase2/helixa.duckdb).
Option: --keep-files  do not re-simulate, load the sap_exports_2027 files as they are
                      (e.g. files received from somebody else).
"""
import argparse
import sys

from helixa_variance.bridge import run_bridge
from helixa_variance.budget_final import build_final_budget
from helixa_variance.evaluate import evaluate
from helixa_variance.load_2027 import load_2027
from helixa_variance.paths import DEFAULT_DB_PATH, EXPORT_2027_DIR, REPORTS_DIR
from helixa_variance.reforecast import VERSION, run_reforecast
from helixa_variance.simulate_2027 import ANSWER_KEY_PATH, simulate
from helixa_variance.variance import run_variance
from helixa_variance.variance_report import build_report


def run(db_path=DEFAULT_DB_PATH, simulate_files=True, export_dir=EXPORT_2027_DIR, key_path=ANSWER_KEY_PATH,
        reports_dir=REPORTS_DIR):
    print("1/7 Final budget ...")
    casc, log = build_final_budget(db_path=db_path)
    final = casc.set_index("version").result_k_eur
    print(f"    {len(log)} challenged lines applied, result {final.iloc[-1]:,.1f} k EUR")

    if simulate_files:
        print("2/7 Simulate 2027 actuals ...")
        counts, key = simulate(db_path=db_path, out_dir=export_dir, key_path=key_path)
        print(f"    {counts['ACDOCA.txt']} ACDOCA rows, {len(key)} events planted")
    else:
        print("2/7 Simulate: skipped (--keep-files)")

    print("3/7 Load 2027 actuals through Phase 2 ...")
    summary, issues = load_2027(db_path=db_path, export_2027=export_dir)
    print(f"    {int(summary.rows.sum())} rows, {int(issues.n.sum()) if len(issues) else 0} flagged")

    print("4/7 Variance engine ...")
    detail, recon, _ = run_variance(db_path=db_path)
    print(f"    {len(detail)} variance lines, gap {recon.gap_eur.sum() / 1000:,.1f} k EUR, "
          f"unexplained {recon.difference_eur.abs().sum():,.2f} EUR")

    print("5/7 Bridge + top causes ...")
    bridge, top = run_bridge(db_path=db_path)
    print(f"    top cause: {top.explanation.iloc[0]}")

    print("6/7 Score vs the answer key ...")
    if key_path.exists():
        card, big = evaluate(db_path=db_path, key_path=key_path, reports_dir=reports_dir)
        loose = int((big.explained_by == "").sum())
        print(f"    {int(card.found.sum())}/{len(card)} events found, {loose} unexplained material variance(s)")
    else:
        print(f"    skipped: {key_path} not found (real actuals, nothing to grade against)")

    print("7/7 Reforecast + report ...")
    summ, _, _ = run_reforecast(db_path=db_path)
    g = summ.set_index("company_code").loc["GROUP"]
    print(f"    {VERSION}: landing {g.landing_result / 1000:,.1f} k EUR vs budget {g.budget_result / 1000:,.1f}")
    html_path, xlsx_path, _ = build_report(db_path=db_path, reports_dir=reports_dir)
    print(f"    {html_path}\n    {xlsx_path}")
    return summ


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 6: variance engine and reforecast in one command.")
    parser.add_argument("--keep-files", action="store_true", help="load sap_exports_2027 as it is, no simulation")
    args = parser.parse_args()
    if not DEFAULT_DB_PATH.exists():
        print(f"Database not found: {DEFAULT_DB_PATH}. Run Phases 2 to 5 first.")
        sys.exit(1)
    try:
        run(simulate_files=not args.keep_files)
    except (RuntimeError, FileNotFoundError) as problem:
        print(problem)
        sys.exit(1)
