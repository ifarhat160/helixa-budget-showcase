"""Run the whole Helixa budget project with one command, from the repository root:

    python run.py                  phases 1 to 7 (Ollama must be running, for the AI)
    python run.py --rules-only     same without AI: rule checks and a text template replace the model
    python run.py --from 5         start at phase 5 (the database of an earlier run must exist)
    python run.py --only 6         one phase only
    python run.py --tests          run the test suites instead of the pipeline

First time: python -m pip install -r requirements.txt

    1 SAP simulator       SE16N-style files                    phase1/sap_exports/
    2 Ingestion           DuckDB + data quality report         phase2/helixa.duckdb
    3 Driver budget       budget 2027 + 19 Excel templates     phase3/templates/
    4 Manager returns     read-back of the returned templates  budget version BUD2027_V1
    5 AI challenger       every changed line is challenged     phase5/reports/
    6 Variance engine     2027 actuals, causes, reforecast     phase6/reports/
    7 Cockpit             Parquet for Power BI, budget book    phase7/

No e-mail is ever sent: that is the job of the UiPath robots. If phase4/returns/ already
holds files collected by the robot (and config.json exists), they are read as they are.
Otherwise the simulated managers fill the templates again.
"""
import argparse
import importlib.util
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "phase2" / "helixa.duckdb"
NEEDED = ["numpy", "pandas", "duckdb", "pandera", "openpyxl", "faker"]
NAMES = {1: "SAP simulator", 2: "Ingestion and data quality", 3: "Driver-based budget", 4: "Manager returns",
         5: "AI budget challenger", 6: "Variance engine and reforecast", 7: "Cockpit data and budget book"}


def command(phase, rules_only=False, root=ROOT):
    """The module and options to run inside the phase folder."""
    ai = ["--rules-only"] if rules_only else []
    if phase == 4:
        collected = any((root / "phase4" / "returns").glob("BUD*.xlsx"))
        has_config = (root / "phase4" / "config.json").exists()
        # "demo" empties returns/ first, so it must not run over files the robot collected
        return ["helixa_returns.run_phase4", "report" if collected and has_config else "demo"]
    return {1: ["sap_simulator"],
            2: ["helixa_ingest.run_pipeline"],
            3: ["helixa_budget.run_budget"],
            5: ["helixa_challenger.run_phase5", *ai],
            6: ["helixa_variance.run_phase6"],
            7: ["helixa_cockpit.run_phase7", *ai]}[phase]


def run_module(phase, args):
    """Run `python -m ...` in the phase folder with this same Python. Returns (exit code, seconds)."""
    start = time.perf_counter()
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    code = subprocess.run([sys.executable, "-m", *args], cwd=ROOT / f"phase{phase}", env=env).returncode
    return code, time.perf_counter() - start


def ollama_is_running(url="http://localhost:11434/api/version"):
    try:
        with urllib.request.urlopen(url, timeout=2):
            return True
    except OSError:
        return False


def key_results():
    """Read the main figures back from the database, so the summary shows this run's numbers."""
    import duckdb
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        steps = con.execute("SELECT version, result_k_eur FROM budget.budget_cascade").fetchall()
        budget, actual, landing = con.execute(
            "SELECT budget_result, actual_h1, landing_result FROM variance.reforecast_summary "
            "WHERE company_code = 'GROUP'").fetchone()
        gap = con.execute("SELECT sum(gap_eur) FROM variance.reconciliation").fetchone()[0]
    finally:
        con.close()
    lines = ["Budget 2027 result, k EUR: " + " -> ".join(f"{v.replace('BUD2027_', '')} {r:,.0f}" for v, r in steps)]
    lines.append(f"June 2027 year to date: {actual / 1000:,.0f} k EUR, {gap / 1000:+,.0f} vs budget")
    lines.append(f"Full-year landing: {landing / 1000:,.0f} k EUR vs budget {budget / 1000:,.0f}")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--from", dest="first", type=int, choices=NAMES, metavar="N", help="start at phase N")
    which.add_argument("--only", type=int, choices=NAMES, metavar="N", help="run phase N only")
    parser.add_argument("--rules-only", action="store_true", help="no AI")
    parser.add_argument("--tests", action="store_true", help="run the test suites instead of the pipeline")
    args = parser.parse_args(argv)

    missing = [m for m in NEEDED + (["pytest"] if args.tests else []) if importlib.util.find_spec(m) is None]
    if missing:
        print(f"Missing packages: {', '.join(missing)}\nRun: python -m pip install -r requirements.txt")
        return 1

    phases = [args.only] if args.only else [p for p in NAMES if p >= (args.first or 1)]
    if not args.tests:
        if phases[0] > 2 and not DB_PATH.exists():
            print(f"{DB_PATH} does not exist yet: run python run.py without --from / --only first.")
            return 1
        if {5, 7} & set(phases) and not args.rules_only and not ollama_is_running():
            print("Ollama is not running. Start it and run again, or add --rules-only to work without AI\n"
                  "(the reports written by the AI are then replaced by the rules version).")
            return 1

    done = []
    for phase in phases:
        print(f"\n=== Phase {phase}: {NAMES[phase]} ===", flush=True)
        module = ["pytest", "-q", "tests"] if args.tests else command(phase, args.rules_only)
        code, seconds = run_module(phase, module)
        done.append((phase, code, seconds))
        if code and not args.tests:
            break

    print("\n=== Summary ===")
    for phase, code, seconds in done:
        print(f"{'OK    ' if code == 0 else 'FAILED'} phase {phase}  {NAMES[phase]:<32}{seconds:>6.0f} s")
    failed = [phase for phase, code, _ in done if code]
    if failed and not args.tests:
        print(f"\nStopped at phase {failed[0]}: the message is above. A PermissionError means a file is open in\n"
              f"Excel, or the database in another program: close it, then run: python run.py --from {failed[0]}")
    elif not args.tests and phases[-1] == 7:
        print()
        print("\n".join(key_results()))
        print("\nOpen phase7/powerbi/helixa_cockpit.pbix and press Refresh to load the new data.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
