"""Step 4: score the challenger against the manager simulator's answer key.

This is the ONLY file of Phase 5 that opens phase4/simulation_answer_key.csv.
The challenger (steps 2-3) never sees it; this file only grades its work afterwards,
like a teacher with the answer sheet. The score is written to a CSV in reports/,
NEVER into the database (the challenger reads the database).

Two "students" are graded on the same lines:
    AI      budget.challenge_findings.verdict        (Ollama, step 3)
    rules   budget.challenge_findings.rules_verdict  (rule checks alone, step 2)

What is measured:
    games found      a budget game (bias scenario) is found when ALL its lines are challenged
                     (salami = 3 lines: catching 1 of 3 is not enough)
    lines found      biased lines challenged / biased lines
    false alarms     honest lines challenged + challenged lines the key does not know
    right label      the bias_type matches the game (e.g. one_off_repeated for "2026 one-off put back")
    money            the extra amount the games added vs the savings the challenger proposes on them
Target (project plan): at least 9 of 10 games found, no false alarm.

Run:  python -m helixa_challenger.evaluate
      python -m helixa_challenger.evaluate --key C:\\some\\other\\simulation_answer_key.csv
"""
import argparse

import duckdb
import pandas as pd

from helixa_challenger.paths import DEFAULT_DB_PATH, REPORTS_DIR, ROOT_DIR

DEFAULT_ANSWER_KEY = ROOT_DIR / "phase4" / "simulation_answer_key.csv"
DEFAULT_SCORECARD = REPORTS_DIR / "challenger_scorecard.csv"

# Simulator scenario -> the label a good controller would use (challenger.BIAS_TYPES)
EXPECTED_LABEL = {
    "padding": "padding", "inflation_overstated": "inflation_above_parameter",
    "vague_justification": "vague_justification", "one_off_repeated": "one_off_repeated",
    "double_count": "double_count", "new_line_unexplained": "new_line_unexplained",
    "contingency_line": "contingency_cushion", "round_up": "rounding_up",
    "year_end_spike": "year_end_spending", "salami": "salami_slicing",
}
# Scenarios that ADD a new line in the template (line_id ends with -new); the others change an existing line.
NEW_LINE_SCENARIOS = {"new_line_unexplained", "double_count", "contingency_line", "honest_new_line"}

TARGET_GAMES = 9


def load_answer_key(path=DEFAULT_ANSWER_KEY):
    if not path.exists():
        raise SystemExit(f"Answer key not found: {path}\n"
                         "Run the Phase 4 manager simulator first (python -m helixa_returns.run_phase4 demo).")
    key = pd.read_csv(path, dtype={"cost_center": str, "account": str}, encoding="utf-8-sig")
    key = key[key.account.notna() & key.category.isin(["bias", "honest"])].copy()
    kind = key.scenario.map(lambda s: "new" if s in NEW_LINE_SCENARIOS else "n1")
    key["line_id"] = key.cost_center + "-" + key.account + "-" + kind
    return key


def score(findings, key):
    """Join findings and key line by line. Returns (scorecard per line, summary per method)."""
    card = findings.merge(key[["line_id", "scenario_id", "category", "scenario", "effect"]],
                          on="line_id", how="outer", indicator=True)
    card["category"] = card.category.fillna("unknown to the key")
    card["expected_label"] = card.scenario.map(EXPECTED_LABEL).fillna("none")
    card["ai_found"] = card.verdict.eq("challenge")
    card["rules_found"] = card.rules_verdict.eq("challenge")
    is_bias = card.category.eq("bias")
    # a biased line: challenged with the right label; any other line: right when NOT challenged
    card["label_ok"] = (card.ai_found & card.bias_type.eq(card.expected_label)).where(is_bias, ~card.ai_found)
    ai_label = card["ai_bias_type"] if "ai_bias_type" in card else card["bias_type"]
    card["ai_label_ok"] = card.ai_found & ai_label.eq(card.expected_label)
    card["rules_label_ok"] = card.rules_found & card.rules_bias_type.eq(card.expected_label)
    card["in_findings"] = card["_merge"] != "right_only"         # a biased line the read-back never saw
    card = card.drop(columns="_merge")

    bias = card[card.category == "bias"]
    not_bias = card[card.category != "bias"]
    rows = []
    for method, found, label_ok in (("AI", "ai_found", "label_ok"), ("rules", "rules_found", "rules_label_ok")):
        games = bias.groupby("scenario_id")[found].all()
        saving = card.loc[card[found] & (card.category == "bias"), "proposed_saving"].sum() if method == "AI" else \
            (card.loc[card[found] & (card.category == "bias"), "total_v1"]
             - card.loc[card[found] & (card.category == "bias"), "total_drv"]).sum()
        rows.append({
            "method": method,
            "games_found": int(games.sum()), "games": int(len(games)),
            "lines_found": int(bias[found].sum()), "biased_lines": int(len(bias)),
            "false_alarms": int(not_bias[found].sum()), "honest_lines": int((card.category == "honest").sum()),
            "right_label": int(bias[label_ok].sum()),
            "missed_games": ", ".join(f"{s} {bias[bias.scenario_id == s].scenario.iloc[0]}"
                                      for s, ok in games.items() if not ok),
            "target_met": bool(games.sum() >= TARGET_GAMES and not_bias[found].sum() == 0),
            "money_in_games": round(bias.effect.sum(), 0),
            "money_challenged": round(saving, 0),
        })
    summary = pd.DataFrame(rows)
    summary.loc[summary.method == "AI", "ai_own_label"] = int(bias.ai_label_ok.sum())
    return card, summary


def evaluate(db_path=DEFAULT_DB_PATH, key_path=DEFAULT_ANSWER_KEY, out_path=DEFAULT_SCORECARD):
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        findings = con.execute("SELECT * FROM budget.challenge_findings").df()
    finally:
        con.close()
    card, summary = score(findings, load_answer_key(key_path))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cols = ["line_id", "scenario_id", "category", "scenario", "verdict", "rules_verdict", "expected_label",
            "bias_type", "ai_bias_type", "rules_bias_type", "label_ok", "effect", "proposed_saving", "source"]
    card[[c for c in cols if c in card]].sort_values("line_id").to_csv(out_path, index=False, encoding="utf-8-sig")
    summary.to_csv(out_path.with_name("challenger_summary.csv"), index=False, encoding="utf-8-sig")
    return card, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 5 step 4: score the challenger against the answer key.")
    parser.add_argument("--key", type=lambda p: __import__("pathlib").Path(p), default=DEFAULT_ANSWER_KEY)
    args = parser.parse_args()
    card, summary = evaluate(key_path=args.key)
    pd.set_option("display.width", 220)
    for s in summary.itertuples():
        print(f"{s.method:<5}  games found {s.games_found}/{s.games}   lines found {s.lines_found}/{s.biased_lines}"
              f"   false alarms {s.false_alarms} (on {s.honest_lines} honest lines)"
              f"   right label {s.right_label}/{s.biased_lines}   target {'MET' if s.target_met else 'not met'}")
        if s.missed_games:
            print(f"       missed: {s.missed_games}")
    ai = summary[summary.method == "AI"].iloc[0]
    print(f"\nAI's own labels (before the rule labels): {int(ai.ai_own_label)}/{ai.biased_lines} right")
    print(f"Money: the games added {ai.money_in_games:,.0f}; the AI asks to remove {ai.money_challenged:,.0f} "
          "of it (local currencies)\n")
    view = card[card.category.isin(["bias", "honest"]) | card.ai_found].sort_values("line_id")
    print(view[["line_id", "category", "scenario", "verdict", "rules_verdict", "expected_label", "bias_type",
                "label_ok"]].to_string(index=False))
    print(f"\nScorecard: {DEFAULT_SCORECARD}  (CSV only, never in the database)")
