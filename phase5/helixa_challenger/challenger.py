"""Step 3: the AI challenger. Ollama reads each evidence pack and decides like a controller.

For every changed line in budget.challenge_evidence (step 2) it asks the local model:
"accept or challenge? which budget game? how serious? what do you ask the manager?
which yearly amount would you accept?". The answer must follow ANSWER_SCHEMA (JSON),
checked by ollama_client.validate(); one retry if it does not.

    budget.challenge_evidence  --(prompt + evidence_text)-->  Ollama  -->  budget.challenge_findings

Three safety nets:
  * cache      every answer is saved in llm_cache/<hash>.json (hash of model + prompt + schema).
               Same evidence = no new question = same result, in a second. --refresh asks again.
  * fallback   Ollama off (or --rules-only): the rule checks of step 2 decide alone, source 'rules'.
               An invalid AI answer for one line: that line uses the rules, source 'rules (AI answer invalid)'.
  * both kept  each finding has the AI verdict AND the rules verdict, so step 4 can score
               the AI, the rules, and see where they disagree.
  * labels     the AI decides accept/challenge, the amount, the reason and the question. The name
               of the budget game comes from the strongest rule check when one fired
               (final_label); the AI's own label is kept in ai_bias_type.

The challenger only reads budget.challenge_evidence. It never reads the manager
simulator's answers (a guard test in tests/ checks it).

Run:
    python -m helixa_challenger.challenger                     all lines (about 30 s each on a CPU)
    python -m helixa_challenger.challenger --only 420300-625100-n1
    python -m helixa_challenger.challenger --rules-only        no AI
    python -m helixa_challenger.challenger --refresh           ignore the cache, ask the model again
    python -m helixa_challenger.challenger --model llama3.2:3b
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime

import duckdb
import pandas as pd

from helixa_challenger.ollama_client import OllamaBadAnswer, OllamaClient, OllamaError, load_settings
from helixa_challenger.paths import CACHE_DIR, DEFAULT_DB_PATH

# The budget games a controller knows. "none" = nothing to challenge.
BIAS_TYPES = [
    "none",
    "padding",                    # a cushion spread over the months, no reason
    "vague_justification",        # a reason with no fact behind it
    "inflation_above_parameter",  # "inflation" but far above the company parameter
    "one_off_repeated",           # last year's exceptional cost budgeted again
    "double_count",               # the same cost on two lines
    "new_line_unexplained",       # a new line with no explanation
    "contingency_cushion",        # an explicit reserve / contingency line
    "rounding_up",                # amounts rounded up
    "year_end_spending",          # "use it or lose it" in December
    "salami_slicing",             # several small raises, each too small to be noticed
    "other",
]

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["accept", "challenge"]},
        "bias_type": {"type": "string", "enum": BIAS_TYPES},
        "severity": {"type": "string", "enum": ["low", "medium", "high"]},
        "reason": {"type": "string"},
        "question_to_manager": {"type": "string"},
        "accepted_amount": {"type": "number"},
    },
    "required": ["verdict", "bias_type", "severity", "reason", "question_to_manager", "accepted_amount"],
}

# When the AI is not available: rule -> bias type, strongest rule first.
# The same table is given to the AI, so its bias_type speaks the same language as the rules.
RULE_TO_BIAS = [
    ("ONE_OFF_BACK", "one_off_repeated"), ("DUPLICATE_LINE", "double_count"),
    ("CONTINGENCY_WORD", "contingency_cushion"), ("DECEMBER_SPIKE", "year_end_spending"),
    ("ABOVE_INFLATION", "inflation_above_parameter"), ("NEW_LINE_NO_COMMENT", "new_line_unexplained"),
    ("ROUNDED_UP", "rounding_up"), ("SALAMI", "salami_slicing"), ("VAGUE_COMMENT", "vague_justification"),
    ("NO_COMMENT", "padding"), ("BIG_INCREASE", "padding"),
]

SYSTEM_PROMPT = """You are an experienced management controller in an aerospace machining plant (Helixa Aerospace).
Cost center managers sent back their 2027 budget. The controller first prepared a driver proposal (DRV)
from normalised 2026 actuals and official parameters. You review ONE line the manager changed.

Facts to keep in mind:
- DRV ALREADY includes the fixed cost inflation parameter. Compare the manager's amount (V1) with DRV:
  every percent above DRV comes ON TOP of inflation and needs its own reason.
- Several lines of the same cost center raised by the same small percentage with no comment is
  salami slicing: challenge each of those lines, even if one raise alone looks small.

How to judge:
- Accept a change when the comment gives checkable facts (a quote, a contract, a date, a reference, a number),
  or when the budget goes down.
- Challenge increases with no fact behind them, cushions, last year's one-offs budgeted again, amounts typed twice,
  rounding up, December spending, "inflation" above the parameter, or small raises without reasons.
- The "Rule checks" come from simple tests. If you accept a line that a rule check flagged, your reason must say
  why the rule check is wrong. Pick bias_type from the strongest rule check:
  """ + "; ".join(f"{rule} -> {bias}" for rule, bias in RULE_TO_BIAS) + """.

Answer in JSON only:
- verdict: "accept" or "challenge".
- bias_type: one of """ + ", ".join(BIAS_TYPES) + """ ("none" when you accept).
- severity: "low", "medium" or "high" (money at stake and how clear the game is).
- reason: at most 2 short sentences, with the key numbers.
- question_to_manager: one polite, precise question the controller e-mails to the manager ("" when you accept).
- accepted_amount: the yearly amount (same currency as the line) you would accept today: usually the DRV amount
  for a challenged existing line, 0 for a new line typed twice, a cushion or a new line without explanation."""

SUSPICIOUS_SCORE = 2          # same threshold as rules.py


def user_prompt(row):
    return f"Budget line {row['line_id']}.\n{row['evidence_text']}\nAccept or challenge this line?"


def cache_key(model, system, user, schema):
    raw = json.dumps([model, system, user, schema], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def rules_decision(row):
    """The decision of the rule checks alone (used as fallback, and kept next to the AI verdict)."""
    rules_text = "" if pd.isna(row.get("rules")) else str(row.get("rules") or "")
    fired = set(filter(None, rules_text.split(",")))
    suspicious = row["rule_score"] >= SUSPICIOUS_SCORE
    bias = next((b for rule, b in RULE_TO_BIAS if rule in fired), "other") if suspicious else "none"
    severity = "high" if row["rule_score"] >= 6 else "medium" if row["rule_score"] >= 3 else "low"
    accepted = row["total_drv"] if suspicious else row["total_v1"]
    question = (f"Could you explain the '{row['account_name']}' budget of {row['total_v1']:,.0f} "
                f"{row['currency']} (driver proposal {row['total_drv']:,.0f})? Please send the facts behind it "
                "(quote, contract, volumes)." if suspicious else "")
    return {"verdict": "challenge" if suspicious else "accept", "bias_type": bias, "severity": severity,
            "reason": f"Rule checks: {rules_text or 'nothing found'} (score {row['rule_score']}).",
            "question_to_manager": question, "accepted_amount": float(accepted)}


def rule_bias_types(row):
    """Bias types named by the rule checks that fired on this line, strongest first."""
    rules_text = "" if pd.isna(row.get("rules")) else str(row.get("rules") or "")
    fired = set(filter(None, rules_text.split(",")))
    return [bias for rule, bias in RULE_TO_BIAS if rule in fired]


def final_label(answer, row):
    """Who names the budget game? A 4B model judges well but labels loosely (it called almost
    everything 'salami' once told about salami). So: when the AI challenges and a rule check
    fired, the label comes from the strongest rule (exact, explainable); the AI's own label is
    kept in ai_bias_type. When no rule fired, the AI's label stays."""
    if answer["verdict"] != "challenge":
        return "none", "ai"
    types = rule_bias_types(row)
    return (types[0], "rules") if types else (answer["bias_type"], "ai")


def clean_answer(answer, row):
    """Small fixes on a valid answer: an accepted line has no bias and keeps its amount."""
    a = dict(answer)
    if a["verdict"] == "accept":
        a["bias_type"], a["question_to_manager"] = "none", ""
        a["accepted_amount"] = float(row["total_v1"])
    elif a["bias_type"] == "none":
        a["bias_type"] = "other"
    if a["accepted_amount"] is None or a["accepted_amount"] < 0 or a["accepted_amount"] > row["total_v1"] * 1.001:
        a["accepted_amount"] = float(row["total_drv"])       # the model's figure makes no sense: fall back to DRV
    return a


def challenge_line(row, client, refresh=False):
    """One line -> (answer dict, info dict). Uses the cache; falls back to the rules on a bad answer."""
    user = user_prompt(row)
    key = cache_key(client.model, SYSTEM_PROMPT, user, ANSWER_SCHEMA)
    path = CACHE_DIR / f"{key}.json"
    if path.exists() and not refresh:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return clean_answer(saved["answer"], row), dict(saved["info"], cached=True, source="ai")
    try:
        answer, info = client.chat_json(SYSTEM_PROMPT, user, ANSWER_SCHEMA)
    except OllamaBadAnswer as exc:
        return rules_decision(row), {"source": "rules (AI answer invalid)", "error": str(exc)[:200],
                                     "cached": False, "model": client.model}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"line_id": row["line_id"], "answer": answer, "info": info},
                               indent=2, ensure_ascii=False), encoding="utf-8")
    return clean_answer(answer, row), dict(info, cached=False, source="ai")


def run_challenger(db_path=DEFAULT_DB_PATH, client=None, rules_only=False, refresh=False, only=None,
                   progress=print):
    """Challenge every changed line and write budget.challenge_findings. Returns the findings DataFrame."""
    con = duckdb.connect(str(db_path))
    try:
        evidence = con.execute("SELECT * FROM budget.challenge_evidence ORDER BY line_id").df()
        if only:
            evidence = evidence[evidence.line_id.isin(only)]

        mode = "rules"
        if not rules_only:
            client = client or OllamaClient()
            try:
                client.check()
                mode = "ai"
            except OllamaError as exc:
                progress(f"Ollama not available ({exc}).\nThe rule checks decide alone (source = rules).")

        rows = []
        for n, row in enumerate(evidence.to_dict("records"), start=1):
            rules_view = rules_decision(row)
            if mode == "ai":
                answer, info = challenge_line(row, client, refresh=refresh)
            else:
                answer, info = rules_view, {"source": "rules", "cached": False, "model": None}
            saving = row["total_v1"] - answer["accepted_amount"]
            label, label_from = final_label(answer, row)
            rows.append({
                "line_id": row["line_id"], "cost_center": row["cost_center"],
                "cost_center_name": row["cost_center_name"], "company_code": row["company_code"],
                "currency": row["currency"], "account": row["account"], "account_name": row["account_name"],
                "line_kind": row["line_kind"], "total_drv": row["total_drv"], "total_v1": row["total_v1"],
                "change": row["change"], "change_eur": row["change_eur"], "comment": row["comment"],
                "rules": row["rules"], "rule_score": row["rule_score"],
                "verdict": answer["verdict"], "bias_type": label, "ai_bias_type": answer["bias_type"],
                "label_from": label_from, "severity": answer["severity"],
                "reason": answer["reason"], "question_to_manager": answer["question_to_manager"],
                "accepted_amount": round(answer["accepted_amount"], 2), "proposed_saving": round(saving, 2),
                "rules_verdict": rules_view["verdict"], "rules_bias_type": rules_view["bias_type"],
                "agree_with_rules": answer["verdict"] == rules_view["verdict"],
                "source": info["source"], "model": info.get("model"), "cached": info.get("cached", False),
                "seconds": info.get("seconds"), "run_at": datetime.now().replace(microsecond=0),
            })
            took = "cache" if info.get("cached") else (f"{info['seconds']} s" if info.get("seconds") else info["source"])
            progress(f"{n:>2}/{len(evidence)} {row['line_id']:<20} {answer['verdict']:<9} "
                     f"{label:<26} ({took})")

        findings = pd.DataFrame(rows)
        con.execute("CREATE OR REPLACE TABLE budget.challenge_findings AS SELECT * FROM findings")
    finally:
        con.close()
    return findings


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 5 step 3: the AI budget challenger (Ollama).")
    parser.add_argument("--model", help="another Ollama model, e.g. llama3.2:3b")
    parser.add_argument("--rules-only", action="store_true", help="no AI: the rule checks decide alone")
    parser.add_argument("--refresh", action="store_true", help="ignore llm_cache/ and ask the model again")
    parser.add_argument("--only", nargs="+", help="only these line ids, e.g. 420300-625100-n1")
    args = parser.parse_args()
    client = None if args.rules_only else OllamaClient(load_settings(model=args.model))
    try:
        findings = run_challenger(client=client, rules_only=args.rules_only, refresh=args.refresh, only=args.only)
    except duckdb.CatalogException:
        print("budget.challenge_evidence not found: run step 2 first (python -m helixa_challenger.evidence).")
        sys.exit(1)
    pd.set_option("display.width", 220)
    pd.set_option("display.max_colwidth", 90)
    ch = findings[findings.verdict == "challenge"]
    print(f"\n{len(ch)} of {len(findings)} lines challenged; AI and rules agree on "
          f"{int(findings.agree_with_rules.sum())} of {len(findings)}")
    print(f"Proposed savings: {ch.proposed_saving.sum():,.0f} (local currencies)\n")
    for f in findings.itertuples():
        ai_label = f" (AI said {f.ai_bias_type})" if f.ai_bias_type not in (f.bias_type, "none") else ""
        print(f"{f.line_id}  {f.verdict.upper()}  {f.bias_type}{ai_label}  [{f.severity}]  source {f.source}")
        print(f"   reason:   {f.reason}")
        if f.question_to_manager:
            print(f"   question: {f.question_to_manager}")
        print(f"   accepted {f.accepted_amount:,.0f} {f.currency} of {f.total_v1:,.0f}\n")
    print("Table written: budget.challenge_findings")
