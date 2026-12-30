"""Phase 7 in one command: Parquet export, Power BI model script, AI comment, budget book.

    python -m helixa_cockpit.run_phase7                 everything (Ollama writes the comment if it is running)
    python -m helixa_cockpit.run_phase7 --rules-only    no AI: the comment comes from the rules template
    python -m helixa_cockpit.run_phase7 --refresh       ask the model again instead of using llm_cache/
    python -m helixa_cockpit.run_phase7 --model llama3.2:3b

Reads ../phase2/helixa.duckdb (read-only), so run Phases 2 to 6 first.
Then open powerbi/helixa_cockpit.pbix and press Refresh: the cockpit reads the new Parquet files.
"""
import argparse
import sys
import time

import duckdb

from helixa_cockpit.budget_book import build_book
from helixa_cockpit.commentary import write_commentary
from helixa_cockpit.export_parquet import export
from helixa_cockpit.paths import POWERBI_DATA_DIR
from helixa_cockpit.powerbi_model import build as build_model
from helixa_challenger.ollama_client import OllamaClient, load_settings


def run(rules_only=False, refresh=False, model=None, progress=print):
    start = time.perf_counter()
    progress("1/4 Parquet export for Power BI ...")
    counts, _ = export()
    progress(f"    {len(counts)} tables, {int(counts.rows.sum()):,} rows -> {POWERBI_DATA_DIR}")

    progress("2/4 Power BI model script (TMDL) and theme ...")
    tmdl, theme, _ = build_model()
    progress(f"    -> {tmdl}\n    -> {theme}")

    progress("3/4 Management comment of the month ...")
    client = None if rules_only else OllamaClient(load_settings(model=model))
    comment = write_commentary(client=client, rules_only=rules_only, refresh=refresh, progress=progress)
    who = f"AI ({comment['model']})" if comment["source"] == "ai" else "rules template"
    progress(f"    {comment['month']}: written by {who}, {comment['figures_checked']} figures checked")
    progress(f"    {comment['comment']['headline']}")

    progress("4/4 Excel budget book ...")
    path, sheets = build_book()
    progress(f"    {len(sheets)} sheets -> {path}")
    progress(f"\nPhase 7 done in {time.perf_counter() - start:.0f} s. "
             "In Power BI Desktop: Home > Refresh to load the new data.")
    return comment


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rules-only", action="store_true", help="no AI for the comment")
    parser.add_argument("--refresh", action="store_true", help="ignore llm_cache/ and ask the model again")
    parser.add_argument("--model", help="another Ollama model, e.g. llama3.2:3b")
    args = parser.parse_args(argv)
    try:
        run(rules_only=args.rules_only, refresh=args.refresh, model=args.model)
    except (RuntimeError, FileNotFoundError, duckdb.IOException) as problem:
        print(problem)
        print("(If the database is open in another program, close it and try again.)")
        return 1
    except PermissionError as problem:
        print(f"Cannot write {problem.filename}: close it (Excel, Power BI?) and run again.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
