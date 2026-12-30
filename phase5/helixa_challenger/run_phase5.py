"""Step 6: the whole Phase 5 in one command.

    python -m helixa_challenger.run_phase5

    1/4 evidence          facts + rule checks per changed line     (step 2)
    2/4 challenger        the AI judges every line (Ollama)         (step 3; cached answers are reused)
    3/4 evaluate          score vs the simulator's answer key        (step 4; skipped if the key is missing)
    4/4 challenge_report  html report + e-mails for the Send robot   (step 5)

Needs Phase 4 done first (budget.manager_input in ../phase2/helixa.duckdb).
Options: --rules-only (no AI), --refresh (ask the model again), --model llama3.2:3b,
         --deadline 2027-01-08 (answer deadline in the e-mails), --no-mails.
"""
import argparse
import sys
from datetime import date

from helixa_challenger.challenge_report import DEFAULT_REPORT_PATH, LOGS_DIR, OUTBOX_DIR
from helixa_challenger.challenge_report import run as build_report_and_mails
from helixa_challenger.challenger import run_challenger
from helixa_challenger.evaluate import DEFAULT_ANSWER_KEY, evaluate
from helixa_challenger.evidence import build_evidence
from helixa_challenger.ollama_client import OllamaClient, load_settings
from helixa_challenger.paths import DEFAULT_DB_PATH, REPORTS_DIR


def run(db_path=DEFAULT_DB_PATH, rules_only=False, refresh=False, model=None, deadline=None, mails=True,
        key_path=DEFAULT_ANSWER_KEY, reports_dir=REPORTS_DIR, outbox=OUTBOX_DIR, cfg=None, client=None):
    print("1/4 Evidence + rule checks ...")
    evidence, _ = build_evidence(db_path=db_path)
    print(f"    {len(evidence)} changed lines, {int(evidence.suspicious_by_rules.sum())} suspicious by the rules")

    print("2/4 Challenger" + (" (rules only)" if rules_only else " (AI, about 15-30 s per new line) ..."))
    if client is None and not rules_only:
        client = OllamaClient(load_settings(model=model))
    findings = run_challenger(db_path=db_path, client=client, rules_only=rules_only, refresh=refresh,
                              progress=lambda text: print("    " + text))
    ch = findings[findings.verdict == "challenge"]
    print(f"    {len(ch)} of {len(findings)} lines challenged")

    print("3/4 Score vs the answer key ...")
    if key_path.exists():
        _, summary = evaluate(db_path=db_path, key_path=key_path, out_path=reports_dir / "challenger_scorecard.csv")
        for s in summary.itertuples():
            print(f"    {s.method:<5} games {s.games_found}/{s.games}, lines {s.lines_found}/{s.biased_lines}, "
                  f"false alarms {s.false_alarms}, labels {s.right_label}/{s.biased_lines}"
                  f" -> target {'MET' if s.target_met else 'not met'}")
    else:
        print(f"    skipped: {key_path} not found (real budget campaign, nothing to grade against)")

    print("4/4 Report + e-mails ...")
    report_path = reports_dir / DEFAULT_REPORT_PATH.name
    d, mails_df, note = build_report_and_mails(db_path=db_path, deadline=deadline, mails=mails, cfg=cfg,
                                               outbox=outbox, report_path=report_path,
                                               summary_path=reports_dir / "challenger_summary.csv")
    r = d["result"]
    print(f"    {report_path}")
    print(f"    result k EUR: DRV {r.get('BUD2027_DRV', 0):,.0f} -> V1 {r.get('BUD2027_V1', 0):,.0f} "
          f"-> after challenge {r['after challenge']:,.0f}")
    print(f"    {note}")
    if mails_df is not None and len(mails_df):
        print("\nNext (UiPath): Send robot with")
        print(f"   in_ListFile = {outbox / 'challenge_list.csv'}")
        print(f"   in_LogFile  = {LOGS_DIR / 'challenge_log.csv'}")
    return findings, d, mails_df


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 5: the AI budget challenger in one command.")
    parser.add_argument("--rules-only", action="store_true", help="no AI: the rule checks decide")
    parser.add_argument("--refresh", action="store_true", help="ignore llm_cache/ and ask the model again")
    parser.add_argument("--model", help="another Ollama model, e.g. llama3.2:3b")
    parser.add_argument("--deadline", type=date.fromisoformat, help="answer deadline YYYY-MM-DD (default: in 7 days)")
    parser.add_argument("--no-mails", action="store_true", help="only the html report, no e-mail list")
    args = parser.parse_args()
    if not DEFAULT_DB_PATH.exists():
        print(f"Database not found: {DEFAULT_DB_PATH}. Run Phases 2 to 4 first.")
        sys.exit(1)
    run(rules_only=args.rules_only, refresh=args.refresh, model=args.model, deadline=args.deadline,
        mails=not args.no_mails)
